"""The mailroom as a Viam service: runs sweeps in the background, answers the web app.

`MailroomCore` is the state machine and the DoCommand API, independent of Viam so the tests
drive it with the fakes (`MailroomCore(ports_factory, ...)`). `Mailroom` is the generic
service that builds the ports from its dependencies (docs/webapp.md, fable-webapp1).

DoCommand (unknown or malformed commands raise; refused controls answer ok: false):

  poll {since?, tree_version?}   status + tree statuses + events after `since` (+ the tree
                                 structure when tree_version differs) in one reply
  tree                           the current tree's structure
  packages {status?}             registry entries
  posts {since?}                 dry-run Slack posts
  start {levels?, client_id?}    one sweep (manual trigger; no continuous mode)
  pause / resume / step / stop   step: while paused, one action; stop: cancel, then arm.stop()
  config {standoff_mm?, summary?}
  reset                          forget every package (registry) and the dry-run posts, for a
                                 fresh trial; refused while a sweep runs. Events are kept.

Slack stays dry-run: posts are kept and shown, nothing is sent.
"""

from __future__ import annotations

import asyncio
import json
import time
from collections import deque
from pathlib import Path
from typing import Any, Callable, Dict, List, Optional

from . import recipient
from .model import Viewpoint
from .registry import Registry
from .tree import Config, Context, next_actions, statuses, structure, sweep

EVENT_RING = 2000
POLL_EVENTS = 200


class EventLog:
    """Append-only JSONL; seq = line index, so `since` survives restarts."""

    def __init__(self, path: Path):
        self.path = path
        path.parent.mkdir(parents=True, exist_ok=True)
        lines = path.read_text().splitlines() if path.exists() else []
        self.seq = len(lines)
        self.ring = deque((json.loads(l) for l in lines[-EVENT_RING:]), maxlen=EVENT_RING)

    def append(self, rec: dict) -> dict:
        rec = {"seq": self.seq, **rec}
        self.seq += 1
        self.ring.append(rec)
        with self.path.open("a") as f:
            f.write(json.dumps(rec, default=str) + "\n")
        return rec

    def since(self, seq: int, limit: int = POLL_EVENTS) -> List[dict]:
        """Events with seq >= `seq`; a negative `seq` means the latest `limit`."""
        if seq < 0:
            return list(self.ring)[-limit:]
        return [r for r in self.ring if r["seq"] >= seq][:limit]


