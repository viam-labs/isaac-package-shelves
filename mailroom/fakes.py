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


def ports(w: FakeWorld) -> Dict[str, object]:
    return dict(mover=FakeMover(w), camera=FakeCamera(w), perception=FakePerception(w),
                reader=FakeReader(w), gripper=FakeGripper(w), notifier=FakeNotifier(w))
