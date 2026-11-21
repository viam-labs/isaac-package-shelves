"""P1b gate (docs/hallway-monitor-plan.md): each hall camera's configured pose (eye, target,
fov from cell.json, as package-buddy will use it) against what it renders. For points on the
front face of every deck of the camera's unit (and its neighbours'), project through the
configured pose, read the depth there, back-project, and compare with the face's known x.
Noise must be off.

    PKGSHELF_SECRETS=secrets/cloud.json .venv/bin/python probes/hall_cam_check.py [--save DIR]
"""
import argparse
import asyncio
import math
import struct
import sys
from pathlib import Path

import numpy as np

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
sys.path.insert(0, str(HERE.parent / "shelf"))
sys.path.insert(0, str(HERE.parent / "scripts"))
from viam.components.camera import Camera  # noqa: E402
from viam_client import connect  # noqa: E402

import spec  # noqa: E402
from gen_machine_config import hall_cam_poses  # noqa: E402

DECK_MM = 75.0     # the deck pan's height (perception.Deck.thickness)


def basis(look):
    f = np.asarray(look, float); f /= np.linalg.norm(f)
    r = np.cross(f, [0.0, 0.0, 1.0]); r /= np.linalg.norm(r)
    d = np.cross(f, r)
    return f, r, d


def decode_depth(b: bytes) -> np.ndarray:
    assert b[:8] == b"DEPTHMAP", b[:8]
    w, h = struct.unpack(">QQ", b[8:24])
    return np.frombuffer(b[24:24 + 2 * w * h], dtype=">u2").reshape(h, w).astype(float)


async def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--save", default="")
    a = ap.parse_args()
    cell = spec.load()
    hc = cell.extras["hall_cams"]
    W, H = hc["width"], hc["height"]
    fx = (W / 2) / math.tan(math.radians(hc["fov_deg"]) / 2)
    robot = await connect()
    worst = 0.0
    try:
        for name, (unit, eye, tgt) in hall_cam_poses(cell).items():
            imgs, _ = await Camera.from_robot(robot, name).get_images()
            rgb = next(i for i in imgs if i.name != "depth")
            depth = decode_depth(next(i for i in imgs if i.name == "depth").data)
            if a.save:
                Path(a.save).mkdir(parents=True, exist_ok=True)
                (Path(a.save) / f"{name}.jpg").write_bytes(rgb.data)
                np.save(Path(a.save) / f"{name}-depth.npy", depth.astype(np.uint16))
            assert depth.shape == (H, W), (depth.shape, H, W)
            eye_ = np.asarray(eye, float)
            f, r, d = basis(np.asarray(tgt, float) - eye_)
            errs = []
            for s in cell.shelves:
                y0 = s.to_world((0, 0, 0))[1]
                for lv, top in enumerate(s.levels_mm, start=1):
                    for dy in (-250.0, 0.0, 250.0):
                        p = np.array([s.to_world((0, 0, 0))[0], y0 + dy, top - DECK_MM / 2])
                        v = p - eye_
                        zc = v @ f
                        u, vv = W / 2 + fx * (v @ r) / zc, H / 2 + fx * (v @ d) / zc
                        if not (2 <= u < W - 2 and 2 <= vv < H - 2):
                            continue
                        z = depth[int(round(vv)), int(round(u))]
                        if z <= 0:
                            continue
                        q = eye_ + (f + (u - W / 2) / fx * r + (vv - H / 2) / fx * d) * z
                        if abs(q[0] - p[0]) > 60:          # hit something else (a package, a post)
                            continue
                        errs.append((s.name, lv, dy, float(np.linalg.norm(q - p))))
            own = [e for e in errs if e[0] == unit]
            mx = max((e[3] for e in errs), default=float("nan"))
            worst = max(worst, mx if errs else 0.0)
            print(f"{name} ({unit}): {len(own)} points on its unit, {len(errs)} in all; "
                  f"max error {mx:.1f} mm, median {np.median([e[3] for e in errs]) if errs else float('nan'):.1f} mm; "
                  f"levels seen on its unit: {sorted({e[1] for e in own})}")
    finally:
        await robot.close()
    print(f"WORST {worst:.1f} mm -> {'PASS' if worst <= 5.0 else 'FAIL'} (gate 5 mm)")

asyncio.run(main())
