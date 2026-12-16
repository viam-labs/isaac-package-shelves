"""People at the shelves: single put / take / move actions that leave everything else where it
is, a seeded timeline of them, and the ground-truth log a shelf monitor is scored against
(docs/hallway-monitor-plan.md section 3).

The stocker's restock sets a whole scene and parks what it doesn't use; these change one
package at a time, the way a person does. Cartons only (flat mail is out of the depth
monitor's scope, plan section 3). A "person" (a kinematic dark box, the `person` prop) stands
in the hallway in front of the spot for a few seconds around each action, so the cameras see
something in the way, as they would.

Ground truth only: nothing here is an input to the robot.
"""
from __future__ import annotations

import asyncio
import math
import random
import threading
import time
from dataclasses import asdict
from typing import Any, Awaitable, Callable, Dict, List, Optional, Tuple

import labels
import spec
import stocker as st

DoCommand = Callable[[Dict[str, Any]], Awaitable[Dict[str, Any]]]

ALONG_ERR_MM = 40.0            # where along the deck a person puts it, vs where they meant to
SETBACK_MM = (20.0, 150.0)     # front face this far behind the shelf front
YAW_ERR_DEG = 12.0
GAP_MM = 25.0                  # people leave a bit more room than the restock's 15
PERSON = "person"
PERSON_DIMS_MM = (300.0, 450.0, 1700.0)    # depth (x), width (y), height
PERSON_PARK_MM = (-2600.0, 4200.0)
PERSON_OUT_MM = 450.0          # how far in front of the shelf front a person stands
ARM_UNIT_OUT_MM = 1000.0       # at the arm's unit, behind the table, out of the arm's reach
LOOKALIKE_MM = 30.0            # every dimension within this: a look-alike
MAX_SKIPS = 12                 # a timeline ends with TimelineStalled after this many skipped attempts in a row


class TimelineStalled(RuntimeError):
    """Every recent timeline attempt was skipped: nothing fits, nothing is placed."""


def drop_none(v: Any) -> Any:
    """A copy of V without None-valued dict keys, recursively. A DoCommand reply goes through
    a protobuf Struct, which turns None into 0: an unknown settled pose or sim time must read
    as missing, not as the origin."""
    if isinstance(v, dict):
        return {k: drop_none(x) for k, x in v.items() if x is not None}
    if isinstance(v, (list, tuple)):
        return [drop_none(x) for x in v]
    return v


def to_local(s: spec.Shelf, world_mm) -> Tuple[float, float, float]:
    """The inverse of spec.Shelf.to_world."""
    a = math.radians(s.yaw_deg)
    dx, dy = world_mm[0] - s.front_center_mm[0], world_mm[1] - s.front_center_mm[1]
    return (dx * math.cos(a) + dy * math.sin(a), -dx * math.sin(a) + dy * math.cos(a), world_mm[2])


def person_prop() -> Dict[str, Any]:
    """The `person` prop for the sim-world config (scripts/gen_machine_config.py)."""
    d, w, h = PERSON_DIMS_MM
    return {"name": PERSON, "type": "cube", "size": 1.0, "fixed": True,
            "position": [PERSON_PARK_MM[0] / 1000, PERSON_PARK_MM[1] / 1000, h / 2000],
            "scale": [d / 1000, w / 1000, h / 1000], "color": [0.16, 0.18, 0.24]}


