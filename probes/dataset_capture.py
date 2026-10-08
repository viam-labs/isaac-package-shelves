"""Capture labelled training images for the two vision models, from the running cell.

Ground truth comes from the simulator, not from a person: every restock reports where each
package settled and what is stuck on it (stocker manifest: shipping label, other labels,
their slots and visible uv region). For each image this script projects

  packages  - the package's collider box (8 corners) -> class box / envelope / mailer
  labels    - the visible part of each label decal  -> class shipping_label / other_label

through the camera (Isaac's own intrinsics, the lens's world pose), and keeps an object
only if PhysX can see it: rays from the lens to sample points on it must reach that
package first (shelf posts, other packages and the arm itself all occlude) and a label must
face the camera. Tape, grime and handwriting are not labelled; they are what makes the
labels hard.

Views: the fixed photo/overview cameras, and wrist-camera poses aimed at labels (square-on,
tilted, closer and further) planned around the shelf and the packages.

Output per image: <dir>/images/<id>.jpg, <dir>/annotations/<id>.json, and with --overlay a
copy with the boxes drawn (look at those before training on anything).

    PKGSHELF_SECRETS=secrets/cloud.json .venv/bin/python probes/dataset_capture.py \\
        --restocks 3 --seed0 500 --wrist-views 6 --out .scratch/dataset/v1 --overlay
"""

from __future__ import annotations

import argparse
from collections import Counter
import asyncio
import io
import json
import math
import random
import sys
import time
from pathlib import Path

import numpy as np
from PIL import Image, ImageDraw
from viam.components.arm import Arm
from viam.components.camera import Camera
from viam.components.generic import Generic
from viam.proto.common import Pose, PoseInFrame
from viam.proto.component.arm import JointPositions
from viam.services.generic import Generic as GenericService
from viam.services.motion import MotionClient

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
sys.path.insert(0, str(HERE.parent / "packages"))
sys.path.insert(0, str(HERE.parent / "shelf"))
import spec  # noqa: E402
import stocker  # noqa: E402
from label_read import CAM_THETA  # noqa: E402
from viam_client import connect, package_world_state  # noqa: E402

FIXED_CAMS = ["photo-hero", "photo-wide", "photo-front", "photo-side", "overview-cam",
              "data-a-low", "data-a-mid", "data-a-high", "data-b-low", "data-b-mid", "data-b-high"]
HOME = [0.0, -60.0, -60.0, 0.0, 120.0, 0.0]
PACKAGE_CLASS = {"small": "box", "medium": "box", "large": "box", "envelope": "envelope",
                 "mailer": "mailer"}
MIN_PX = 22          # smallest box side kept (the data API wants >= 0.01 of a 1920 px image)
MAX_LABEL_ANGLE = 75  # deg between label normal and the view ray


# --------------------------------------------------------------------------- geometry

def qrot(q, v):
    w, x, y, z = q
    r = np.array([[1 - 2 * (y * y + z * z), 2 * (x * y - w * z), 2 * (x * z + w * y)],
                  [2 * (x * y + w * z), 1 - 2 * (x * x + z * z), 2 * (y * z - w * x)],
                  [2 * (x * z - w * y), 2 * (y * z + w * x), 1 - 2 * (x * x + y * y)]])
    return r @ np.asarray(v, dtype=float)


