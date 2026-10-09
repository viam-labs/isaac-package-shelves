"""The tree's ports on a real Viam machine (the Isaac cell, or later the robot).

Everything here uses what a real site would have: the arm, gripper, cameras and motion
service, the shelves' frames and collision boxes in the frame system, vision services, and
the images. Nothing reads the simulator's records (tests/test_no_oracle.py enforces it).

Assumptions to check on the live cell (first run of probes/mailroom_run.py):
- the wrist camera is level when commanded with OV theta CAM_THETA, so image right is
  look x up and image down is look x right;
- labels sit on package front faces, LABEL_SETBACK_MM behind the shelf front.
"""

from __future__ import annotations

import asyncio
import io
import json
import math
import os
import re
from dataclasses import dataclass
from pathlib import Path
from typing import Dict, List, Optional, Tuple

# The SDK's proxy sockets go here, never /tmp: the module's data dir when run as a module
# (its install dir is replaced on upgrade), else the repo's .scratch.
_SCRATCH = (Path(os.environ["VIAM_MODULE_DATA"]) / "tmp" if os.environ.get("VIAM_MODULE_DATA")
            else Path(__file__).resolve().parent.parent / ".scratch" / "tmp")
_SCRATCH.mkdir(parents=True, exist_ok=True)
os.environ["TMPDIR"] = str(_SCRATCH)
import tempfile  # noqa: E402

tempfile.tempdir = str(_SCRATCH)

import viam.services.generic  # noqa: E402,F401  (register before connecting)
import viam.services.vision  # noqa: E402,F401
import zxingcpp  # noqa: E402
from PIL import Image  # noqa: E402
from viam.components.camera import Camera as ViamCamera  # noqa: E402
from viam.components.gripper import Gripper as ViamGripper  # noqa: E402
from viam.components.arm import Arm  # noqa: E402
from viam.media.utils.pil import pil_to_viam_image, viam_to_pil_image  # noqa: E402
from viam.media.video import CameraMimeType  # noqa: E402
from viam.proto.common import (Geometry, GeometriesInFrame, Pose, PoseInFrame,  # noqa: E402
                               RectangularPrism, Vector3, WorldState)
from viam.robot.client import RobotClient  # noqa: E402
from viam.rpc.dial import DialOptions  # noqa: E402
from viam.services.motion import MotionClient  # noqa: E402
from viam.services.vision import VisionClient  # noqa: E402

from . import geometry as geo  # noqa: E402
from .fingerprint import dhash  # noqa: E402
from .model import UNREACHABLE, Candidate, Frame, Outcome, Reading, Viewpoint  # noqa: E402

CAM = "wrist-cam"
CAM_THETA = -90.0           # measured (label_read.py): keeps the wrist image upright
SURVEY_STANDOFF_MM = 300.0  # G3: scan poses at 250-350 mm
LOOK_ABOVE_DECK_MM = 330.0     # eye height above the deck: over the packages, looking down
AIM_DEPTH_MM = 200.0           # survey views aim this far into the bay...
AIM_ABOVE_MM = 60.0            # ...this high over its deck (~30 deg down from a full-height eye)
MAX_EYE_Z_MM = 1500.0          # above this the planner can't place the wrist camera (live: 1640 failed)
LABEL_SETBACK_MM = 45.0     # labels are 20-70 mm behind the shelf front
BAY_MM = 300.0
SETTLE_S = 0.4
HFOV_DEG = 90.0             # D455 colour lens, used when the camera reports no intrinsics
SYMBOLS = ("Code128", "PDF417", "MaxiCode")   # carrier barcodes; anything else is ignored
MAILSTOP_HINT = re.compile(r"[A-Z]{2,4}-?\d?\s*/\s*\d{3}|[A-Z]{2}\s*\d{5}\b")   # mailstop, or "NY 10571" (OCR often drops spaces)
TRACKING_RE = re.compile(r"^[A-Z]{1,3}\d{10,22}$|^1Z[0-9A-Z]{16}$|^\d{12,22}$")


async def connect(address: str = "", secrets: str = "") -> RobotClient:
    """Cloud machine with an API key file ({"address","api_key_id","api_key"}), else the
    local insecure viam-server."""
    secrets = secrets or os.environ.get("PKGSHELF_SECRETS", "")
    if secrets:
        s = json.loads(Path(secrets).read_text())
        opts = RobotClient.Options.with_api_key(api_key=s["api_key"], api_key_id=s["api_key_id"])
        address = address or s["address"]
    else:
        opts = RobotClient.Options(dial_options=DialOptions(insecure=True, disable_webrtc=True))
        address = address or "localhost:8097"
    opts.timeout = 60
    return await RobotClient.at_address(address, opts)


