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
GRIPPER = "gripper"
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
    thickness: float = 75.0  # the deck box's height: the next level's underside is top_z - thickness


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
        out.append(Deck(shelf, int(m.group(1)), sp.z + lp.z + box.z / 2, min(xs), min(ys), max(ys), box.z))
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
        packages = await self._package_boxes(frame.image) if frame.depth is not None else []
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
            # the package it is on, for a pick if the read fails (the "label" may be print)
            cx, cy = (x0 + x1) / 2, (y0 + y1) / 2
            around = [b for b in packages if b[0] <= cx <= b[2] and b[1] <= cy <= b[3]]
            pkg = None
            if around:
                pb = min(around, key=lambda b: (b[2] - b[0]) * (b[3] - b[1]))
                pkg = geo.package_from_depth(frame, pb, d.top_z, d.front_x)
            out.append(Candidate("", vp.shelf, level, int((mid[1] - d.y_min) // BAY_MM),
                                 [round(v, 1) for v in mid], [round(v, 1) for v in size],
                                 True, label_normal=normal, fingerprint=dhash(crop),
                                 pixel_box=[x0, y0, x1, y1],
                                 package={k: round(v, 1) for k, v in pkg.items() if v is not None} if pkg else None))
        if frame.depth is None:
            return out
        for (x0, y0, x1, y1) in packages:
            if any(x0 <= (a + c) / 2 <= x1 and y0 <= (b + e) / 2 <= y1 for a, b, c, e in labels):
                continue                     # its label is above
            p = geo.depth_at(frame, (x0, y0, x1, y1))
            if p is None:
                continue
            where = self._on_shelf(vp.shelf, p)
            if where is None:
                continue
            level, d = where
            # its front face, size and (if the top was seen) depth: what a pick plans from
            got = geo.package_from_depth(frame, (x0, y0, x1, y1), d.top_z, d.front_x)
            nrm = [-1.0, 0.0, 0.0]
            if got:
                pos = [got["front_x"], got["y"], d.top_z + got["height"] / 2]
                size, depth = [got["width"], got["height"]], got["depth"]
                nrm = [round(got["normal_x"], 4), round(got["normal_y"], 4), 0.0]
            else:
                pos, size, depth = [float(v) for v in p], [0.0, 0.0], None
            out.append(Candidate("", vp.shelf, level, int((pos[1] - d.y_min) // BAY_MM),
                                 [round(float(v), 1) for v in pos], [round(v, 1) for v in size], False,
                                 label_normal=nrm, pixel_box=[x0, y0, x1, y1],
                                 depth_mm=round(depth, 1) if depth else None))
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

    async def read_all(self, frame: Frame) -> List[Reading]:
        """The inspection camera's frame (ports.Reader.read_all): the best three label boxes
        (down to 0.2 confidence: the labels model is unsure of labels this close and square
        on), then the whole frame. The caller keeps the first that names someone."""
        boxes, others = [], []
        if self.labels:
            dets = list(await self.labels.get_detections(_viam(frame.image)))
            boxes = [(d.x_min, d.y_min, d.x_max, d.y_max) for d in
                     sorted((d for d in dets if d.class_name == "shipping_label" and d.confidence >= 0.2),
                            key=lambda d: -d.confidence)[:3]]
            others = [(d.x_min, d.y_min, d.x_max, d.y_max) for d in dets
                      if d.class_name == "other_label" and d.confidence >= 0.4]
        out = []
        for b in boxes + [None]:
            out.append(await asyncio.to_thread(self._read_region, frame, b, others if b else []))
        return out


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


# --- pick and turn ---------------------------------------------------------------------------

# How far back the cups reach with the tool horizontal, by height (world mm, this station:
# arm base 450 mm from the shelf front; measured, .scratch/eval/reach.py). The arm folds
# better higher up, so a package is drawn out rising.
REACH_X_BY_Z = [(980.0, 400.0), (1060.0, 350.0), (1140.0, 200.0), (1380.0, 150.0)]
CUPS_MM = (91.6, 122.5)        # the AS1200's cup base: across, along its long side
HEAVY_MARGIN = 2.0             # below this once the weight is on the cups, set it back down: the swing
                               # to the camera peeled cartons that lifted at 1.5 and 1.9 (live), and
                               # suction sizing guides use ~2 for a grip held sideways


def reach_x(z: float) -> float:
    if z <= REACH_X_BY_Z[0][0]:
        return REACH_X_BY_Z[0][1]
    for (z0, x0), (z1, x1) in zip(REACH_X_BY_Z, REACH_X_BY_Z[1:]):
        if z <= z1:
            return x0 + (x1 - x0) * (z - z0) / (z1 - z0)
    return REACH_X_BY_Z[-1][1]


@dataclass
class Station:
    """The inspection station (configs/cell.json extras.inspect): where the held package is
    shown, and the fixed camera's pose."""
    spot_mm: Tuple[float, float, float]
    camera_eye_mm: Tuple[float, float, float]
    camera_target_mm: Tuple[float, float, float]
    offset_mm: float = 125.0        # cups this far before the spot, so the package is centred on it


class Handler:
    """Pick-and-turn on the real cell (ports.Handler): the front face, the cups' long side
    vertical when the face is tall enough; lifted and drawn out rising to the reach limit;
    shown to the inspection camera at four rolls and back on; returned the way it came.
    In the bay every move is straight (segmented, then orientation-held); out of it the
    planner knows the held package. probes/pick_turn.py is the same sequence, measured."""

    def __init__(self, motion, gripper, camera, mover: "Mover", dks: List["Deck"], station: Station):
        self.motion, self.gripper, self.cam, self.mover = motion, gripper, camera, mover
        self.dks = {(d.shelf, d.level): d for d in dks}
        self.station = station
        self.here: Optional[Tuple[float, float, float]] = None
        self.plan: Dict[str, object] = {}
        self.fx: Optional[float] = None

    # -- moves --------------------------------------------------------------------------
    def _ws(self, exclude: str = "", held: bool = False):
        face = self.plan.get("face")

        def mine(b):        # the package being picked, perceived twice (a label and a body)
            if face is None:
                return False
            return all(abs(face[i] - b["center"][i]) <= b["dims"][i] / 2 + 30 for i in range(3))
        boxes = [b for b in self.mover.obstacles if b["label"] != exclude and not mine(b)]
        ws = world_state(boxes)
        if not held:
            return ws
        from viam.proto.common import Transform
        side, depth = self.plan["side"], self.plan["depth"]
        t = Transform(reference_frame="held-package", pose_in_observer_frame=PoseInFrame(
            reference_frame=GRIPPER, pose=Pose(x=0, y=0, z=depth / 2 + 3, o_x=0, o_y=0, o_z=1, theta=0)),
            physical_object=Geometry(center=Pose(o_z=1), box=RectangularPrism(dims_mm=Vector3(
                x=side + 20, y=side + 20, z=depth + 6)), label="held-package"))
        return WorldState(obstacles=list(ws.obstacles) if ws else [], transforms=[t])

    async def _move(self, p, o, theta, ws, constraints=None) -> bool:
        try:
            await self.motion.move(component_name=GRIPPER, world_state=ws, constraints=constraints,
                                   destination=PoseInFrame(reference_frame="world", pose=Pose(
                                       x=p[0], y=p[1], z=p[2], o_x=o[0], o_y=o[1], o_z=o[2], theta=theta)))
            self.here = tuple(p)
            return True
        except Exception as e:  # noqa: BLE001
            self.plan["last_error"] = str(e)[:200]
            return False

    async def _line(self, p, o, theta, ws, seg_mm: float = 50.0) -> bool:
        """Straight, in segments (linear moves have no cbirrt fallback, so a long line needs
        a direct IK path the whole way); a failed segment is halved, then held only in
        orientation."""
        from viam.proto.service.motion import Constraints, LinearConstraint, OrientationConstraint
        lin = Constraints(linear_constraint=[LinearConstraint(line_tolerance_mm=8, orientation_tolerance_degs=4)])
        keep = Constraints(orientation_constraint=[OrientationConstraint(orientation_tolerance_degs=5)])
        start = self.here
        pts = [tuple(p)]
        if start is not None:
            n = max(1, int(math.dist(start, p) // seg_mm))
            pts = [tuple(start[i] + (p[i] - start[i]) * k / n for i in range(3)) for k in range(1, n + 1)]
        for q in pts:
            a = self.here
            if await self._move(q, o, theta, ws, lin):
                continue
            if a is not None and math.dist(a, q) > 25:
                mid = tuple((a[i] + q[i]) / 2 for i in range(3))
                if await self._move(mid, o, theta, ws, lin) and await self._move(q, o, theta, ws, lin):
                    continue
            if not await self._move(q, o, theta, ws, keep):
                return False
        return True

    async def _vacuum(self) -> dict:
        try:
            return dict(await self.gripper.do_command({"command": "vacuum"}))
        except Exception:  # noqa: BLE001
            return {}

    # -- the port -------------------------------------------------------------------------
    async def pick(self, c: Candidate) -> Outcome:
        d = self.dks.get((c.shelf, c.level))
        nxt = self.dks.get((c.shelf, c.level + 1))
        pk = c.package or {}
        if pk:      # a label was seen on it (but not read): plan from the package around it
            w, h = pk.get("width", 0.0), pk.get("height", 0.0)
            front = (pk["front_x"], pk["y"])
            depth = pk.get("depth")
            nrm = (pk.get("normal_x", -1.0), pk.get("normal_y", 0.0))
        else:
            w, h = (list(c.size_mm) + [0.0, 0.0])[:2]
            front = (c.position_mm[0], c.position_mm[1])
            depth = c.depth_mm
            nrm = tuple(c.label_normal[:2]) if not c.label_visible and c.label_normal else (-1.0, 0.0)
        # the cups go in square to the face: a face turned 20 deg off the shelf front breaks
        # the seal of a cup pushed straight in (lip hits 10 mm apart)
        k = math.hypot(*nrm) or 1.0
        ax = (-nrm[0] / k, -nrm[1] / k, 0.0)
        if ax[0] < 0.7:             # more than ~45 deg off: not approachable from the front
            return Outcome(False, UNREACHABLE, {"why": "face turned away from the arm", "normal": list(nrm)})
        if d is None or h <= 0:
            return Outcome(False, UNREACHABLE, {"why": "no deck or no measured face"})
        roll = 90 if h >= CUPS_MM[1] + 10 else 0
        half = (CUPS_MM[1] if roll == 90 else CUPS_MM[0]) / 2
        if h < CUPS_MM[0] * 0.6 or w < CUPS_MM[0] * 0.6:
            return Outcome(False, "too_small", {"face_mm": [round(w), round(h)]})
        face = (front[0], front[1], max(d.top_z + h / 2, d.top_z + half + 6))
        ceiling = (nxt.top_z - nxt.thickness) if nxt else d.top_z + 600
        z_pull = min(ceiling - h / 2 - 25, face[2] + 230)
        x_pull = reach_x(z_pull) + 15
        if depth and x_pull + depth * ax[0] > d.front_x - 5:
            return Outcome(False, "too_deep", {"depth_mm": round(depth), "clear_to_mm": round(d.front_x - x_pull)})
        self.plan = {"roll": roll, "face": face, "z_pull": z_pull, "x_pull": x_pull,
                     "side": max(w, h), "depth": depth or max(w, h), "target": f"pkg-{c.id}"}
        ws = self._ws(exclude=f"pkg-{c.id}")
        at = lambda dist, dz=0.0: (face[0] + ax[0] * dist, face[1] + ax[1] * dist, face[2] + dz)  # noqa: E731
        self.plan["ax"] = ax
        ws = self._ws(exclude=f"pkg-{c.id}")
        # either way round: the wrist camera sits on one side of the gripper, and on a low
        # face that side can be the deck's (live: "wrist-cam-body and shelf-a-level-3")
        for r in (roll, (roll + 180) % 360):
            if await self._move(at(-60), ax, r, ws) and await self._line(at(2), ax, r, ws):
                roll = self.plan["roll"] = r
                break
        else:
            return Outcome(False, UNREACHABLE, {"step": "touch", "error": self.plan.get("last_error")})
        await self.gripper.grab()
        vac = await self._vacuum()
        if not vac.get("sealed") or vac.get("phase") not in ("holding", "sealing"):
            await self.gripper.open()
            await self._line(at(-60), ax, roll, ws)
            return Outcome(False, "no_grip", {"cups": [x.get("why") or "ok" for x in vac.get("cups", [])]})
        # the weight onto the cups, then judge it before going on
        await self._line(at(-5, 10), ax, roll, ws)
        await asyncio.sleep(0.4)
        vac = await self._vacuum()
        margin = vac.get("margin")
        if vac.get("phase") != "holding" or (margin is not None and margin < HEAVY_MARGIN):
            await self._line(at(2, 2), ax, roll, ws)
            await self.gripper.open()
            await self._line(at(-60), ax, roll, ws)
            return Outcome(False, "too_heavy", {"margin": margin, "phase": vac.get("phase")})
        out_y = face[1] + ax[1] * (x_pull - face[0]) / ax[0]          # drawn out along the cup axis
        self.plan["out"] = (x_pull, out_y, z_pull)
        ok = (await self._line((at(-40)[0], at(-40)[1], z_pull), ax, roll, ws)
              and await self._line((x_pull, out_y, z_pull), ax, roll, ws))
        vac = await self._vacuum()
        if vac.get("phase") != "holding":
            return Outcome(False, "dropped", {"step": "pull_out", "released_by": vac.get("released_by")})
        if not ok:
            return Outcome(False, UNREACHABLE, {"step": "pull_out", "error": self.plan.get("last_error"),
                                                "holding": True})
        return Outcome(True, evidence={"roll": roll, "sealed": vac.get("sealed"), "margin": vac.get("margin"),
                                       "cup_x": round(x_pull), "z": round(z_pull)})

    def views(self) -> List[str]:
        return ["side_90", "side_0", "side_270", "side_180", "back"]

    async def show(self, view: str) -> Outcome:
        sx, sy, sz = self.station.spot_mm
        off = self.station.offset_mm
        if view == "back":
            # held toward the camera; the package can meet the arm's own forearm here, so a
            # few nearby poses (the camera frames +-80 mm)
            poses = [((sx + dx, sy + off, sz + dz), (0.0, -1.0, 0.0), th)
                     for dx, dz, th in ((0, 0, 90), (60, 60, 90), (0, 0, 270), (-60, 60, 90), (60, -40, 270))]
        else:
            poses = [((sx - off, sy, sz), (1.0, 0.0, 0.0), int(view.split("_")[1]))]
        ws = self._ws(exclude=self.plan.get("target", ""), held=True)
        ok = False
        for p, o, th in poses:
            if await self._move(p, o, th, ws):
                ok = True
                break
        await asyncio.sleep(0.5)
        vac = await self._vacuum()
        if vac.get("phase") != "holding":
            return Outcome(False, "dropped", {"view": view, "released_by": vac.get("released_by")})
        return Outcome(ok, "" if ok else UNREACHABLE, {"margin": vac.get("margin")})

    async def capture(self) -> Frame:
        imgs, _ = await self.cam.get_images()
        colour = next((i for i in imgs if i.mime_type != CameraMimeType.VIAM_RAW_DEPTH), imgs[0])
        dep = next((i for i in imgs if i.mime_type == CameraMimeType.VIAM_RAW_DEPTH), None)
        img = viam_to_pil_image(colour).convert("RGB")
        if self.fx is None:
            try:
                self.fx = (await self.cam.get_properties()).intrinsic_parameters.focal_x_px or None
            except Exception:  # noqa: BLE001
                self.fx = None
            self.fx = self.fx or (img.width / 2) / math.tan(math.radians(25.0))
        st = self.station
        look = tuple(st.camera_target_mm[i] - st.camera_eye_mm[i] for i in range(3))
        return Frame(image=img, viewpoint=None, camera_pose=((st.camera_eye_mm, look), self.fx),
                     depth=_depth(dep.data) if dep is not None else None)

    async def put_back(self, c: Candidate) -> Outcome:
        pl = self.plan
        if not pl:
            return Outcome(False, "put_back_failed", {"why": "nothing picked"})
        face, roll, ax = pl["face"], pl["roll"], pl["ax"]
        at = lambda dist, dz=0.0: (face[0] + ax[0] * dist, face[1] + ax[1] * dist, face[2] + dz)  # noqa: E731
        if not await self._move(pl["out"], ax, roll, self._ws(exclude=pl["target"], held=True)):
            return Outcome(False, "put_back_failed", {"step": "return", "error": pl.get("last_error")})
        ws = self._ws(exclude=pl["target"])
        ok = (await self._line((at(-40)[0], at(-40)[1], pl["z_pull"]), ax, roll, ws)
              and await self._line(at(2, 6), ax, roll, ws))
        vac = await self._vacuum()
        if vac.get("phase") != "holding":
            return Outcome(False, "dropped", {"step": "put_back", "released_by": vac.get("released_by")})
        if not ok:
            return Outcome(False, "put_back_failed", {"step": "push_in", "error": pl.get("last_error")})
        await self.gripper.open()
        await asyncio.sleep(0.5)
        await self._line(at(-60), ax, roll, ws)
        self.plan = {}
        return Outcome(True)
