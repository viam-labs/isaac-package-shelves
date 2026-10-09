"""The sweep: survey the reachable shelf, then handle each package seen (docs/behavior-tree.md).

First version, no manipulation:

    sweep (Sequence, memory)
    ├── Cleanup                         gripper must be empty, else escalate and stop
    ├── Survey: Cursor over viewpoints
    │   └── Selector [Sequence [LookFrom, CaptureLocate], ViewpointUnreachable]
    ├── Handle: Cursor over candidates (next unhandled)
    │   └── Selector
    │       ├── IsKnown                 tier 1: same place, size, label fingerprint
    │       ├── Sequence
    │       │   ├── LabelVisible        else reason not_visible
    │       │   ├── LookAtLabel         close view at `standoff_mm`
    │       │   ├── ReadLabel           allowlisted symbols + OCR
    │       │   ├── Resolve             roster match, else low_confidence
    │       │   └── Selector [AlreadyNotified, Notify]    tier 2: tracking number
    │       └── Escalate                routes on the reason code
    └── EndSweep                        age the registry, post the sweep summary

The manipulation branch (take it to the table) slots in as a second option inside the
read Selector once Gates D, H, V pass.
"""

from __future__ import annotations

import json
import math
import time
from collections import Counter
from dataclasses import asdict, dataclass, field
from pathlib import Path
from typing import List, Optional

import py_trees
from py_trees.common import Status

from . import recipient as rcp
from .bt import AsyncAction, Check, Cursor, Gate
from .model import (DROPPED, HOLDING, LOW_CONFIDENCE, NO_GRIP, NOT_TURNABLE, NOT_VISIBLE,
                    NOTIFY_FAILED, PUT_BACK_FAILED, TOO_DEEP, TOO_HEAVY, TOO_SMALL, UNREACHABLE, UNREAD_TURNED,
                    UNREADABLE, Candidate, Outcome, Reading, Viewpoint)
from .registry import Registry, key_for


@dataclass
class Config:
    standoff_mm: float = 150.0        # close view for reading (label_read.py --standoff 120/150)
    merge_mm: float = 60.0            # two sightings this close on one level are one package
    same_spot_mm: float = 200.0       # a notified package for the same person this close is the one just read
    hidden_merge_mm: float = 250.0    # a package seen without its label, this close to another sighting, is that one (live: one carton, two views, 150 mm apart)
    summary: bool = True              # post a one-line summary per sweep