# --- shelf geometry from the frame system ------------------------------------------------------

@dataclass
class Deck:
    shelf: str
    level: int
    top_z: float
    front_x: float          # world x of the shelf front (shelves facing the arm, -x)
    y_min: float
    y_max: float


def _yaw(frame) -> float:
    o = frame.pose_in_observer_frame.pose
    if abs(o.o_x) > 1e-6 or abs(o.o_y) > 1e-6:
        raise ValueError("only shelves rotated about z are supported")
    return math.radians(o.theta) * (1.0 if o.o_z >= 0 else -1.0)


async def decks(robot: RobotClient, shelf: str) -> List[Deck]:
    """The shelf's levels from its `<shelf>-level-N` collision boxes. Supports a shelf frame
    rotated about z under world, with level frames under it (configs/machine.json)."""
    parts = {p.frame.reference_frame: p.frame for p in await robot.get_frame_system_config()}
    sf = parts[shelf]
    sp, syaw = sf.pose_in_observer_frame.pose, _yaw(sf)
    out = []
    for name, fr in parts.items():
        m = re.fullmatch(re.escape(shelf) + r"-level-(\d+)", name)
        if not m or fr.pose_in_observer_frame.reference_frame != shelf:
            continue
        lp = fr.pose_in_observer_frame.pose
        box = fr.physical_object.box.dims_mm
        c, s = math.cos(syaw), math.sin(syaw)
        cx, cy = sp.x + c * lp.x - s * lp.y, sp.y + s * lp.x + c * lp.y
        # the box's local y is the shelf depth; local x the width
        half_w, half_d = box.x / 2, box.y / 2
        ax = (c * 1.0, s * 1.0)                   # local x in world
        ay = (-s, c)                              # local y in world
        xs = [cx + ax[0] * a + ay[0] * b for a in (-half_w, half_w) for b in (-half_d, half_d)]
        ys = [cy + ax[1] * a + ay[1] * b for a in (-half_w, half_w) for b in (-half_d, half_d)]
        out.append(Deck(shelf, int(m.group(1)), sp.z + lp.z + box.z / 2, min(xs), min(ys), max(ys)))
    return sorted(out, key=lambda d: d.level)


def viewpoints(dks: List[Deck], levels=None, spacing_mm: float = 450.0) -> List[Viewpoint]:
    """Survey views: SURVEY_STANDOFF_MM in front of the shelf and LOOK_ABOVE_DECK_MM over the
    deck (at most MAX_EYE_Z_MM), aimed at a point AIM_DEPTH_MM into the bay and AIM_ABOVE_MM
    over its deck. Aiming, not a fixed tilt: the top level's eye is capped low, and tilted
    the same 31 deg down it looked at the level below with its own packages cut off at the
    top of the frame (live, gen1 pilot)."""
    out = []
    for d in dks:
        if levels and d.level not in levels:
            continue
        n = max(1, math.ceil((d.y_max - d.y_min) / spacing_mm))
        for i in range(n):
            y = d.y_min + (i + 0.5) * (d.y_max - d.y_min) / n
            eye = (d.front_x - SURVEY_STANDOFF_MM, y, min(d.top_z + LOOK_ABOVE_DECK_MM, MAX_EYE_Z_MM))
            target = (d.front_x + AIM_DEPTH_MM, y, d.top_z + AIM_ABOVE_MM)
            out.append(Viewpoint(d.shelf, d.level, eye, _aim(eye, target), target))
    return out


def _aim(eye, target):
    return _unit([target[i] - eye[i] for i in range(3)])


# --- ports -----------------------------------------------------------------------------------

def _cross(a, b):
    return (a[1] * b[2] - a[2] * b[1], a[2] * b[0] - a[0] * b[2], a[0] * b[1] - a[1] * b[0])


def _unit(v):
    n = math.sqrt(sum(x * x for x in v))
    return tuple(x / n for x in v)


OBSTACLE_MARGIN_MM = 120.0     # beside a perceived label: the package is wider than its label
LABEL_CLEAR_MM = 10.0          # an obstacle's face sits this far in front of the label