class Lens:
    def __init__(self, k, pose):
        self.w, self.h = int(k["width"]), int(k["height"])
        self.fx, self.fy, self.cx, self.cy = k["fx"], k["fy"], k["ppx"], k["ppy"]
        self.t = np.array(pose["position_mm"], dtype=float)
        # USD camera: x right, y up, looking down -z
        self.R = np.column_stack([pose["x_axis"], pose["y_axis"], pose["z_axis"]])

    def project(self, pts_mm):
        """World mm points -> pixel (u, v) and depth (mm in front of the lens)."""
        c = (np.asarray(pts_mm, dtype=float) - self.t) @ self.R
        depth = -c[:, 2]
        with np.errstate(divide="ignore", invalid="ignore"):
            u = self.cx + self.fx * c[:, 0] / depth
            v = self.cy - self.fy * c[:, 1] / depth
        return np.column_stack([u, v]), depth

    def clip_box(self, pts_mm):
        """Pixel box of points clipped to the image, or None if any is behind the lens."""
        uv, depth = self.project(pts_mm)
        if np.any(depth <= 10):
            return None
        x0, y0 = uv.min(0)
        x1, y1 = uv.max(0)
        return [max(0.0, float(x0)), max(0.0, float(y0)), min(float(self.w), float(x1)), min(float(self.h), float(y1))]

    def bbox(self, pts_mm):
        """Clipped pixel box of points, or None if behind the lens / off-image / tiny."""
        uv, depth = self.project(pts_mm)
        if np.any(depth <= 10):
            return None
        x0, y0 = uv.min(0)
        x1, y1 = uv.max(0)
        full = max(1e-6, (x1 - x0) * (y1 - y0))
        cx0, cy0, cx1, cy1 = max(0, x0), max(0, y0), min(self.w, x1), min(self.h, y1)
        if cx1 - cx0 < MIN_PX or cy1 - cy0 < MIN_PX:
            return None
        if (cx1 - cx0) * (cy1 - cy0) / full < 0.35:   # mostly out of frame
            return None
        return [float(cx0), float(cy0), float(cx1), float(cy1)]


VISUAL_THICKNESS = {s["name"]: s.get("visual_thickness_mm") or 0.0 for s in stocker.load_pool()}


def package_corners(m):
    """Corners of what is drawn: flat mail collides as a 15 mm box over 3-8 mm of paper."""
    dx, dy, dz = m["dims_mm"]
    dz = VISUAL_THICKNESS.get(m["slot"]) or dz
    p = np.array(m["settled_mm"], dtype=float)
    q = m["settled_wxyz"]
    return [p + qrot(q, (sx * dx / 2, sy * dy / 2, sz * dz))
            for sx in (-1, 1) for sy in (-1, 1) for sz in (0, 1)], (p, q, (dx, dy, dz))


GRID = 6   # samples per side of each facing face


def package_samples(m, eye, n=GRID):
    """A grid of points on each face turned towards the eye, 2 mm inside the COLLIDER (so a
    ray to them stops on that face), each with the corners of its grid cell on the DRAWN box.
    Flat mail collides as a 15 mm box over 3-8 mm of drawn paper: rays need the collider,
    the image box needs what is drawn.
    Returns [(ray target, [4 drawn cell corners])]."""
    dx, dy, dz = m["dims_mm"]
    vz = VISUAL_THICKNESS.get(m["slot"]) or dz
    p = np.array(m["settled_mm"], dtype=float)
    q = m["settled_wxyz"]
    half = np.array([dx / 2, dy / 2, dz / 2])
    centre = p + qrot(q, (0, 0, dz / 2))
    edges = np.linspace(-1, 1, n + 1)
    mids = (edges[:-1] + edges[1:]) / 2

    def drawn(local):   # collider-centred local point -> world point on the drawn box
        x, y, z = local
        return p + qrot(q, (x, y, (z + dz / 2) * vz / dz))

    out = []
    for axis in range(3):
        nrm = np.zeros(3)
        nrm[axis] = 1
        sign = 1 if (eye - centre) @ qrot(q, nrm) > 0 else -1
        a1, a2 = [i for i in range(3) if i != axis]
        for i in range(n):
            for j in range(n):
                local = np.zeros(3)
                local[axis] = sign * (half[axis] - 2.0)
                local[a1], local[a2] = mids[i] * half[a1], mids[j] * half[a2]
                cell = []
                for e1, e2 in ((edges[i], edges[j]), (edges[i + 1], edges[j]),
                               (edges[i + 1], edges[j + 1]), (edges[i], edges[j + 1])):
                    c = np.zeros(3)
                    c[axis] = sign * half[axis]
                    c[a1], c[a2] = e1 * half[a1], e2 * half[a2]
                    cell.append(drawn(c))
                out.append((centre + qrot(q, local), cell))
    return out