@dataclass
class Context:
    mover: object
    camera: object
    perception: object
    reader: object
    gripper: object
    notifier: object
    registry: Registry
    people: List[rcp.Person]
    viewpoints: List[Viewpoint]
    config: Config = field(default_factory=Config)
    log_path: Optional[Path] = None
    frame_dir: Optional[Path] = None             # close-view frames are saved here, if set
    on_event: Optional[object] = None            # callable(rec): the service's event log
    on_view: Optional[object] = None             # callable(PIL image): the mailroom-view camera
    close: Optional[dict] = None                 # the current close view (image, header, marks)
    handler: Optional[object] = None             # pick-and-turn (ports.Handler); None: not enabled
    gate: Gate = field(default_factory=Gate)
    root: Optional[object] = None                # the built tree, while a sweep runs
    running: Optional[object] = None             # the action whose task is in flight
    waiting: Optional[object] = None             # the action held at the gate
    # sweep state
    vp_i: int = 0
    vp: Optional[Viewpoint] = None
    candidates: List[Candidate] = field(default_factory=list)
    taken: set = field(default_factory=set)
    current: Optional[Candidate] = None
    turned: bool = False                         # the current package was read by turning it
    reading: Optional[Reading] = None
    match: Optional[rcp.Match] = None
    key: str = ""
    seen_keys: set = field(default_factory=set)
    surveyed: set = field(default_factory=set)
    stats: Counter = field(default_factory=Counter)
    events: list = field(default_factory=list)

    def reset_sweep(self) -> None:
        self.vp_i, self.vp, self.candidates, self.taken, self.close = 0, None, [], set(), None
        self.current, self.reading, self.match, self.key = None, None, None, ""
        self.seen_keys, self.surveyed, self.stats = set(), set(), Counter()

    def event(self, leaf: str, out: Outcome, seconds: float) -> None:
        rec = {"t": round(time.time(), 3), "leaf": leaf, "ok": out.ok, "reason": out.reason,
               "s": round(seconds, 3), "candidate": self.current.id if self.current else None,
               "evidence": out.evidence}
        self.events.append(rec)
        if self.on_event:
            self.on_event(rec)
        if self.log_path:
            self.log_path.parent.mkdir(parents=True, exist_ok=True)
            with self.log_path.open("a") as f:
                f.write(json.dumps(rec, default=str) + "\n")

    def merge(self, found: List[Candidate]) -> None:
        """Add one frame's packages; a package seen from two viewpoints is kept once, the
        sighting with a visible label winning. A package seen without its label is placed by
        its body, not its label, so it is matched more loosely: from another view the same
        package may show its label a hand's width away."""
        cfg = self.config
        for c in found:
            near = [o for o in self.candidates if o.shelf == c.shelf and o.level == c.level]
            same = next((o for o in near if math.dist(o.position_mm, c.position_mm)
                         <= max(cfg.merge_mm, 0.75 * max(o.size_mm + c.size_mm + [0.0]))), None)
            if same is None:
                loose = next((o for o in near if (not c.label_visible or not o.label_visible)
                              and math.dist(o.position_mm, c.position_mm) <= cfg.hidden_merge_mm), None)
                same = loose
            if same is None:
                c.id = f"{c.shelf}/L{c.level}/{len(self.candidates):02d}"
                self.candidates.append(c)
            elif c.label_visible and not same.label_visible:
                c.id = same.id
                self.candidates[self.candidates.index(same)] = c

    def where(self, c: Candidate) -> str:
        return f"{c.shelf} level {c.level}, bay {c.bay}"

    def show(self, image, header, marks, footer: str = "", color=(255, 255, 255)) -> None:
        """Publish an annotated frame to the mailroom-view camera (if one is attached)."""
        if self.on_view is None or not hasattr(image, "convert"):
            return
        from .annotate import render
        self.on_view(render(image, header, marks, footer, color))

    def show_outcome(self, footer: str, color) -> None:
        """Redraw the current close view with how it ended."""
        if self.close:
            self.show(self.close["image"], self.close["header"], self.close["marks"], footer, color)


# --- leaves -------------------------------------------------------------------------------

class Cleanup(AsyncAction):
    async def run(self) -> Outcome:
        if await self.ctx.gripper.is_holding():
            await self.ctx.notifier.post(":warning: Mailroom sweep stopped: the gripper is holding "
                                         "something at the start of a sweep.")
            return Outcome(False, HOLDING)
        return Outcome(True)


class LookFrom(AsyncAction):
    async def run(self) -> Outcome:
        return await self.ctx.mover.look_from(self.ctx.vp)


class CaptureLocate(AsyncAction):
    async def run(self) -> Outcome:
        frame = await self.ctx.camera.capture(self.ctx.vp)
        found = await self.ctx.perception.locate(frame)
        self.ctx.merge(found)
        vp = self.ctx.vp
        marks = [{"box": c.pixel_box, "kind": "label" if c.label_visible else "label_hidden",
                  "text": ("label" if c.label_visible else "label hidden") + f"  L{c.level} bay {c.bay}"}
                 for c in found if c.pixel_box]
        mode = " [ground truth]" if type(self.ctx.perception).__name__.startswith("GroundTruth") else ""
        self.ctx.show(frame.image, [f"SURVEY  view {self.ctx.vp_i}/{len(self.ctx.viewpoints)}: {vp.shelf} level {vp.level}{mode}",
                                    "looking at the shelf front from 300 mm out, tilted down to see front and top labels",
                                    f"{len(found)} package label(s) in this view; {len(self.ctx.candidates)} found so far"],
                      marks)
        if hasattr(self.ctx.mover, "set_known"):
            self.ctx.mover.set_known(self.ctx.candidates)
        self.ctx.surveyed.add((self.ctx.vp.shelf, self.ctx.vp.level))
        return Outcome(True, evidence={"found": len(found)})


class ViewpointUnreachable(AsyncAction):
    async def run(self) -> Outcome:
        self.ctx.stats["viewpoints_unreachable"] += 1
        return Outcome(True, evidence={"viewpoint": asdict(self.ctx.vp)})


class IsKnown(AsyncAction):
    async def run(self) -> Outcome:
        c = self.ctx.current
        e = self.ctx.registry.match(c)
        if e is None:
            return Outcome(False)
        self.ctx.seen_keys.add(e.key)
        self.ctx.stats["known"] += 1
        return Outcome(True, evidence={"key": e.key, "level": c.level, "position_mm": c.position_mm})