def package_boxes(cands: List[Candidate], dks: List["Deck"]) -> List[dict]:
    """Where the perceived packages are, as conservative world boxes for the planner.

    A package is known by its label: for a front label, everything from the label back to
    the shelf's back and from the deck up to just above the label; for a label on top, the
    space under it down to the deck. The live cell showed why: with only the shelves in the
    planner's world the cups pushed a carton aside while the camera read its label."""
    decks = {(d.shelf, d.level): d for d in dks}
    out = []
    for c in cands:
        d = decks.get((c.shelf, c.level))
        if d is None:
            continue
        x, y, z = c.position_mm
        w, h = (c.size_mm + [0.0, 0.0])[:2]
        top_label = abs(c.label_normal[2]) > 0.7
        half_w = max(w / 2 + OBSTACLE_MARGIN_MM, 150.0)
        back = d.front_x + 610.0
        if top_label:
            x0, x1 = x - max(h / 2 + OBSTACLE_MARGIN_MM, 150.0), x + max(h / 2 + OBSTACLE_MARGIN_MM, 150.0)
            z0, z1 = d.top_z, z + LABEL_CLEAR_MM
        else:
            x0, x1 = x - LABEL_CLEAR_MM, back
            z0, z1 = d.top_z, z + h / 2 + 40.0
        x0 = max(x0, d.front_x - 20.0)
        if x1 - x0 < 5 or z1 - z0 < 5:
            continue
        out.append({"label": f"pkg-{c.id or len(out)}", "center": [(x0 + x1) / 2, y, (z0 + z1) / 2],
                    "dims": [x1 - x0, 2 * half_w, z1 - z0]})
    return out


def world_state(boxes: List[dict]) -> Optional[WorldState]:
    if not boxes:
        return None
    return WorldState(obstacles=[GeometriesInFrame(reference_frame="world", geometries=[
        Geometry(center=Pose(x=b["center"][0], y=b["center"][1], z=b["center"][2], o_x=0, o_y=0, o_z=1, theta=0),
                 box=RectangularPrism(dims_mm=Vector3(x=b["dims"][0], y=b["dims"][1], z=b["dims"][2])),
                 label=b["label"]) for b in boxes])])


def project(frame: Frame, point) -> Optional[Tuple[float, float]]:
    """World point (mm) to pixel in `frame` (geometry.py's camera model). None when behind
    the camera."""
    return geo.project(frame, point)


def project_box(frame: Frame, corners) -> Optional[List[float]]:
    pts = [project(frame, c) for c in corners]
    if any(p is None for p in pts):
        return None
    xs, ys = [p[0] for p in pts], [p[1] for p in pts]
    W, H = frame.image.width, frame.image.height
    box = [max(0.0, min(xs)), max(0.0, min(ys)), min(W - 1.0, max(xs)), min(H - 1.0, max(ys))]
    return box if box[2] > box[0] and box[3] > box[1] else None