def decal_points(m, d, uv_inset=0.15):
    """World corners of the visible part of decal d, plus sample points inside it."""
    p = np.array(m["settled_mm"], dtype=float)
    q = m["settled_wxyz"]
    c, u, v = (np.array(d[k], dtype=float) for k in ("centre_mm", "u", "v"))
    u0, v0, u1, v1 = d.get("uv_bbox") or [0, 0, 1, 1]

    def at(su, sv):  # su, sv in 0..1 across the slot
        local = c + u * d["w"] * (su - 0.5) + v * d["h"] * (sv - 0.5)
        return p + qrot(q, local)

    corners = [at(u0, v0), at(u1, v0), at(u1, v1), at(u0, v1)]
    du, dv = (u1 - u0) * uv_inset, (v1 - v0) * uv_inset
    samples = [at((u0 + u1) / 2, (v0 + v1) / 2), at(u0 + du, v0 + dv), at(u1 - du, v0 + dv),
               at(u1 - du, v1 - dv), at(u0 + du, v1 - dv)]
    normal = qrot(q, d["normal"])
    return corners, samples, normal


# --------------------------------------------------------------------------- annotate

async def annotate(world, lens, manifest, debug=None):
    """Boxes for everything visible in this camera's current view. When `debug` is a list,
    each candidate's test (incidence angle, box, every ray's hit) is appended to it."""
    eye = lens.t
    rays, owners = [], []
    cand = []
    cand_angle = {}
    cells = {}   # (candidate, ray) -> drawn grid cell, for packages
    for m in manifest["packages"]:
        if not m.get("settled_mm"):
            continue
        corners, _ = package_corners(m)
        box = lens.bbox(corners)
        if box:
            cand.append(("package", m, None, box))
            for s, cell in package_samples(m, eye):
                owners.append((len(cand) - 1, s))
                cells[(len(cand) - 1, len(owners) - 1)] = cell
        for d in m.get("decals", []):
            if d.get("class") not in ("shipping_label", "other_label"):
                continue
            corners, samples, normal = decal_points(m, d)
            view = corners[0] - eye
            ang = math.degrees(math.acos(max(-1, min(1, -(view @ normal) / np.linalg.norm(view)))))
            if ang > MAX_LABEL_ANGLE:
                if debug is not None:
                    debug.append({"kind": "label", "slot": m["slot"], "decal": d["name"],
                                  "class": d["class"], "angle": round(ang, 1), "rejected": "angle"})
                continue
            box = lens.bbox(corners)
            if box:
                cand.append(("label", m, d, box))
                cand_angle[len(cand) - 1] = round(ang, 1)
                for s in samples:
                    owners.append((len(cand) - 1, s))
    for _, s in owners:
        vec = s - eye
        dist = float(np.linalg.norm(vec))
        rays.append({"from_mm": eye.tolist(), "along": (vec / dist).tolist(), "distance_mm": dist + 40})
    hits = (await world.do_command({"command": "raycasts", "rays": rays}))["rays"] if rays else []
    seen = [0] * len(cand)
    ray_log = [[] for _ in cand]
    seen_cells = [[] for _ in cand]
    for ri, ((ci, s), hit) in enumerate(zip(owners, hits)):
        kind, m, d, _ = cand[ci]
        expect = float(np.linalg.norm(s - eye))
        ok = hit.get("hit") and f"/World/{m['slot']}/" in (hit.get("collider", "") + "/")
        if kind == "package":
            ok = ok and abs(hit["distance_mm"] - expect) < 25
        # a label that faces the camera (the angle gate) is visible when its own package is the
        # first thing the ray meets. No distance test: an envelope collides 15 mm thick over 4 mm
        # of drawn paper, so a ray stops 11 mm / cos(angle) short of the label - past 20 mm
        # beyond ~57 deg, which silently dropped labels seen at a slant
        seen[ci] += bool(ok)
        if ok and (ci, ri) in cells:
            seen_cells[ci].extend(cells[(ci, ri)])
        ray_log[ci].append({"collider": hit.get("collider", "")[-48:] if hit.get("hit") else None,
                            "dd_mm": round(hit["distance_mm"] - expect, 1) if hit.get("hit") else None,
                            "ok": bool(ok)})
    objs = []
    for ci, ((kind, m, d, box), n) in enumerate(zip(cand, seen)):
        need = 2   # grid points on a package's facing faces; of 5 on a label
        if debug is not None:
            debug.append({"kind": kind, "slot": m["slot"], "decal": d["name"] if d else None,
                          "class": d["class"] if d else None, "angle": cand_angle.get(ci),
                          "box": [round(v) for v in box], "hits": n, "kept": n >= need,
                          "rays": ray_log[ci] if kind == "label" else
                          dict(Counter((r["collider"] or "-").split("/")[-3] if r["ok"] is False else "own"
                                       for r in ray_log[ci]))})
        if n < need:
            continue
        if kind == "package":
            # the box is what can be seen: the visible grid cells, not the whole package
            vis = lens.clip_box(seen_cells[ci])
            if not vis:
                continue
            box = [max(box[0], vis[0]), max(box[1], vis[1]), min(box[2], vis[2]), min(box[3], vis[3])]
            if box[2] - box[0] < MIN_PX or box[3] - box[1] < MIN_PX:
                continue
            objs.append({"label": PACKAGE_CLASS[m["kind"]], "bbox": box, "slot": m["slot"],
                         "set": "packages"})
        else:
            rec = {"label": d["class"], "bbox": box, "slot": m["slot"], "decal": d["name"],
                   "kind": d.get("kind"), "set": "labels"}
            if d["class"] == "shipping_label":
                rec["wear"] = d.get("wear")
                rec["recipient"] = m["label"]["recipient"]
            objs.append(rec)
    return objs