class LookAtLabel(AsyncAction):
    timeout_s = 240.0            # several candidate views, each a planned move

    async def run(self) -> Outcome:
        out = await self.ctx.mover.look_at_label(self.ctx.current, self.ctx.config.standoff_mm)
        return out if out.ok else Outcome(False, UNREACHABLE, out.evidence)


class ReadLabel(AsyncAction):
    async def run(self) -> Outcome:
        frame = await self.ctx.camera.capture(None)
        if self.ctx.frame_dir is not None and hasattr(frame.image, "save"):
            self.ctx.frame_dir.mkdir(parents=True, exist_ok=True)
            name = self.ctx.current.id.replace("/", "_") + f"_{int(time.time())}.jpg"
            frame.image.save(self.ctx.frame_dir / name, quality=90)
        r = await self.ctx.reader.read(frame, self.ctx.current)
        self.ctx.reading = r
        c = self.ctx.current
        found = []
        if r.tracking:
            found.append(f"tracking {r.tracking}")
        if r.ship_to:
            found.append("SHIP TO: " + " / ".join(x[:24] for x in r.ship_to[:2]))
        self.ctx.close = {"image": frame.image, "marks": list(r.marks),
                          "header": [f"READ  {c.id}  ({self.ctx.where(c)})",
                                     "close view of the shipping label: barcodes (orange) and OCR text (blue)",
                                     "; ".join(found) or "nothing readable"]}
        self.ctx.show_outcome("reading...", (220, 220, 220))
        ev = {"tracking": r.tracking, "ship_to": [l[:40] for l in r.ship_to[:4]],
              "symbols": {k: len(v) for k, v in r.symbols.items()}}
        if not r.tracking and not r.ship_to:
            return Outcome(False, UNREADABLE, ev)
        return Outcome(True, evidence=ev)


class PickPackage(AsyncAction):
    """Draw the package off the shelf by its front face (the face the survey saw, which
    carries no label). Fails with the handler's reason: too small, too deep, too heavy for its
    face, no seal, out of reach."""
    timeout_s = 300.0

    async def run(self) -> Outcome:
        c = self.ctx.current
        self.ctx.show_outcome(f"picking {c.id} to turn it: no label on the face it shows", (220, 220, 220))
        out = await self.ctx.handler.pick(c)
        if not out.ok:
            self.ctx.show_outcome(f"not picked: {out.reason}", (255, 180, 60))
            return Outcome(False, out.reason or NO_GRIP, out.evidence)
        self.ctx.turned = True
        return out


class ReadHeld(AsyncAction):
    """Turn the held package in front of the inspection camera, view by view, and read every
    label-like thing in each frame until one names someone on the roster. Ends ok whether or
    not it found one (the package must go back either way); a drop fails it."""
    timeout_s = 600.0

    async def run(self) -> Outcome:
        h, c = self.ctx.handler, self.ctx.current
        tried, best = [], None
        for view in h.views():
            out = await h.show(view)
            if not out.ok:
                if out.reason == DROPPED:
                    return Outcome(False, DROPPED, {"view": view, **out.evidence})
                tried.append(f"{view}: {out.reason}")
                continue
            frame = await h.capture()
            for r in await self.ctx.reader.read_all(frame):
                m = rcp.resolve(r.ship_to, self.ctx.people) if r.ship_to else None
                if m is not None and m.person is not None:
                    self.ctx.reading, self.ctx.match = r, m
                    self.ctx.close = {"image": frame.image, "marks": list(r.marks),
                                      "header": [f"READ (held)  {c.id}  ({self.ctx.where(c)})",
                                                 f"turned in front of the inspection camera: {view}",
                                                 f"SHIP TO: {' / '.join(x[:24] for x in r.ship_to[:2])}"]}
                    self.ctx.show_outcome(f"-> {m.person.name}  ({m.reason}, {m.score:.2f})", (120, 230, 140))
                    return Outcome(True, evidence={"view": view, "tracking": r.tracking,
                                                   "recipient": m.person.id, "tried": tried})
                if best is None or (r.ship_to and not best.ship_to) or (r.tracking and not best.tracking):
                    best = r
            tried.append(view)
        self.ctx.reading = best
        c.reason = UNREAD_TURNED
        return Outcome(True, evidence={"found": False, "tried": tried, "reason": c.reason})