class Mover:
    def __init__(self, motion, arm, dks: Optional[List["Deck"]] = None):
        self.motion, self.arm = motion, arm
        self.dks = dks or []
        self.obstacles: List[dict] = []      # perceived packages (set_known)

    def set_known(self, cands: List[Candidate]) -> None:
        self.obstacles = package_boxes(cands, self.dks)
        self.pose: Optional[Tuple[tuple, tuple]] = None     # (eye, look) last commanded

    async def _look(self, eye, look) -> Outcome:
        look = _unit(look)
        pose = Pose(x=eye[0], y=eye[1], z=eye[2], o_x=look[0], o_y=look[1], o_z=look[2],
                    theta=CAM_THETA)
        try:
            # Shelves, table and floor are in the frame system; the packages perceived so far
            # this sweep are passed as a WorldState (package_boxes).
            await self.motion.move(component_name=CAM, world_state=world_state(self.obstacles),
                                   destination=PoseInFrame(reference_frame="world", pose=pose))
        except Exception as e:  # noqa: BLE001
            return Outcome(False, UNREACHABLE, {"error": str(e)[:200]})
        self.pose = (tuple(eye), look)
        await asyncio.sleep(SETTLE_S)
        return Outcome(True)

    async def look_from(self, vp: Viewpoint) -> Outcome:
        """The survey view, else nearby ones: lower, then toward the shelf's middle (live: a
        level-4 view at y=-305 was unreachable and the carton under it never seen)."""
        x, y, z = vp.eye_mm
        last = None
        for dz, dy in ((0, 0), (-100, 0), (0, -0.4 * y), (-100, -0.4 * y), (-180, -0.6 * y)):
            eye = (x, y + dy, z + dz)
            out = await self._look(eye, _aim(eye, vp.target_mm) if vp.target_mm else vp.look)
            if out.ok:
                if dz or dy:
                    out.evidence = {"moved_mm": [0, round(dy), dz]}
                return out
            last = out
        return last

    def label_views(self, c: Candidate, standoff_mm: float):
        """Close views of a label, best first. A view is tipped from the label's normal
        toward the arm (a label on top of flat mail deep in a bay can't be seen from
        straight above: the wrist can't get there, and a level camera has no roll looking
        straight down). Ranked by how many pixels a millimetre of label gets, cos(view
        angle) / distance, so a nearer, squarer view comes first; views more than 55 deg
        off the normal come last (the clutter run read nothing at 65). Live: square-on views
        of top labels gave 'zero IK solutions' and 'pose too far'."""
        n = _unit(c.label_normal)
        out = (-1.0, 0.0, 0.0)                       # toward the arm (shelves face -x)
        views, seen = [], set()
        for d in (standoff_mm, 220.0, 300.0):
            for tip in (0.0, 20.0, 35.0, 50.0, 65.0):
                t = math.radians(tip)
                v = _unit([n[i] * math.cos(t) + out[i] * math.sin(t) for i in range(3)])
                cos_v = sum(v[i] * n[i] for i in range(3))
                if cos_v < 0.3 or abs(v[2]) > 0.98:  # too grazing to read / no level roll
                    continue
                key = (round(d), tuple(round(x, 2) for x in v))
                if key in seen:
                    continue
                seen.add(key)
                views.append((math.degrees(math.acos(min(1.0, cos_v))) > 56.0, -cos_v / d, d, tip, v))
        for _, _, d, tip, v in sorted(views):
            yield d, tip, [c.position_mm[i] + v[i] * d for i in range(3)], [-x for x in v]

    async def look_at_label(self, c: Candidate, standoff_mm: float) -> Outcome:
        tried, last = 0, None
        for d, tip, eye, look in self.label_views(c, standoff_mm):
            tried += 1
            out = await self._look(eye, look)
            if out.ok:
                return Outcome(True, evidence={"standoff_mm": d, "tip_deg": tip, "tries": tried})
            last = out
        return Outcome(False, UNREACHABLE, {"tries": tried, **(last.evidence if last else {})})

    async def stop(self) -> None:
        await self.arm.stop()


def _viam(img):
    """A PIL image as the ViamImage a vision service takes."""
    return pil_to_viam_image(img, CameraMimeType.JPEG)


def _depth(data: bytes):
    """Viam raw depth (b"DEPTHMAP", uint64 BE width and height, uint16 BE mm) to (H, W) uint16."""
    import numpy as np
    w, h = int.from_bytes(data[8:16], "big"), int.from_bytes(data[16:24], "big")
    return np.frombuffer(data, dtype=">u2", count=w * h, offset=24).reshape(h, w).astype(np.uint16)


class Camera:
    def __init__(self, cam, mover: Mover):
        self.cam, self.mover = cam, mover
        self.fx: Optional[float] = None

    async def capture(self, vp: Optional[Viewpoint]) -> Frame:
        imgs, _ = await self.cam.get_images()
        colour = next((i for i in imgs if i.mime_type != CameraMimeType.VIAM_RAW_DEPTH), imgs[0])
        img = viam_to_pil_image(colour).convert("RGB")
        dep = next((i for i in imgs if i.mime_type == CameraMimeType.VIAM_RAW_DEPTH), None)
        depth = _depth(dep.data) if dep is not None else None
        if self.fx is None:
            try:
                k = (await self.cam.get_properties()).intrinsic_parameters
                self.fx = k.focal_x_px or None
            except Exception:  # noqa: BLE001
                self.fx = None
            self.fx = self.fx or (img.width / 2) / math.tan(math.radians(HFOV_DEG / 2))
        return Frame(image=img, viewpoint=vp, camera_pose=(self.mover.pose, self.fx), depth=depth)


