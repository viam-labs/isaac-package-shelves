"""P3 (docs/hallway-monitor-plan.md): the engine's camera noise, measured live. A still scene,
N frames from each hall camera: per-pixel depth spread across frames against the model
sigma_z = z^2 * subpixel / (f_depth * baseline), binned by range; and the share of pixels
with no return.

    PKGSHELF_SECRETS=secrets/cloud.json .venv/bin/python probes/noise_check.py [--frames 6]
"""
import argparse
import asyncio
import json
import struct
import sys
from pathlib import Path

import numpy as np

HERE = Path(__file__).resolve().parent
sys.path[:0] = [str(HERE), str(HERE.parent / "shelf"), str(HERE.parent / "scripts")]
from viam.components.camera import Camera  # noqa: E402
from viam_client import connect  # noqa: E402

import spec  # noqa: E402
from gen_machine_config import shelf_watch_config  # noqa: E402


def decode(b: bytes) -> np.ndarray:
    w, h = struct.unpack(">QQ", b[8:24])
    return np.frombuffer(b[24:24 + 2 * w * h], dtype=">u2").reshape(h, w).astype(float)


async def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--frames", type=int, default=6)
    a = ap.parse_args()
    cfg = shelf_watch_config(spec.load())
    sg = cfg["sigma"]
    robot = await connect()
    try:
        for c in cfg["cameras"]:
            cam = Camera.from_robot(robot, c["name"])
            stack = []
            for _ in range(a.frames):
                imgs, _ = await cam.get_images()
                stack.append(decode(next(i for i in imgs if i.name == "depth").data))
                await asyncio.sleep(0.3)
            D = np.stack(stack)
            hole = float(np.mean(D == 0))
            ok = np.all(D > 0, axis=0)
            mean, sd = D.mean(axis=0), D.std(axis=0, ddof=1)
            rows = []
            for lo in (1500, 2000, 2500, 3000):
                m = ok & (mean >= lo) & (mean < lo + 500)
                if m.sum() < 500:
                    continue
                z = float(np.median(mean[m]))
                model = z * z * sg["subpixel"] / (sg["f_px"] * sg["baseline_mm"])
                rows.append(f"{lo}-{lo + 500} mm: {float(np.median(sd[m])):.1f} vs model {model:.1f}")
            pose = await cam.do_command({"command": "pose"})
            print(f"{c['name']}: no return {hole:.1%}; spread " + "; ".join(rows)
                  + f"; pose error {json.dumps(pose.get('pose_error'), default=float)[:160]}")
    finally:
        await robot.close()

asyncio.run(main())