class PutBack(AsyncAction):
    """Return the package to where it was, the way it came out."""
    timeout_s = 300.0

    async def run(self) -> Outcome:
        out = await self.ctx.handler.put_back(self.ctx.current)
        if not out.ok:
            return Outcome(False, out.reason or PUT_BACK_FAILED, out.evidence)
        return out


class Resolve(AsyncAction):
    async def run(self) -> Outcome:
        m = rcp.resolve(self.ctx.reading.ship_to, self.ctx.people) if self.ctx.reading.ship_to else None
        self.ctx.match = m
        if m is None or m.person is None:
            self.ctx.show_outcome("recipient uncertain: " + (m.reason if m else "no SHIP TO text"), (255, 180, 60))
            return Outcome(False, LOW_CONFIDENCE, {"why": m.reason if m else "no SHIP TO text"})
        self.ctx.show_outcome(f"-> {m.person.name}  ({m.reason}, {m.score:.2f})", (120, 230, 140))
        self.ctx.key = key_for(self.ctx.reading.tracking, m.person.id, self.ctx.current)
        return Outcome(True, evidence={"recipient": m.person.id, "score": round(m.score, 3),
                                       "by": m.reason})


class AlreadyNotified(AsyncAction):
    async def run(self) -> Outcome:
        key = self.ctx.key
        if not self.ctx.registry.notified(key):
            # the same person's package at the same spot, read differently (one view got the
            # tracking barcode, another only the name): the same package (live, gen1 trial 1)
            near = self.ctx.registry.notified_near(self.ctx.current, self.ctx.match.person.id,
                                                   self.ctx.config.same_spot_mm)
            if near is None:
                return Outcome(False)
            key = self.ctx.key = near.key
        self.ctx.registry.seen_again(key, self.ctx.current)
        self.ctx.seen_keys.add(key)
        self.ctx.stats["already_notified"] += 1
        self.ctx.show_outcome(f"{self.ctx.match.person.name}: already notified, not posting again", (150, 150, 255))
        c = self.ctx.current
        return Outcome(True, evidence={"key": self.ctx.key, "level": c.level, "position_mm": c.position_mm})


class DeliverKey(AsyncAction):
    """The registry key for a package read by turning (Resolve's job on the in-place path)."""
    async def run(self) -> Outcome:
        r, m = self.ctx.reading, self.ctx.match
        self.ctx.key = key_for(r.tracking if r else "", m.person.id, self.ctx.current)
        return Outcome(True, evidence={"key": self.ctx.key})


class Notify(AsyncAction):
    async def run(self) -> Outcome:
        c, r, p = self.ctx.current, self.ctx.reading, self.ctx.match.person
        lines = [f":package: Package for *{p.name}*" + (f" ({p.mailstop})" if p.mailstop else "")]
        if r.carrier or r.tracking:
            lines.append(f"{r.carrier} {r.tracking}".strip())
        lines.append(f"Location: {self.ctx.where(c)}")
        try:
            await self.ctx.notifier.post("\n".join(lines))
        except Exception as e:  # noqa: BLE001
            return Outcome(False, NOTIFY_FAILED, {"error": str(e)[:200]})
        self.ctx.registry.mark_notified(self.ctx.key, c, p.id, p.name, r.tracking,
                                        label_hidden=self.ctx.turned)
        self.ctx.show_outcome(f"Slack (dry run): package for {p.name}", (120, 230, 140))
        self.ctx.seen_keys.add(self.ctx.key)
        self.ctx.stats["notified"] += 1
        return Outcome(True, evidence={"key": self.ctx.key, "recipient": p.id, "level": c.level,
                                       "position_mm": c.position_mm})


