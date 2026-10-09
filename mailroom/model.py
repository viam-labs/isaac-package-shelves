"""Plain data passed between leaves. Nothing here comes from the simulator's ground truth."""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any, Dict, List, Optional, Tuple

# Reason codes. Leaves write one on failure; branches route on them (review finding 5).
NOT_VISIBLE = "not_visible"          # no shipping label seen on this package
UNREACHABLE = "unreachable"          # the planner can't get the camera there
UNREADABLE = "unreadable"            # close view taken, nothing usable read
LOW_CONFIDENCE = "low_confidence"    # text read, recipient not matched with confidence
HOLDING = "holding"                  # the gripper holds something it shouldn't
NOTIFY_FAILED = "notify_failed"
ERROR = "error"
# pick-and-turn (the manipulation branch)
TOO_SMALL = "too_small"              # no face the cups fit on
TOO_DEEP = "too_deep"                # can't be drawn clear of the shelf from this station
TOO_HEAVY = "too_heavy"              # the grip's margin was too thin once it took the weight
NO_GRIP = "no_grip"                  # no cup sealed
DROPPED = "dropped"                  # let go while carrying: someone must look
PUT_BACK_FAILED = "put_back_failed"  # read (or not) but couldn't be returned to its place
UNREAD_TURNED = "unread_turned"      # turned to every side, no recipient read
NOT_TURNABLE = (TOO_SMALL, TOO_DEEP, TOO_HEAVY, NO_GRIP, UNREAD_TURNED)   # retrying won't help


@dataclass
class Outcome:
    ok: bool
    reason: str = ""
    evidence: Dict[str, Any] = field(default_factory=dict)


@dataclass(frozen=True)
class Viewpoint:
    shelf: str
    level: int
    eye_mm: Tuple[float, float, float]
    look: Tuple[float, float, float]        # unit vector the camera looks along (world)
    target_mm: Optional[Tuple[float, float, float]] = None   # what the view is aimed at, if a fallback moves the eye


@dataclass
class Frame:
    image: Any                               # PIL image (real) or a stand-in (fakes)
    viewpoint: Optional[Viewpoint]
    camera_pose: Any = None                  # world pose the image was taken from
    depth: Any = None                        # (H, W) uint16 mm along the optical axis, or None


@dataclass
class Candidate:
    """One package as perceived in this sweep."""
    id: str
    shelf: str
    level: int
    bay: int
    position_mm: List[float]                 # world, front-face (or label) centre
    size_mm: List[float]                     # front face width x height, perceived
    label_visible: bool
    label_normal: List[float] = field(default_factory=lambda: [-1.0, 0.0, 0.0])
    fingerprint: str = ""                    # dHash hex of the label crop, else the package crop
    reason: str = ""                         # why it wasn't handled, if it wasn't
    stale: bool = False
    pixel_box: Optional[List[float]] = None  # where it was in the frame that found it (overlay)
    depth_mm: Optional[float] = None         # front to back, when the survey saw its top
    package: Optional[Dict[str, float]] = None   # the package around a seen label: front_x, y, width, height, depth


@dataclass
class Reading:
    tracking: str = ""
    carrier: str = ""
    ship_to: List[str] = field(default_factory=list)   # OCR lines of the SHIP TO block
    symbols: Dict[str, List[str]] = field(default_factory=dict)  # allowlisted formats only
    marks: List[Dict[str, Any]] = field(default_factory=list)    # {box, text, kind} for the overlay
