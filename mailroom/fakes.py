"""A synthetic shelf for testing the tree without Isaac, Viam, the vision models or OCR.

The world is a list of FakePackage. The fakes see it the way the robot would: a viewpoint
sees the packages on its level within its field of view; a close look reads what that
package's label allows (`read` = ok | garbled | tracking_only | nothing). The world is
also the scorer: tests compare what was posted with the packages' truth.
"""

from __future__ import annotations

import asyncio
import hashlib
from dataclasses import dataclass, field
from typing import Dict, List, Optional

from .model import Candidate, Frame, Outcome, Reading, Viewpoint

BAY_MM = 300.0


@dataclass
class FakePackage:
    id: str
    shelf: str
    level: int
    y_mm: float                          # along the shelf
    z_mm: float
    recipient: str = ""
    mailstop: str = ""
    tracking: str = ""
    label_visible: bool = True
    read: str = "ok"
    size_mm: List[float] = field(default_factory=lambda: [300.0, 200.0])
    fingerprint: str = ""
    label_side: str = "front"            # where the label is when it isn't visible: side_0 .. back
    pick: str = "ok"                     # ok | too_small | too_deep | too_heavy | no_grip | drop

    def __post_init__(self):
        self.fingerprint = self.fingerprint or hashlib.sha1(self.id.encode()).hexdigest()[:16]


class FakeWorld:
    def __init__(self, packages: List[FakePackage], reachable_levels=(3, 4, 5),
                 shelf_front_x: float = 450.0, half_fov_mm: float = 300.0):
        self.packages = packages
        self.reachable_levels = set(reachable_levels)
        self.front_x = shelf_front_x
        self.half_fov = half_fov_mm
        self.pose: Optional[Viewpoint] = None
        self.close_to: Optional[str] = None
        self.posts: List[str] = []
        self.moves = 0
        self.holding = False
        self.fail_posts = 0              # the next N posts raise
        self.move_s = 0.0                # how long a move takes (cancellable)
        self.stops = 0                   # arm.stop() calls

    def viewpoints(self, shelf: str, levels, ys, z_of) -> List[Viewpoint]:
        return [Viewpoint(shelf, lv, (self.front_x - 300.0, y, z_of(lv)), (1.0, 0.0, 0.0))
                for lv in levels for y in ys]


class FakeMover:
    def __init__(self, w: FakeWorld):
        self.w = w

    async def look_from(self, vp: Viewpoint) -> Outcome:
        await asyncio.sleep(self.w.move_s)
        self.w.moves += 1
        if vp.level not in self.w.reachable_levels:
            return Outcome(False, "unreachable")
        self.w.pose, self.w.close_to = vp, None
        return Outcome(True)

    async def look_at_label(self, c: Candidate, standoff_mm: float) -> Outcome:
        await asyncio.sleep(self.w.move_s)
        self.w.moves += 1
        if c.level not in self.w.reachable_levels:
            return Outcome(False, "unreachable")
        self.w.close_to = c.fingerprint
        return Outcome(True)

    async def stop(self) -> None:
        self.w.stops += 1


class FakeCamera:
    def __init__(self, w: FakeWorld):
        self.w = w

    async def capture(self, vp) -> Frame:
        return Frame(image=None, viewpoint=vp or self.w.pose)