class Escalate(AsyncAction):
    """Every package not delivered ends here. Out of reach is recorded, not posted (it is
    a known limit until the mobile base exists); anything else is posted once."""

    TEXT = {NOT_VISIBLE: "no shipping label visible (needs turning; manipulation not enabled)",
            UNREADABLE: "label seen but nothing could be read",
            LOW_CONFIDENCE: "label read but the recipient isn't certain",
            NOTIFY_FAILED: "recipient found but the Slack post failed",
            TOO_SMALL: "no shipping label visible, and too small for the gripper to turn it",
            TOO_DEEP: "no shipping label visible, and too deep to draw off the shelf from here",
            TOO_HEAVY: "no shipping label visible, and too heavy to hold by its face",
            NO_GRIP: "no shipping label visible, and the gripper couldn't seal on it",
            DROPPED: "DROPPED while turning it - please check the shelf and the floor",
            PUT_BACK_FAILED: "turned to read it but couldn't put it back - it may be out of place",
            UNREAD_TURNED: "turned it to every side and still couldn't read who it's for"}

    async def run(self) -> Outcome:
        c = self.ctx.current
        reason = c.reason or "unknown"
        self.ctx.stats[f"escalated_{reason}"] += 1
        if reason == UNREACHABLE:
            self.ctx.registry.mark_escalated(c, reason, posted=False)
            return Outcome(True, evidence={"reason": reason, "posted": False, "level": c.level,
                                           "position_mm": c.position_mm})
        posted = False
        if self.ctx.registry.should_escalate(c):
            msg = f":grey_question: Package at {self.ctx.where(c)}: {self.TEXT.get(reason, reason)}."
            m = self.ctx.match
            if reason == LOW_CONFIDENCE and m and m.runner_up:
                msg += f" Best guess: {m.runner_up.name}."
            if self.ctx.reading and self.ctx.reading.tracking:
                msg += f" Tracking {self.ctx.reading.tracking}."
            try:
                await self.ctx.notifier.post(msg)
                posted = True
            except Exception:  # noqa: BLE001 - nothing further to escalate to
                pass
        self.ctx.registry.mark_escalated(c, reason, posted)
        self.ctx.show_outcome(f"not delivered: {self.TEXT.get(reason, reason)}", (255, 180, 60))
        return Outcome(True, evidence={"reason": reason, "posted": posted, "level": c.level,
                                       "position_mm": c.position_mm})


class EndSweep(AsyncAction):
    async def run(self) -> Outcome:
        gone = self.ctx.registry.end_sweep(self.ctx.seen_keys, self.ctx.surveyed)
        s = self.ctx.stats
        s["packages"] = len(self.ctx.candidates)
        s["picked_up"] = len(gone)
        if self.ctx.config.summary:
            esc = sum(v for k, v in s.items() if k.startswith("escalated_"))
            await self.ctx.notifier.post(
                f"Sweep done: {s['packages']} packages seen, {s['notified']} notified, "
                f"{s['known'] + s['already_notified']} already notified, {esc} not handled "
                f"({s['escalated_unreachable']} out of reach), {s['picked_up']} picked up.")
        return Outcome(True, evidence=dict(s))


# --- tree -----------------------------------------------------------------------------------

def peek_viewpoint(ctx: Context):
    return ctx.viewpoints[ctx.vp_i] if ctx.vp_i < len(ctx.viewpoints) else None


def peek_candidate(ctx: Context):
    return next((c for c in ctx.candidates if c.id not in ctx.taken and not c.stale), None)


def _next_viewpoint(ctx: Context):
    vp = peek_viewpoint(ctx)
    if vp is not None:
        ctx.vp_i += 1
    return vp


def _next_candidate(ctx: Context):
    c = peek_candidate(ctx)
    if c is not None:
        ctx.taken.add(c.id)
    return c


def describe(item) -> str:
    if isinstance(item, Viewpoint):
        return f"view {item.shelf}/L{item.level} y={item.eye_mm[1]:.0f}"
    if isinstance(item, Candidate):
        return item.id
    return str(item)


def _bind_candidate(ctx: Context, c) -> None:
    ctx.current, ctx.reading, ctx.match, ctx.key, ctx.close = c, None, None, "", None
    ctx.turned = False


def _turnable(ctx: Context) -> bool:
    """Worth picking: its label isn't visible, a handler is configured, and an earlier sweep
    didn't already find it can't be turned (that is posted once and not retried)."""
    c = ctx.current
    if ctx.handler is None:
        return False
    # no label seen; or a "label" seen and read in place without naming anyone, which is
    # often print on the carton (live: "PARCEL POST" read as the shipping label) and needs
    # the package around it measured to be picked
    if c.label_visible and not (c.reason in (UNREADABLE, LOW_CONFIDENCE) and c.package):
        return False
    if not c.label_visible and c.reason not in ("", NOT_VISIBLE):
        return False
    e = ctx.registry.entries.get(ctx.registry.place_key(c))
    return not (e and e.reason in NOT_TURNABLE)


