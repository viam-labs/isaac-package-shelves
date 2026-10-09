"""What the tree needs from the world. Real implementations: mailroom/viam_io.py.
Fakes: mailroom/fakes.py. Learned skills implement the same calls (Skill below)."""

from __future__ import annotations

from typing import List, Optional, Protocol

from .model import Candidate, Frame, Outcome, Reading, Viewpoint


class Mover(Protocol):
    async def look_from(self, vp: Viewpoint) -> Outcome: ...
    async def look_at_label(self, c: Candidate, standoff_mm: float) -> Outcome: ...
    async def stop(self) -> None: ...


class Camera(Protocol):
    async def capture(self, vp: Optional[Viewpoint]) -> Frame: ...


class Perception(Protocol):
    async def locate(self, frame: Frame) -> List[Candidate]:
        """Detect packages and labels in one survey frame and place them on the shelf."""


class Reader(Protocol):
    async def read(self, frame: Frame, c: Candidate) -> Reading: ...

    async def read_all(self, frame: Frame) -> List[Reading]:
        """Every label-like region in a frame where nothing says which package is meant (the
        inspection camera): each detected label, then the whole frame."""


class Gripper(Protocol):
    async def is_holding(self) -> bool: ...


class Handler(Protocol):
    """Pick-and-turn: draw a package whose label isn't visible off the shelf, show its faces
    to the inspection camera, put it back where it was. Each call fails with a reason code
    (model.TOO_SMALL, TOO_DEEP, TOO_HEAVY, NO_GRIP, DROPPED, UNREACHABLE, PUT_BACK_FAILED)."""
    async def pick(self, c: Candidate) -> Outcome: ...
    def views(self) -> List[str]: ...
    async def show(self, view: str) -> Outcome: ...
    async def capture(self) -> Frame: ...
    async def put_back(self, c: Candidate) -> Outcome: ...


class Notifier(Protocol):
    async def post(self, text: str) -> None: ...


class Skill(Protocol):
    """The seam for a learned policy (review: Learned leaves). obs come from robot sensors
    only; success is judged from robot sensors only; the trainer alone may use sim state."""
    async def run(self, obs: dict, goal: dict, deadline_s: float) -> Outcome: ...