class FakePerception:
    def __init__(self, w: FakeWorld):
        self.w = w

    async def locate(self, frame: Frame) -> List[Candidate]:
        vp = frame.viewpoint
        out = []
        for p in self.w.packages:
            if p.shelf == vp.shelf and p.level == vp.level and abs(p.y_mm - vp.eye_mm[1]) <= self.w.half_fov:
                out.append(Candidate("", p.shelf, p.level, int((p.y_mm + 1500) // BAY_MM),
                                     [self.w.front_x, p.y_mm, p.z_mm], list(p.size_mm),
                                     p.label_visible,
                                     fingerprint=p.fingerprint if p.label_visible else ""))
        return out


class FakeReader:
    def __init__(self, w: FakeWorld):
        self.w = w

    async def read(self, frame: Frame, c: Candidate) -> Reading:
        p = next((p for p in self.w.packages if p.fingerprint == self.w.close_to), None)
        if p is None or p.read == "nothing":
            return Reading()
        if p.read == "tracking_only":
            return Reading(tracking=p.tracking, carrier="SWIFTLANE")
        name = p.recipient if p.read == "ok" else p.recipient[:1] + "."   # garbled: "A."
        return Reading(tracking=p.tracking, carrier="SWIFTLANE",
                       ship_to=[name] + ([p.mailstop] if p.read == "ok" else []))


class FakeHandler:
    """Pick-and-turn on the fake shelf: a package shows its label in the view named by its
    label_side; pick outcomes as the package says."""
    VIEWS = ["side_90", "side_0", "side_270", "side_180", "back"]

    def __init__(self, w: FakeWorld):
        self.w = w
        self.held: Optional[FakePackage] = None
        self.view: Optional[str] = None
        self.picks = 0
        self.put_backs = 0

    def _pkg(self, c: Candidate) -> Optional[FakePackage]:
        return next((p for p in self.w.packages if p.level == c.level and abs(p.y_mm - c.position_mm[1]) < 1), None)

    async def pick(self, c: Candidate) -> Outcome:
        await asyncio.sleep(self.w.move_s)
        p = self._pkg(c)
        self.picks += 1
        if p is None:
            return Outcome(False, "no_grip")
        if p.pick in ("too_small", "too_deep", "too_heavy", "no_grip"):
            return Outcome(False, p.pick)
        self.held, self.w.holding = p, True
        return Outcome(True)

    def views(self) -> List[str]:
        return list(self.VIEWS)

    async def show(self, view: str) -> Outcome:
        if self.held is None:
            return Outcome(False, "dropped")
        if self.held.pick == "drop" and view == "side_0":
            self.held, self.w.holding = None, False
            return Outcome(False, "dropped")
        self.view = view
        return Outcome(True)

    async def capture(self) -> Frame:
        return Frame(image=None, viewpoint=None, camera_pose=("inspect", self.view))

    async def put_back(self, c: Candidate) -> Outcome:
        if self.held is None:
            return Outcome(False, "dropped")
        self.held, self.w.holding = None, False
        self.put_backs += 1
        return Outcome(True)


def _fake_read_all(w: FakeWorld, handler: "FakeHandler"):
    async def read_all(frame: Frame) -> List[Reading]:
        p = handler.held
        if p is None or frame.camera_pose != ("inspect", p.label_side) or p.read == "nothing":
            return [Reading()]
        if p.read == "tracking_only":
            return [Reading(tracking=p.tracking)]
        name = p.recipient if p.read == "ok" else p.recipient[:1] + "."
        return [Reading(tracking=p.tracking, ship_to=[name] + ([p.mailstop] if p.read == "ok" else []))]
    return read_all


class FakeGripper:
    def __init__(self, w: FakeWorld):
        self.w = w

    async def is_holding(self) -> bool:
        return self.w.holding


class FakeNotifier:
    def __init__(self, w: FakeWorld):
        self.w = w

    async def post(self, text: str) -> None:
        if self.w.fail_posts:
            self.w.fail_posts -= 1
            raise RuntimeError("slack down")
        self.w.posts.append(text)


def ports(w: FakeWorld, handler: bool = False) -> Dict[str, object]:
    out = dict(mover=FakeMover(w), camera=FakeCamera(w), perception=FakePerception(w),
               reader=FakeReader(w), gripper=FakeGripper(w), notifier=FakeNotifier(w))
    if handler:
        h = FakeHandler(w)
        out["handler"] = h
        out["reader"].read_all = _fake_read_all(w, h)
    return out