# --------------------------------------------------------------------------- views

async def wrist_views(robot, manifest, rng, n):
    """Aim the wrist camera at labels on the station's shelf from varied poses."""
    motion = MotionClient.from_robot(robot, "motion")
    ws = await package_world_state(robot)
    station = spec.load().station.shelf
    targets = []
    for m in manifest["packages"]:
        if m["shelf"] != station or not m.get("settled_mm"):
            continue
        for d in m.get("decals", []):
            if d.get("class") in ("shipping_label", "other_label"):
                targets.append((m, d))
    rng.shuffle(targets)
    done = 0
    for m, d in targets:
        if done >= n:
            break
        _, samples, normal = decal_points(m, d)
        c = samples[0]
        for _ in range(4):
            standoff = rng.uniform(220, 480)
            tilt, pan = math.radians(rng.uniform(-30, 30)), math.radians(rng.uniform(-25, 25))
            # rotate the label normal by pan (about z) and tilt (up/down)
            v = np.array([normal[0] * math.cos(pan) - normal[1] * math.sin(pan),
                          normal[0] * math.sin(pan) + normal[1] * math.cos(pan), normal[2]])
            v = v * math.cos(tilt) + np.array([0, 0, 1]) * math.sin(tilt)
            v /= np.linalg.norm(v)
            eye = c + v * standoff
            roll = CAM_THETA + rng.uniform(-20, 20)
            try:
                await motion.move(component_name="wrist-cam", world_state=ws, destination=PoseInFrame(
                    reference_frame="world", pose=Pose(x=eye[0], y=eye[1], z=eye[2], o_x=-v[0],
                                                       o_y=-v[1], o_z=-v[2], theta=roll)))
                done += 1
                yield {"target": f"{m['slot']}/{d['name']}", "standoff": round(standoff)}
                break
            except Exception:  # noqa: BLE001
                continue


