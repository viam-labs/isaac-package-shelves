"""P2 recording (docs/hallway-monitor-plan.md): a seeded people timeline, with RGB-D from the
four hall cameras captured every few seconds, and the ground truth. The frames are clean (the
noise is applied offline, per seed, by the monitor's replay).

    PKGSHELF_SECRETS=secrets/cloud.json .venv/bin/python probes/people_record.py --seed 1 \
        --fill 10 --actions 20 --out .scratch/hall/rec/seed-1

Writes <out>/frames/<round>-<cam>.jpg + .npz (depth uint16 mm), <out>/frames.jsonl (one line
per round: wall_ms, sim_time, files), <out>/events.json (the people log) and placed.json.
"""
import argparse
import asyncio
import io
import json
import struct
import sys
import time
from pathlib import Path

import numpy as np

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
from viam.components.camera import Camera  # noqa: E402
from viam.components.generic import Generic as GenericComponent  # noqa: E402
from viam.services.generic import Generic  # noqa: E402
from viam_client import connect  # noqa: E402

CAMS = ["hall-cam-a", "hall-cam-b", "hall-cam-c", "hall-cam-d"]


def log(*a):
    print(time.strftime("%H:%M:%S"), *a, flush=True)


def decode_depth(b: bytes) -> np.ndarray:
    w, h = struct.unpack(">QQ", b[8:24])
    return np.frombuffer(b[24:24 + 2 * w * h], dtype=">u2").reshape(h, w).astype(np.uint16)


async def capture(robot, out: Path, rnd: int, world) -> dict:
    t = {"round": rnd, "wall_ms": int(time.time() * 1000)}
    try:
        t["sim_time"] = (await world.do_command({"command": "status"})).get("sim_time")
    except Exception:  # noqa: BLE001
        t["sim_time"] = None
    files = {}
    for cam in CAMS:
        imgs, _ = await Camera.from_robot(robot, cam).get_images()
        rgb = next(i for i in imgs if i.name != "depth")
        d = decode_depth(next(i for i in imgs if i.name == "depth").data)
        stem = f"{rnd:05d}-{cam}"
        (out / "frames" / f"{stem}.jpg").write_bytes(rgb.data)
        buf = io.BytesIO()
        np.savez_compressed(buf, depth=d)
        (out / "frames" / f"{stem}.npz").write_bytes(buf.getvalue())
        files[cam] = stem
    t["files"] = files
    t["wall_end_ms"] = int(time.time() * 1000)
    return t


async def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--seed", type=int, default=1)
    ap.add_argument("--fill", type=int, default=10)
    ap.add_argument("--actions", type=int, default=20)
    ap.add_argument("--gap", type=float, nargs=2, default=[8.0, 20.0])
    ap.add_argument("--lookalike-p", type=float, default=0.15)
    ap.add_argument("--every", type=float, default=4.0, help="seconds between capture rounds")
    ap.add_argument("--out", required=True)
    ap.add_argument("--no-reset", action="store_true")
    ap.add_argument("--mix", default="", help="e.g. put=0.3,take=0.2,move=0.5")
    ap.add_argument("--same-unit-p", type=float, default=0.0)
    a = ap.parse_args()
    out = Path(a.out)
    (out / "frames").mkdir(parents=True, exist_ok=True)
    robot = await connect()
    try:
        stocker = Generic.from_robot(robot, "stocker")
        world = GenericComponent.from_robot(robot, "sim-world")
        # each hall camera's true pose (with engine noise, the drawn pose error): the
        # replay scores its calibration against it
        poses = {}
        for cam in CAMS:
            poses[cam] = await Camera.from_robot(robot, cam).do_command({"command": "pose"})
        (out / "poses.json").write_text(json.dumps(poses, indent=1, default=float))
        log("pose errors:", {c: p.get("pose_error") for c, p in poses.items()})
        if not a.no_reset:
            log("reset:", await stocker.do_command({"command": "people_reset"}))
        log("people:", await stocker.do_command({"command": "people", "seed": a.seed, "fill": a.fill,
                                                  "actions": a.actions, "gap_s": a.gap,
                                                  "lookalike_p": a.lookalike_p, "same_unit_p": a.same_unit_p,
                                                  **({"mix": {k: float(v) for k, v in (x.split("=") for x in a.mix.split(","))}}
                                                     if a.mix else {})}))
        rnd, tail, seen = 0, None, 0
        with open(out / "frames.jsonl", "a") as f:
            while True:
                t0 = time.time()
                f.write(json.dumps(await capture(robot, out, rnd, world)) + "\n")
                f.flush()
                rnd += 1
                st = await stocker.do_command({"command": "people_status"})
                evs = st.get("events", [])
                for e in evs[seen:]:
                    log(f"  {e['action']:5s} {e['slot']:10s}",
                        (e.get("from") or {}).get("shelf", ""), (e.get("from") or {}).get("level", ""), "->",
                        (e.get("to") or {}).get("shelf", ""), (e.get("to") or {}).get("level", ""))
                seen = len(evs)
                if st.get("error"):
                    log("ERROR", st["error"])
                if not st.get("running"):
                    tail = 4 if tail is None else tail - 1      # a few rounds after the last action
                    if tail <= 0:
                        break
                await asyncio.sleep(max(0.0, a.every - (time.time() - t0)))
        (out / "events.json").write_text(json.dumps(st.get("events", []), indent=1, default=float))
        (out / "placed.json").write_text(json.dumps(st.get("placed", {}), indent=1, default=float))
        log(f"done: {rnd} rounds, {len(st.get('events', []))} actions")
    finally:
        await robot.close()

asyncio.run(main())