class Perception:
    """Packages and labels in a survey frame, placed on the shelf.

    With vision services (`labels`, and optionally `packages`): shipping-label boxes, each
    placed by the depth inside it (a plane fit gives its centre, facing and size, so a label
    on top of flat mail is known to face up), and packages with no shipping label inside
    them, reported as label not visible. Without depth, labels are put on the shelf-front
    plane (LABEL_SETBACK_MM), facing out. Without a labels service, a PLACEHOLDER: barcode
    symbol positions stand in for label boxes, their contents discarded.
    """

    def __init__(self, dks: List[Deck], labels=None, packages=None, min_conf: float = 0.4,
                 package_conf: float = 0.5):
        self.dks = {(d.shelf, d.level): d for d in dks}
        self.labels, self.packages = labels, packages     # vision service clients, or None
        self.min_conf, self.package_conf = min_conf, package_conf

    def _ray_to_plane(self, frame: Frame, u: float, v: float, plane_x: float):
        e, d = geo.ray(frame, u, v)
        if abs(d[0]) < 1e-6:
            return None
        t = (plane_x - e[0]) / d[0]
        return [float(x) for x in e + t * d] if t > 0 else None

    def _level_of(self, shelf: str, z: float) -> Optional[int]:
        tops = sorted((d.top_z, lv) for (s, lv), d in self.dks.items() if s == shelf)
        below = [lv for top, lv in tops if top <= z + 10.0]
        return below[-1] if below else None

    async def _label_boxes(self, img) -> List[Tuple[float, float, float, float]]:
        if self.labels:
            dets = await self.labels.get_detections(_viam(img))
            return [(d.x_min, d.y_min, d.x_max, d.y_max) for d in dets
                    if d.class_name == "shipping_label" and d.confidence >= self.min_conf]
        boxes = []           # PLACEHOLDER: symbol positions; text discarded
        for r in zxingcpp.read_barcodes(img):
            p = r.position
            xs = [p.top_left.x, p.top_right.x, p.bottom_left.x, p.bottom_right.x]
            ys = [p.top_left.y, p.top_right.y, p.bottom_left.y, p.bottom_right.y]
            boxes.append((min(xs), min(ys), max(xs), max(ys)))
        return _merge_boxes(boxes, gap=60)

    async def _package_boxes(self, img) -> List[Tuple[float, float, float, float]]:
        if not self.packages:
            return []
        dets = await self.packages.get_detections(_viam(img))
        return [(d.x_min, d.y_min, d.x_max, d.y_max) for d in dets
                if d.class_name in ("box", "envelope", "mailer") and d.confidence >= self.package_conf]

    def _on_shelf(self, shelf: str, p) -> Optional[Tuple[int, "Deck"]]:
        level = self._level_of(shelf, p[2])
        d = self.dks.get((shelf, level))
        if d is None or not (d.y_min - 50 <= p[1] <= d.y_max + 50) or not (d.front_x - 80 <= p[0] <= d.front_x + 700):
            return None
        return level, d

    async def locate(self, frame: Frame) -> List[Candidate]:
        vp = frame.viewpoint
        d0 = self.dks[(vp.shelf, vp.level)]
        plane_x = d0.front_x + LABEL_SETBACK_MM
        out = []
        labels = await self._label_boxes(frame.image)
        for (x0, y0, x1, y1) in labels:
            got = geo.label_from_depth(frame, (x0, y0, x1, y1)) if frame.depth is not None else None
            if got is not None:
                mid, n, size = got
                mid, normal = [float(v) for v in mid], [round(float(v), 4) for v in n]
            else:
                mid = self._ray_to_plane(frame, (x0 + x1) / 2, (y0 + y1) / 2, plane_x)
                tl = self._ray_to_plane(frame, x0, y0, plane_x)
                br = self._ray_to_plane(frame, x1, y1, plane_x)
                if not mid or not tl or not br:
                    continue
                size, normal = [abs(tl[1] - br[1]), abs(tl[2] - br[2])], [-1.0, 0.0, 0.0]
            where = self._on_shelf(vp.shelf, mid)
            if where is None:
                continue
            level, d = where
            crop = frame.image.crop((int(x0), int(y0), int(x1), int(y1)))
            out.append(Candidate("", vp.shelf, level, int((mid[1] - d.y_min) // BAY_MM),
                                 [round(v, 1) for v in mid], [round(v, 1) for v in size],
                                 True, label_normal=normal, fingerprint=dhash(crop),
                                 pixel_box=[x0, y0, x1, y1]))
        if frame.depth is None:
            return out
        for (x0, y0, x1, y1) in await self._package_boxes(frame.image):
            if any(x0 <= (a + c) / 2 <= x1 and y0 <= (b + e) / 2 <= y1 for a, b, c, e in labels):
                continue                     # its label is above
            p = geo.depth_at(frame, (x0, y0, x1, y1))
            if p is None:
                continue
            where = self._on_shelf(vp.shelf, p)
            if where is None:
                continue
            level, d = where
            out.append(Candidate("", vp.shelf, level, int((p[1] - d.y_min) // BAY_MM),
                                 [round(float(v), 1) for v in p], [0.0, 0.0], False,
                                 pixel_box=[x0, y0, x1, y1]))
        return out


def _merge_boxes(boxes, gap: float):
    """Union boxes closer than `gap` px (the symbols of one label)."""
    boxes = [list(b) for b in boxes]
    merged = True
    while merged:
        merged = False
        for i in range(len(boxes)):
            for j in range(i + 1, len(boxes)):
                a, b = boxes[i], boxes[j]
                if a[0] - gap <= b[2] and b[0] - gap <= a[2] and a[1] - gap <= b[3] and b[1] - gap <= a[3]:
                    boxes[i] = [min(a[0], b[0]), min(a[1], b[1]), max(a[2], b[2]), max(a[3], b[3])]
                    del boxes[j]
                    merged = True
                    break
            if merged:
                break
    return [tuple(b) for b in boxes]


class Reader:
    """Carrier barcodes (allowlisted formats only) and OCR of the SHIP TO block, read from
    the label alone: found again in the close view (the labels service, else the
    candidate's label projected), other labels (stickers) blanked, then straightened onto
    the label's own plane from the depth and turned so its text runs level. The clutter run
    read "FRAGILE / WITH CARE" off a sticker and nothing off a 65 deg view without this."""

    def __init__(self, labels=None, min_conf: float = 0.3):
        self.ocr = None          # loaded on first use, in a thread: it takes seconds
        self.labels, self.min_conf = labels, min_conf

    async def _regions(self, frame: Frame, c: Candidate):
        """(the label's box in this frame, other labels' boxes), or (None, [])."""
        target = None
        try:
            target = project(frame, c.position_mm) if frame.camera_pose and frame.camera_pose[0] else None
        except ValueError:
            target = None
        W, H = frame.image.size
        tx, ty = target if target else (W / 2, H / 2)
        if self.labels:
            dets = [d for d in await self.labels.get_detections(_viam(frame.image)) if d.confidence >= self.min_conf]
            ship = [(d.x_min, d.y_min, d.x_max, d.y_max) for d in dets if d.class_name == "shipping_label"]
            other = [(d.x_min, d.y_min, d.x_max, d.y_max) for d in dets if d.class_name == "other_label"]
            ship = [b for b in ship if math.hypot((b[0] + b[2]) / 2 - tx, (b[1] + b[3]) / 2 - ty) < 0.35 * W]
            if ship:
                return min(ship, key=lambda b: math.hypot((b[0] + b[2]) / 2 - tx, (b[1] + b[3]) / 2 - ty)), other
            return None, other
        if target is None or not any(c.size_mm):
            return None, []
        try:                         # no labels service: the candidate's label, projected, padded
            a, b = geo.in_plane_axes(c.label_normal, frame.camera_pose[0][1])
        except ValueError:
            return None, []
        half = 0.7 * max(c.size_mm)
        corners = [[c.position_mm[i] + sa * half * a[i] + sb * half * b[i] for i in range(3)]
                   for sa in (-1, 1) for sb in (-1, 1)]
        return project_box(frame, corners), []

    def _read_region(self, frame: Frame, box, others) -> Reading:
        import numpy as np
        self._load()
        if box is None:
            return self._read(frame.image)
        img = frame.image
        if others:                   # blank stickers, except where they overlap the label
            img = img.copy()
            from PIL import ImageDraw
            dr = ImageDraw.Draw(img)
            keep = img.crop(tuple(int(v) for v in box))
            for o in others:
                dr.rectangle([int(v) for v in o], fill=(128, 128, 128))
            img.paste(keep, (int(box[0]), int(box[1])))
        f = Frame(image=img, viewpoint=frame.viewpoint, camera_pose=frame.camera_pose, depth=frame.depth)
        tries = []
        straight = None
        try:
            straight = geo.rectify(f, box) if frame.depth is not None else None
        except ValueError:
            straight = None
        if straight is not None:
            tries.append(straight)
        x0, y0, x1, y1 = box
        mx, my = 0.12 * (x1 - x0), 0.12 * (y1 - y0)
        x0, y0 = max(0, int(x0 - mx)), max(0, int(y0 - my))
        x1, y1 = min(img.width, int(x1 + mx)), min(img.height, int(y1 + my))
        crop = img.crop((x0, y0, x1, y1))
        s = max(1.0, min(3.0, 900 / max(crop.size)))
        crop = crop.resize((int(crop.width * s), int(crop.height * s)), Image.Resampling.BICUBIC)
        tries.append((crop, np.array([[1 / s, 0, x0], [0, 1 / s, y0], [0, 0, 1.0]]), {"crop": True}))
        out = None
        for im, Hm, info in tries:
            im, Rm = _level_text(im, self.ocr)
            r = self._read(im)
            Hf = Hm @ Rm
            for m in r.marks:
                pts = [geo.apply_h(Hf, x, y) for x, y in ((m["box"][0], m["box"][1]), (m["box"][2], m["box"][1]),
                                                          (m["box"][2], m["box"][3]), (m["box"][0], m["box"][3]))]
                m["box"] = [min(p[0] for p in pts), min(p[1] for p in pts), max(p[0] for p in pts), max(p[1] for p in pts)]
            if out is None:          # the straightened view leads; the crop fills its gaps
                what = (f"label, straightened from {info['tilt_deg']:.0f} deg" if "tilt_deg" in info else "label (crop)")
                out = r
                out.marks.insert(0, {"box": list(box), "text": what, "kind": "label"})
            else:
                if not out.tracking and r.tracking:
                    out.tracking = r.tracking
                    out.marks += [m for m in r.marks if m["kind"] == "barcode"]
                for k, v in r.symbols.items():
                    out.symbols.setdefault(k, v)
                if not out.ship_to and r.ship_to:
                    out.ship_to = r.ship_to
                    out.marks += [m for m in r.marks if m["kind"] == "ocr"]
            if out.tracking and out.ship_to:
                break
        return out

    def _load(self):
        if self.ocr is None:
            from rapidocr_onnxruntime import RapidOCR
            self.ocr = RapidOCR()
        return self.ocr

    def _read(self, img) -> Reading:
        self._load()
        r = Reading()
        for scale, im in ((1, img), (2, img.resize((img.width * 2, img.height * 2)))):
            for s in zxingcpp.read_barcodes(im):
                if s.format.name in SYMBOLS:
                    r.symbols.setdefault(s.format.name, [])
                    if s.text not in r.symbols[s.format.name]:
                        r.symbols[s.format.name].append(s.text)
                        p = s.position
                        xs = [p.top_left.x, p.top_right.x, p.bottom_left.x, p.bottom_right.x]
                        ys = [p.top_left.y, p.top_right.y, p.bottom_left.y, p.bottom_right.y]
                        r.marks.append({"box": [min(xs) / scale, min(ys) / scale, max(xs) / scale, max(ys) / scale],
                                        "text": f"{s.format.name}: {s.text}", "kind": "barcode"})
        r.tracking = next((t for ts in r.symbols.values() for t in ts if TRACKING_RE.match(t)), "")
        lines, marks = self._lines(img)
        r.marks.extend(marks)
        up = [l.upper() for l in lines]
        i = next((k for k, l in enumerate(up) if "SHIP TO" in l), None)
        if i is not None:
            r.ship_to = [l for l in lines[i + 1:i + 4]]
        else:
            r.ship_to = [l for l, u in zip(lines, up) if not u.startswith(("FROM", "TRK", "PKG"))]
        if not r.tracking:
            trk = next((u for u in up if u.startswith("TRK")), "")
            cand = re.sub(r"[^A-Z0-9]", "", trk[3:])
            r.tracking = cand if TRACKING_RE.match(cand) else ""
        return r

    def _lines(self, img) -> List[str]:
        """OCR lines in reading order. Labels on top of flat mail lie at any angle and the
        OCR only corrects 180 deg (and then returns the lines bottom-up), so try the four
        quarter turns and keep the one whose layout reads right: SHIP TO found, FROM (if read)
        before it, and a mailstop or a state + ZIP line after it (else the most confident text)."""
        best, best_score, best_marks = [], -1.0, []
        W, H = img.size
        for k in range(4):
            im = img.rotate(90 * k, expand=True) if k else img
            res, _ = self.ocr(_np(im))
            rows = sorted(res or [], key=lambda x: (x[0][0][1], x[0][0][0]))
            lines = [t for _, t, _ in rows]

            def back(x, y, k=k):        # a point in the turned image -> the original frame
                return ((x, y), (W - 1 - y, x), (W - 1 - x, H - 1 - y), (y, H - 1 - x))[k]
            marks = []
            for quad, t, _ in rows:
                pts = [back(x, y) for x, y in quad]
                marks.append({"box": [min(p[0] for p in pts), min(p[1] for p in pts),
                                      max(p[0] for p in pts), max(p[1] for p in pts)],
                              "text": t[:28], "kind": "ocr"})
            up = [l.upper() for l in lines]
            score = sum(float(c) * len(t) for _, t, c in rows)
            ship = next((i for i, l in enumerate(up) if "SHIP" in l and "TO" in l), None)
            if ship is not None:
                score += 1e6
                frm = next((i for i, l in enumerate(up) if l.startswith("FROM")), None)
                if (frm is None or frm < ship) and any("MAILSTOP" in l or MAILSTOP_HINT.search(l)
                                                       for l in up[ship + 1:]):
                    score += 1e6
            if score > best_score:
                best, best_score, best_marks = lines, score, marks
            if score >= 2e6:
                break
        return best, best_marks

    async def read(self, frame: Frame, c: Candidate) -> Reading:
        box, others = await self._regions(frame, c)
        return await asyncio.to_thread(self._read_region, frame, box, others)


def _level_text(im, ocr):
    """`im` turned so its text runs level (to the nearest quarter turn, which _lines tries),
    and the 3x3 map from the turned image's pixels back to `im`'s. A label lying on flat
    mail sits at any angle; the OCR reads skewed lines poorly and orders them wrongly."""
    import numpy as np
    res, _ = ocr(_np(im))
    angs = []
    for quad, t, _ in res or []:
        if len(t) >= 4:
            (ax, ay), (bx, by) = quad[0], quad[1]
            a = math.degrees(math.atan2(by - ay, bx - ax))
            angs.append(((a + 45) % 90) - 45)
    if not angs:
        return im, np.eye(3)
    a = float(np.median(angs))
    if abs(a) < 6:
        return im, np.eye(3)
    t = math.radians(a)
    W, H = im.size
    W2, H2 = int(abs(W * math.cos(t)) + abs(H * math.sin(t))), int(abs(W * math.sin(t)) + abs(H * math.cos(t)))
    ca, sa = math.cos(t), math.sin(t)
    M = np.array([[ca, -sa, W / 2 - ca * W2 / 2 + sa * H2 / 2],
                  [sa, ca, H / 2 - sa * W2 / 2 - ca * H2 / 2], [0, 0, 1.0]])
    out = im.transform((W2, H2), Image.Transform.AFFINE, tuple(M[:2].ravel()),
                       resample=Image.Resampling.BICUBIC, fillcolor=(128, 128, 128))
    return out, M


def _np(img):
    import numpy as np
    return np.asarray(img)


class Gripper:
    def __init__(self, gripper):
        self.g = gripper

    async def is_holding(self) -> bool:
        try:
            return bool((await self.g.is_holding_something()).is_holding_something)
        except Exception:  # noqa: BLE001 - a gripper that can't say is treated as empty
            return False


class SlackNotifier:
    """Posts through scripts/slack_notify.py (token and channel in secrets/slack.env)."""

    def __init__(self):
        import importlib.util
        path = Path(__file__).resolve().parent.parent / "scripts" / "slack_notify.py"
        spec_ = importlib.util.spec_from_file_location("slack_notify", path)
        self.mod = importlib.util.module_from_spec(spec_)
        spec_.loader.exec_module(self.mod)

    async def post(self, text: str) -> None:
        await asyncio.to_thread(self.mod.post, text)


class PrintNotifier:
    async def post(self, text: str) -> None:
        print("[slack]", text)


class DryRunNotifier:
    """Slack dry-run: keeps the posts (the service shows them; nothing leaves the machine)."""

    def __init__(self, keep: int = 500):
        self.posts: List[str] = []
        self.keep = keep

    async def post(self, text: str) -> None:
        self.posts = (self.posts + [text])[-self.keep:]


def ports_from_robot(robot: RobotClient, dks: List[Deck], labels: str = "", packages: str = "",
                     arm: str = "arm", gripper: str = "gripper", camera: str = CAM,
                     motion: str = "motion") -> Dict[str, object]:
    """The ports from a client connection (mailroom/run.py). The service builds the same
    ports from its dependency clients instead."""
    mover = Mover(MotionClient.from_robot(robot, motion), Arm.from_robot(robot, arm), dks)
    return dict(mover=mover, camera=Camera(ViamCamera.from_robot(robot, camera), mover),
                perception=Perception(dks, VisionClient.from_robot(robot, labels) if labels else None,
                                      VisionClient.from_robot(robot, packages) if packages else None),
                reader=Reader(VisionClient.from_robot(robot, labels) if labels else None), gripper=Gripper(ViamGripper.from_robot(robot, gripper)))