async def shoot(robot, world, cam_name, manifest, out, view_id, overlay, meta):
    cam = Camera.from_robot(robot, cam_name)
    await asyncio.sleep(0.5)
    k = await cam.do_command({"command": "intrinsics"})
    pose = await cam.do_command({"command": "pose"})
    images, _ = await cam.get_images()
    jpg = images[0].data
    lens = Lens(k, pose)
    debug = []
    objs = await annotate(world, lens, manifest, debug)
    (out / "images" / f"{view_id}.jpg").write_bytes(jpg)
    rec = {"id": view_id, "camera": cam_name, "width": lens.w, "height": lens.h,
           "restock": manifest["restock_id"], "objects": objs, **meta,
           "lens": {"intrinsics": k, "pose": pose}, "debug": debug}
    (out / "annotations" / f"{view_id}.json").write_text(json.dumps(rec, indent=1))
    if overlay:
        im = Image.open(io.BytesIO(jpg)).convert("RGB")
        dr = ImageDraw.Draw(im)
        colours = {"box": (40, 200, 255), "envelope": (255, 200, 40), "mailer": (255, 120, 40),
                   "shipping_label": (40, 255, 80), "other_label": (255, 60, 200)}
        for o in objs:
            dr.rectangle(o["bbox"], outline=colours[o["label"]], width=3)
            dr.text((o["bbox"][0] + 3, o["bbox"][1] + 2), o["label"], fill=colours[o["label"]])
        im.save(out / "overlays" / f"{view_id}.jpg", quality=85)
    return objs


async def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--restocks", type=int, default=2)
    ap.add_argument("--seed0", type=int, default=500)
    ap.add_argument("--count", type=int, default=12)
    ap.add_argument("--wear", type=float, default=1.0)
    ap.add_argument("--layout", default="tidy", choices=["tidy", "clutter"])
    ap.add_argument("--harsh-frac", type=float, default=0.0,
                    help="fraction of restocks worn at 1.5x instead of --wear")
    ap.add_argument("--wrist-views", type=int, default=6)
    ap.add_argument("--fixed", default=",".join(FIXED_CAMS))
    ap.add_argument("--out", default=".scratch/dataset/v1")
    ap.add_argument("--overlay", action="store_true")
    a = ap.parse_args()
    out = Path(a.out)
    for sub in ("images", "annotations", "overlays", "manifests"):
        (out / sub).mkdir(parents=True, exist_ok=True)
    robot = await connect()
    stats = {"images": 0, "objects": {}}
    try:
        world = Generic.from_robot(robot, "sim-world")
        stock = GenericService.from_robot(robot, "stocker")
        arm = Arm.from_robot(robot, "arm")
        for i in range(a.restocks):
            seed = a.seed0 + i
            rng = random.Random(seed)
            cur = list((await arm.get_joint_positions()).values)
            for step in ([cur[0]] + HOME[1:], HOME):   # tucked, out of the fixed cameras' way
                await arm.move_to_joint_positions(JointPositions(values=step))
            wear = a.wear * (1.5 if rng.random() < a.harsh_frac else 1.0)
            manifest = await stock.do_command({"command": "restock", "seed": seed, "count": a.count,
                                               "wear": wear, "layout": a.layout})
            (out / "manifests" / f"r{seed}.json").write_text(json.dumps(manifest))
            have = {n.name for n in robot.resource_names}
            for cam in [c for c in a.fixed.split(",") if c and c in have]:
                objs = await shoot(robot, world, cam, manifest, out, f"r{seed}_{cam}", a.overlay,
                                   {"view": "fixed"})
                stats["images"] += 1
                for o in objs:
                    stats["objects"][o["label"]] = stats["objects"].get(o["label"], 0) + 1
            j = 0
            async for meta in wrist_views(robot, manifest, rng, a.wrist_views):
                objs = await shoot(robot, world, "wrist-cam", manifest, out, f"r{seed}_wrist{j}",
                                   a.overlay, {"view": "wrist", **meta})
                stats["images"] += 1
                for o in objs:
                    stats["objects"][o["label"]] = stats["objects"].get(o["label"], 0) + 1
                j += 1
            print(f"restock {seed}: {stats}", flush=True)
    finally:
        await robot.close()
    (out / "stats.json").write_text(json.dumps(stats, indent=1))
    print("DONE", stats)


if __name__ == "__main__":
    asyncio.run(main())