class People:
    def __init__(self, cell: Optional[spec.Cell] = None, pool: Optional[List[Dict[str, Any]]] = None):
        self.cell = cell or spec.load()
        self.pool = pool or st.load_pool()
        self.by_name = {s["name"]: s for s in self.pool}
        self.parks = st.park_positions(self.pool)
        self.placed: Dict[str, Dict[str, Any]] = {}     # slot -> where it is (ground truth)
        self.events: List[Dict[str, Any]] = []
        self.truth: Dict[str, Dict[str, Any]] = {}      # slot -> label data
        self.station = self.cell.station.shelf
        self._n = 0
        # set by stop() (any thread, no lock); a running timeline checks it between steps
        self._stop = threading.Event()
        self.stopped = False                            # the last timeline ended on stop()

    def validate(self, shelves: Optional[List[str]] = None, levels: Optional[List[int]] = None) -> None:
        """ValueError for a shelf name the cell doesn't have, or a level none of them has."""
        names = [s.name for s in self.cell.shelves]
        bad = [x for x in shelves or [] if x not in names]
        if bad:
            raise ValueError(f"unknown shelves {bad}; valid: {names}")
        picked = [s for s in self.cell.shelves if not shelves or s.name in shelves]
        top = max(len(s.levels_mm) for s in picked)
        bad_lv = [lv for lv in levels or [] if not any(1 <= lv <= len(s.levels_mm) for s in picked)]
        if bad_lv:
            raise ValueError(f"unknown levels {bad_lv}; valid: 1..{top}")

    def stop(self) -> None:
        """Ask a running timeline to end after its current action (safe without the lock)."""
        self._stop.set()

    # -- state ------------------------------------------------------------------------
    def reset(self) -> None:
        self.placed.clear()
        self.events.clear()

    def adopt(self, manifest: Dict[str, Any]) -> None:
        """Start from a restock: what it placed and where it settled."""
        for m in manifest.get("packages", []):
            if not m.get("settled_mm"):
                continue
            loc = to_local(self.cell.shelf(m["shelf"]), m["settled_mm"])
            self.placed[m["slot"]] = {"shelf": m["shelf"], "level": int(m["level"]),
                                      "x_local": loc[0], "along": self._along(m["slot"], bool(m.get("sideways"))),
                                      "world_mm": m["settled_mm"]}
            self.truth[m["slot"]] = m.get("label") or {}

    def parked(self) -> List[str]:
        return [n for n, s in self.by_name.items() if n.startswith("carton") and n not in self.placed]

    def _along(self, slot: str, turned: bool) -> float:
        dx, dy, _ = self.by_name[slot]["dims_mm"]
        return dy if turned else dx

    def _occupied(self, shelf: str, level: int, skip: str = "") -> List[Tuple[float, float]]:
        return sorted((p["x_local"] - p["along"] / 2, p["x_local"] + p["along"] / 2)
                      for n, p in self.placed.items() if p["shelf"] == shelf and p["level"] == level and n != skip)

    def free_spots(self, slot: str, turned: bool = False, shelves: Optional[List[str]] = None,
                   levels: Optional[List[int]] = None, skip: str = "") -> List[Tuple[str, int, float, float]]:
        """(shelf, level, lo, hi): intervals along a deck where `slot` fits, gaps kept."""
        dx, dy, dz = self.by_name[slot]["dims_mm"]
        along, deep = (dy, dx) if turned else (dx, dy)
        out = []
        for s in self.cell.shelves:
            if shelves and s.name not in shelves:
                continue
            clears = s.clear_heights_mm()
            for i, _top in enumerate(s.levels_mm):
                lv = i + 1
                if levels and lv not in levels:
                    continue
                if dz + st.HEADROOM_MM > clears[i] or deep + SETBACK_MM[1] > s.depth_mm:
                    continue
                lo = -s.width_mm / 2 + st.POST_CLEAR_MM
                hi = s.width_mm / 2 - st.POST_CLEAR_MM
                cur = lo
                for a, b in self._occupied(s.name, lv, skip) + [(hi + GAP_MM, hi + GAP_MM)]:
                    if a - GAP_MM - cur >= along + 2 * ALONG_ERR_MM:
                        out.append((s.name, lv, cur, a - GAP_MM))
                    cur = max(cur, b + GAP_MM)
        return out

    # -- one placement ------------------------------------------------------------------
    def _pose(self, rng: random.Random, slot: str, spot: Tuple[str, int, float, float],
              turned: bool) -> Dict[str, Any]:
        shelf, lv, lo, hi = spot
        s = self.cell.shelf(shelf)
        dx, dy, dz = self.by_name[slot]["dims_mm"]
        along, deep = (dy, dx) if turned else (dx, dy)
        aim = rng.uniform(lo + along / 2 + ALONG_ERR_MM, hi - along / 2 - ALONG_ERR_MM)
        x = aim + rng.uniform(-ALONG_ERR_MM, ALONG_ERR_MM)
        y = rng.uniform(*SETBACK_MM) + deep / 2
        top = s.levels_mm[lv - 1]
        yaw = s.facing_deg + 90.0 + rng.uniform(-YAW_ERR_DEG, YAW_ERR_DEG) + (rng.choice((-90.0, 90.0)) if turned else 0.0)
        local = [x, y, top + st.DROP_MM]
        return {"shelf": shelf, "level": lv, "x_local": x, "along": along, "turned": turned,
                "planned_mm": [round(v, 1) for v in s.to_world(local)], "yaw_deg": round(yaw % 360.0, 2)}

    async def _dress(self, do: DoCommand, rng: random.Random, slot: str) -> Dict[str, Any]:
        """A fresh label for `slot` (new texture file names: RTX caches by path)."""
        roster = labels.load_roster()
        self._n += 1
        rid = f"p{int(time.time())}-{self._n:03d}"
        data = labels.draw_label_data(rng, roster, f"PPL-{rid}", self.by_name[slot]["label_stock"])
        out_dir = st.LABEL_ROOT / f"people-{rid}"
        out_dir.mkdir(parents=True, exist_ok=True)
        decals = st.dress(rng, self.by_name[slot], labels.render_label(data), out_dir, slot)
        tex = [{"shader": f"/World/{slot}/{d['shader']}", "input": inp, "file": d["file"]}
               for d in decals for inp in ("diffuse_texture", "opacity_texture")]
        if tex:
            await do({"command": "set_textures", "textures": tex})
        self.truth[slot] = asdict(data)
        return self.truth[slot]

    async def _person(self, do: DoCommand, shelf: Optional[str], x_local: float = 0.0) -> None:
        d, w, h = PERSON_DIMS_MM
        if shelf is None:
            pos = [PERSON_PARK_MM[0], PERSON_PARK_MM[1], h / 2]
        else:
            s = self.cell.shelf(shelf)
            out = ARM_UNIT_OUT_MM if shelf == self.station else PERSON_OUT_MM
            wx, wy, _ = s.to_world((x_local, -out - d / 2, 0.0))
            pos = [wx, wy, h / 2]
        await do({"command": "place_props", "props": [{"name": PERSON, "position_mm": pos, "yaw_deg": 0.0}]})

    async def _settled(self, do: DoCommand, slot: str) -> Dict[str, Any]:
        got = (await do({"command": "prop_poses", "names": [slot]})).get("props", {}).get(slot, {})
        pos, q = got.get("position_mm"), got.get("orientation_wxyz")
        return {"settled_mm": [round(v, 1) for v in pos] if pos else None,
                "tilt_deg": round(st._tilt_deg(q), 2) if q else None}

    async def _now(self, do: DoCommand) -> Dict[str, Any]:
        sim_t = None
        try:
            sim_t = (await do({"command": "status"})).get("sim_time")
        except Exception:  # noqa: BLE001 - the clock is a nicety; the wall time is the score's
            pass
        return {"wall_ms": int(time.time() * 1000), "sim_time": sim_t}

    def _log(self, ev: Dict[str, Any]) -> Dict[str, Any]:
        ev["i"] = len(self.events)
        self.events.append(ev)
        return ev

    # -- the actions ------------------------------------------------------------------------
    async def put(self, do: DoCommand, rng: random.Random, slot: Optional[str] = None,
                  shelves: Optional[List[str]] = None, levels: Optional[List[int]] = None,
                  person_s: float = 2.0, settle_s: float = 2.5, like: Optional[str] = None) -> Dict[str, Any]:
        self.validate(shelves, levels)
        if slot is not None and slot not in self.by_name:
            raise ValueError(f"unknown slot {slot!r}")
        if slot is not None and not slot.startswith("carton"):
            raise ValueError(f"{slot}: people put cartons only (flat mail is out of the monitor's scope)")
        if slot in self.placed:
            raise ValueError(f"{slot} is already on {self.placed[slot]['shelf']} level "
                             f"{self.placed[slot]['level']}: take or move it instead")
        cands = [slot] if slot else self.parked()
        if like:          # a look-alike of `like` (identity-transfer test)
            ref = self.by_name[like]["dims_mm"]
            cands = [n for n in cands if all(abs(a - b) <= LOOKALIKE_MM for a, b in zip(self.by_name[n]["dims_mm"], ref))]
        rng.shuffle(cands)
        for n in cands:
            turned = rng.random() < st.SIDEWAYS_P
            spots = self.free_spots(n, turned, shelves, levels)
            if not spots:
                continue
            pose = self._pose(rng, n, rng.choice(spots), turned)
            label = await self._dress(do, rng, n)
            await self._person(do, pose["shelf"], pose["x_local"])
            await asyncio.sleep(person_s)
            t = await self._now(do)
            await do({"command": "place_props", "props": [{"name": n, "position_mm": pose["planned_mm"],
                                                         "yaw_deg": pose["yaw_deg"], "upright": True}]})
            await asyncio.sleep(settle_s)
            got = await self._settled(do, n)
            await self._person(do, None)
            self.placed[n] = {**pose, "world_mm": got["settled_mm"]}
            return self._log({"action": "put", "slot": n, "dims_mm": self.by_name[n]["dims_mm"],
                              "to": {"shelf": pose["shelf"], "level": pose["level"], **got,
                                     "planned_mm": pose["planned_mm"], "turned": turned},
                              "recipient": label.get("recipient"), "tracking": label.get("tracking"),
                              **({"lookalike_of": like} if like else {}), **t})
        return {"action": "put", "skipped": "no carton fits a free spot"}

    async def take(self, do: DoCommand, rng: random.Random, slot: Optional[str] = None,
                   person_s: float = 2.0) -> Dict[str, Any]:
        if slot is not None and slot not in self.by_name:
            raise ValueError(f"unknown slot {slot!r}")
        n = slot or (rng.choice(sorted(self.placed)) if self.placed else None)
        if not n or n not in self.placed:
            return {"action": "take", "skipped": f"{n} is not placed" if n else "nothing placed"}
        p = self.placed[n]
        await self._person(do, p["shelf"], p["x_local"])
        await asyncio.sleep(person_s)
        t = await self._now(do)
        await do({"command": "place_props", "props": [{"name": n, "position_mm": self.parks[n],
                                                     "yaw_deg": 0.0, "upright": True}]})
        self.placed.pop(n)              # only once the sim has parked it
        await asyncio.sleep(person_s)
        await self._person(do, None)
        return self._log({"action": "take", "slot": n, "dims_mm": self.by_name[n]["dims_mm"],
                          "from": {"shelf": p["shelf"], "level": p["level"], "world_mm": p["world_mm"]},
                          "recipient": self.truth.get(n, {}).get("recipient"),
                          "tracking": self.truth.get(n, {}).get("tracking"), **t})

    async def move(self, do: DoCommand, rng: random.Random, slot: Optional[str] = None,
                   shelves: Optional[List[str]] = None, levels: Optional[List[int]] = None,
                   person_s: float = 2.0, settle_s: float = 2.5, same_unit_p: float = 0.0) -> Dict[str, Any]:
        """`same_unit_p`: the share of moves kept on the package's own unit (a person
        tidying a shelf; the default draws nothing, so seeded timelines are unchanged)."""
        self.validate(shelves, levels)
        if slot is not None and slot not in self.by_name:
            raise ValueError(f"unknown slot {slot!r}")
        order = [slot] if slot else rng.sample(sorted(self.placed), k=len(self.placed))
        for n in order:
            if n not in self.placed:
                continue
            p = self.placed[n]
            pick = shelves             # per candidate: one carton's same-unit draw binds only it
            if same_unit_p > 0 and rng.random() < same_unit_p:
                pick = [p["shelf"]]
            turned = rng.random() < st.SIDEWAYS_P
            spots = [sp for sp in self.free_spots(n, turned, pick, levels, skip=n)
                     if not (sp[0] == p["shelf"] and sp[1] == p["level"] and sp[2] - 150 < p["x_local"] < sp[3] + 150)]
            if not spots:
                continue
            pose = self._pose(rng, n, rng.choice(spots), turned)
            await self._person(do, p["shelf"], p["x_local"])
            await asyncio.sleep(person_s)
            t = await self._now(do)
            # carried: off the shelf, then to the new spot (the person walks it over)
            await do({"command": "place_props", "props": [{"name": n, "position_mm": self.parks[n],
                                                         "yaw_deg": 0.0, "upright": True}]})
            await self._person(do, pose["shelf"], pose["x_local"])
            await asyncio.sleep(person_s)
            await do({"command": "place_props", "props": [{"name": n, "position_mm": pose["planned_mm"],
                                                         "yaw_deg": pose["yaw_deg"], "upright": True}]})
            await asyncio.sleep(settle_s)
            got = await self._settled(do, n)
            await self._person(do, None)
            self.placed[n] = {**pose, "world_mm": got["settled_mm"]}
            return self._log({"action": "move", "slot": n, "dims_mm": self.by_name[n]["dims_mm"],
                              "from": {"shelf": p["shelf"], "level": p["level"], "world_mm": p["world_mm"]},
                              "to": {"shelf": pose["shelf"], "level": pose["level"], **got,
                                     "planned_mm": pose["planned_mm"], "turned": turned},
                              "recipient": self.truth.get(n, {}).get("recipient"),
                              "tracking": self.truth.get(n, {}).get("tracking"), **t})
        return {"action": "move", "skipped": "nothing can move"}

    async def timeline(self, do: DoCommand, seed: int, actions: int = 20,
                       mix: Optional[Dict[str, float]] = None, lookalike_p: float = 0.15,
                       gap_s: Tuple[float, float] = (8.0, 20.0), fill: int = 0,
                       shelves: Optional[List[str]] = None, on_event=None,
                       same_unit_p: float = 0.0, clear_stop: bool = True) -> List[Dict[str, Any]]:
        """`actions` people actions, seeded, after up to `fill` puts to stock the shelves (the
        fill stops at the first carton that doesn't fit). A look-alike pair is a take followed
        within the window by a put of a carton the same size (the put is dropped when the take
        was the last action).

        Ends early, after the action in progress, when stop() is called (self.stopped is then
        True); raises TimelineStalled after MAX_SKIPS skipped attempts in a row."""
        self.validate(shelves)
        if clear_stop:      # a caller that queues the timeline clears it itself, so an early stop holds
            self._stop.clear()
        self.stopped = False
        rng = random.Random(seed)
        mix = mix or {"put": 0.4, "take": 0.3, "move": 0.3}
        done: List[Dict[str, Any]] = []
        skips = 0

        async def _one(ev):
            nonlocal skips
            if ev.get("skipped"):
                skips += 1
                if skips >= MAX_SKIPS:
                    raise TimelineStalled(f"{skips} attempts in a row skipped (last: {ev['action']}: "
                                          f"{ev['skipped']}) after {len(done)} actions")
            else:
                skips = 0
                done.append(ev)
                if on_event:
                    on_event(ev)
            await self._gap(rng.uniform(*gap_s))

        def _stopping() -> bool:
            self.stopped = self._stop.is_set()
            return self.stopped

        for _ in range(fill):
            if _stopping():
                return done
            ev = await self.put(do, rng, shelves=shelves)
            if ev.get("skipped"):
                break                   # the shelves are full: fill with what fit, no gap
            await _one(ev)
        target = len(done) + actions    # exactly `actions` after the fill, however much fit
        while len(done) < target:
            if _stopping():
                return done
            kind = rng.choices(list(mix), weights=list(mix.values()))[0]
            if len(self.placed) < 4:
                kind = "put"
            if kind == "take" and rng.random() < lookalike_p:
                ev = await self.take(do, rng)
                await _one(ev)
                if not ev.get("skipped") and len(done) < target and not _stopping():
                    await _one(await self.put(do, rng, shelves=shelves, like=ev["slot"]))
                continue
            if kind == "put":
                ev = await self.put(do, rng, shelves=shelves)
                if ev.get("skipped"):
                    ev = await self.take(do, rng)
            elif kind == "take":
                ev = await self.take(do, rng)
            else:
                ev = await self.move(do, rng, shelves=shelves, same_unit_p=same_unit_p)
            await _one(ev)
        return done

    async def _gap(self, s: float) -> None:
        """Sleep S seconds between actions, cut short by stop()."""
        end = time.monotonic() + s
        while not self._stop.is_set():
            left = end - time.monotonic()
            if left <= 0:
                return
            await asyncio.sleep(min(left, 0.25))