class MailroomCore:
    def __init__(self, ports: Callable[[], Dict[str, Any]],
                 viewpoints: Callable[[Optional[List[int]]], Any],
                 data_dir: Path, notifier=None, config: Optional[Config] = None,
                 tick_s: float = 0.05, people=None):
        """`ports()` returns mover/camera/perception/reader/gripper; `viewpoints(levels)` returns
        (or is a coroutine returning) the sweep's viewpoints."""
        from .viam_io import DryRunNotifier  # noqa: F401 - imported lazily: viam_io needs the SDK
        self.ports, self.viewpoints = ports, viewpoints
        self.data = Path(data_dir)
        self.data.mkdir(parents=True, exist_ok=True)
        self.registry = Registry(self.data / "registry.json")
        self.log = EventLog(self.data / "events.jsonl")
        self.notifier = notifier or DryRunNotifier()
        self.config = config or Config()
        self.people = people or recipient.load_roster()
        self.tick_s = tick_s
        self.ctx: Optional[Context] = None
        self.task: Optional[asyncio.Task] = None
        self.state = "idle"
        self.sweep_id = 0
        self.result = ""
        self.last_error = ""
        self.ground_truth: List[str] = []   # set by the service: ground-truth mode parts
        self.view = None                    # the latest annotated frame (PIL), for mailroom-view
        self.view_seq, self.view_t = 0, 0.0
        self.lock = self.data / "sweep.lock"
        if self.lock.exists():
            self.last_error = f"restarted mid-sweep ({self.lock.read_text().strip()})"
            self.log.append({"t": time.time(), "leaf": "service", "ok": False,
                             "reason": "restarted_mid_sweep", "evidence": {}})
            self.lock.unlink()
        sweeps = self.data / "sweeps.jsonl"
        if sweeps.exists():
            self.sweep_id = len(sweeps.read_text().splitlines())

    # --- state -----------------------------------------------------------------------------
    def _status(self) -> str:
        if self.state in ("running", "pausing") and self.ctx is not None and not self.ctx.gate.open:
            return "paused" if self.ctx.running is None else "pausing"
        return self.state

    def _control(self, name: str, cmd: dict, ok: bool, why: str = "") -> dict:
        self.log.append({"t": time.time(), "leaf": "control", "ok": ok, "reason": why,
                         "evidence": {"command": name, "client_id": cmd.get("client_id")}})
        return {"ok": ok, "reason": why, "status": self._status()}

    async def _run(self, ctx: Context) -> None:
        self.lock.write_text(f"sweep {self.sweep_id}")
        t0 = time.time()
        try:
            st = await sweep(ctx, tick_s=self.tick_s)
            self.result = st.name.lower()
            self.state = "idle"
        except asyncio.CancelledError:
            self.result = "stopped"
            raise
        except Exception as e:  # noqa: BLE001 - the service stays up; the app shows it
            self.result, self.state = "error", "error"
            self.last_error = f"{type(e).__name__}: {e}"[:300]
        finally:
            with (self.data / "sweeps.jsonl").open("a") as f:
                f.write(json.dumps({"sweep": self.sweep_id, "start": t0, "end": time.time(),
                                    "result": self.result, "ground_truth": self.ground_truth,
                                    "stats": dict(ctx.stats)}) + "\n")
            if self.lock.exists():
                self.lock.unlink()

    def set_view(self, im) -> None:
        self.view, self.view_seq, self.view_t = im, self.view_seq + 1, time.time()

    # --- commands ----------------------------------------------------------------------------
    async def start(self, cmd: dict) -> dict:
        if self.task is not None and not self.task.done():
            return self._control("start", cmd, False, "already running")
        levels = cmd.get("levels")
        vps = self.viewpoints([int(l) for l in levels] if levels else None)
        if asyncio.iscoroutine(vps):
            vps = await vps
        ports = self.ports()
        self.ctx = Context(**ports, notifier=self.notifier, registry=self.registry,
                           people=self.people, viewpoints=list(vps), config=self.config,
                           on_event=self.log.append, frame_dir=self.data / "frames",
                           on_view=self.set_view)
        self.sweep_id += 1
        self.state, self.result, self.last_error = "running", "", ""
        self.task = asyncio.get_running_loop().create_task(self._run(self.ctx))
        out = self._control("start", cmd, True)
        out["sweep_id"] = self.sweep_id
        if self.ground_truth:
            self.log.append({"t": time.time(), "leaf": "service", "ok": True, "reason": "ground_truth",
                             "evidence": {"ground_truth": self.ground_truth}})
        return out

    async def stop(self, cmd: dict, why: str = "stopped") -> dict:
        if self.task is None or self.task.done():
            return self._control("stop", cmd, False, "not running")
        self.state = "stopping"
        self.task.cancel()
        try:
            await asyncio.wait_for(asyncio.shield(self.task), 10.0)
        except (asyncio.CancelledError, asyncio.TimeoutError):
            pass
        err = ""
        try:
            await asyncio.wait_for(self.ctx.mover.stop(), 10.0)
        except Exception as e:  # noqa: BLE001
            err = f"arm.stop failed: {e}"[:200]
        self.state = "idle" if not err else "error"
        self.last_error = err or why
        return self._control("stop", cmd, not err, err)

    def pause(self, cmd: dict) -> dict:
        if self._status() not in ("running",):
            return self._control("pause", cmd, False, f"not running ({self._status()})")
        self.ctx.gate.open = False
        return self._control("pause", cmd, True)

    def resume(self, cmd: dict) -> dict:
        if self._status() not in ("paused", "pausing"):
            return self._control("resume", cmd, False, f"not paused ({self._status()})")
        self.ctx.gate.open, self.ctx.gate.steps = True, 0
        return self._control("resume", cmd, True)

    def step(self, cmd: dict) -> dict:
        if self._status() != "paused":
            return self._control("step", cmd, False, f"not paused ({self._status()})")
        self.ctx.gate.steps += 1
        return self._control("step", cmd, True)

    def poll(self, cmd: dict) -> dict:
        ctx = self.ctx
        out = {"state": self._status(), "sweep_id": self.sweep_id, "result": self.result,
               "ground_truth": self.ground_truth,
               "last_error": self.last_error, "event_seq": self.log.seq,
               "registry_version": self.registry.version,
               "view_seq": self.view_seq, "view_age_s": round(time.time() - self.view_t, 1) if self.view_t else None,
               "events": self.log.since(int(cmd.get("since", self.log.seq)))}
        if ctx is not None and ctx.root is not None:
            tip = ctx.running or ctx.waiting
            out.update({
                "tree_version": self.sweep_id,
                "statuses": statuses(ctx.root),
                "tip": str(tip.id) if tip else None,
                "current": {"leaf": tip.name if tip else None,
                            "elapsed_s": round(time.monotonic() - tip.t0, 2) if ctx.running else 0.0,
                            "candidate": ctx.current.id if ctx.current else None},
                "progress": {"viewpoints": [ctx.vp_i, len(ctx.viewpoints)],
                             "packages": [len(ctx.taken), len(ctx.candidates)]},
                "stats": dict(ctx.stats), **next_actions(ctx)})
            if cmd.get("tree_version") != self.sweep_id:
                out["tree"] = structure(ctx.root)
        return out

    def packages(self, cmd: dict) -> dict:
        want = cmd.get("status")
        rows = [vars(e) for e in self.registry.entries.values() if not want or e.status == want]
        return {"registry_version": self.registry.version,
                "packages": sorted(rows, key=lambda r: -r["updated_at"])}

    def reset(self, cmd: dict) -> dict:
        if self.task is not None and not self.task.done():
            return self._control("reset", cmd, False, "a sweep is running")
        n = self.registry.reset()
        if hasattr(self.notifier, "posts"):
            self.notifier.posts = []
        out = self._control("reset", cmd, True)
        out["forgot"] = n
        return out

    def configure(self, cmd: dict) -> dict:
        if "standoff_mm" in cmd:
            self.config.standoff_mm = float(cmd["standoff_mm"])
        if "summary" in cmd:
            self.config.summary = bool(cmd["summary"])
        return self._control("config", cmd, True) | {"config": vars(self.config)}

    async def do_command(self, cmd: dict) -> dict:
        name = cmd.get("command")
        if name == "poll":
            return self.poll(cmd)
        if name == "tree":
            return {"tree": structure(self.ctx.root) if self.ctx and self.ctx.root else None,
                    "tree_version": self.sweep_id}
        if name == "packages":
            return self.packages(cmd)
        if name == "posts":
            posts = getattr(self.notifier, "posts", [])
            return {"posts": posts[int(cmd.get("since", 0)):], "count": len(posts)}
        if name == "start":
            return await self.start(cmd)
        if name == "stop":
            return await self.stop(cmd)
        if name in ("pause", "resume", "step"):
            return getattr(self, name)(cmd)
        if name == "reset":
            return self.reset(cmd)
        if name == "config":
            return self.configure(cmd)
        raise ValueError(f"unknown command {name!r}")

    async def close(self, why: str = "closed") -> None:
        if self.task is not None and not self.task.done():
            await self.stop({}, why)


def viewpoint_levels(vps: List[Viewpoint]) -> List[int]:
    return sorted({v.level for v in vps})