def build(ctx: Context) -> py_trees.behaviour.Behaviour:
    seq = lambda name, *kids: py_trees.composites.Sequence(name, memory=True, children=list(kids))  # noqa: E731
    sel = lambda name, *kids: py_trees.composites.Selector(name, memory=True, children=list(kids))  # noqa: E731

    survey = Cursor(ctx, "Survey",
                    sel("view", seq("look", LookFrom(ctx), CaptureLocate(ctx)), ViewpointUnreachable(ctx)),
                    _next_viewpoint, lambda c, vp: setattr(c, "vp", vp))
    read = seq("read in place",
               Check(ctx, "LabelVisible", lambda c: c.current.label_visible, NOT_VISIBLE),
               LookAtLabel(ctx), ReadLabel(ctx), Resolve(ctx),
               sel("deliver", AlreadyNotified(ctx), Notify(ctx)))
    turn = seq("pick and turn",
               Check(ctx, "Turnable", _turnable),
               PickPackage(ctx), ReadHeld(ctx), PutBack(ctx),
               Check(ctx, "Resolved", lambda c: c.match is not None and c.match.person is not None),
               DeliverKey(ctx), sel("deliver", AlreadyNotified(ctx), Notify(ctx)))
    handle = Cursor(ctx, "Handle", sel("one package", IsKnown(ctx), read, turn, Escalate(ctx)),
                    _next_candidate, _bind_candidate)
    return seq("sweep", Cleanup(ctx), survey, handle, EndSweep(ctx))


# --- introspection (the web app) ------------------------------------------------------------

def _first_leaf(b) -> str:
    """How a not-yet-run subtree is named in a preview."""
    if isinstance(b, py_trees.composites.Selector):
        return " ? ".join(_first_leaf(c) for c in b.children)
    if isinstance(b, py_trees.composites.Sequence) and b.children:
        return _first_leaf(b.children[0])
    if isinstance(b, Cursor):
        return b.name
    return b.name


def _walk(ctx: Context, node, ok: bool, out: list, limit: int) -> list:
    """What runs after `node` ends with `ok`, up through its ancestors (fable-webapp1 §6):
    a Sequence continues with its remaining children on success and fails up otherwise; a
    Selector ends on success and tries its next child on failure; a Cursor goes on to its
    next item either way."""
    while node is not None and len(out) < limit:
        parent = node.parent
        if parent is None:
            out.append("sweep ends")
            break
        kids = parent.children if not isinstance(parent, Cursor) else []
        i = kids.index(node) if node in kids else -1
        if isinstance(parent, Cursor):
            nxt = (peek_viewpoint(ctx) if parent.name == "Survey" else peek_candidate(ctx))
            if nxt is not None:
                out.append(f"then {describe(nxt)}")
                break
            ok = True
        elif isinstance(parent, py_trees.composites.Sequence):
            if ok:
                out.extend(_first_leaf(k) for k in kids[i + 1:])
        elif isinstance(parent, py_trees.composites.Selector):
            if not ok and i + 1 < len(kids):
                out.append(_first_leaf(kids[i + 1]))
                ok = True                     # previewed as if that option succeeds
        node = parent
    return out[:limit]


def next_actions(ctx: Context, limit: int = 6) -> dict:
    tip = ctx.running or ctx.waiting
    if tip is None or ctx.root is None:
        return {"now": None, "next_ok": [], "next_else": []}
    return {"now": tip.name, "next_ok": _walk(ctx, tip, True, [], limit),
            "next_else": _walk(ctx, tip, False, [], limit)}


def structure(root) -> dict:
    """The tree's shape: static for a sweep, sent once (ids are stable per build)."""
    def node(b):
        return {"id": str(b.id), "name": b.name, "kind": type(b).__name__,
                "children": [node(c) for c in b.children]}
    return node(root)


def statuses(root) -> dict:
    return {str(b.id): b.status.value for b in root.iterate()}


async def sweep(ctx: Context, tick_s: float = 0.05, max_s: float = 3600.0) -> Status:
    """Run one sweep to completion. Cancelling it stops the tree (each running action's task
    is cancelled); stopping the arm is the canceller's job, awaited (service.stop)."""
    import asyncio

    ctx.reset_sweep()
    root = ctx.root = build(ctx)
    t0 = time.monotonic()
    try:
        while True:
            root.tick_once()
            if root.status in (Status.SUCCESS, Status.FAILURE):
                return root.status
            if time.monotonic() - t0 > max_s:
                root.stop(Status.INVALID)
                return Status.FAILURE
            await asyncio.sleep(tick_s)
    except asyncio.CancelledError:
        root.stop(Status.INVALID)
        raise
