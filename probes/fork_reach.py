"""F2: where the fork can go, asked of the motion service on the running cell (planner,
frame system, the shelf/table obstacles and the fork's own boxes), not of a hand IK.

    PKGSHELF_SECRETS=secrets/cloud.json .venv/bin/python probes/fork_reach.py [--levels 3,4]
        [--ys -280,-140,0,140,280] [--z-above-deck 21] [--out .scratch/reach.json]

The gripper frame is the fork frame: tine top, centred across the tines, mid-tine. A fork
pose has the tines level and pointing into the shelf (+x world), tines below the flange
(gripper OV (1,0,0) theta 0, measured in probes/tool_photo.py). For each level and y it
asks for the pre-insert pose (tips 20 mm short of the shelf front) and then the inserted
pose (the fork plate 10 mm in front of the shelf front), at tine top = deck + z_above_deck.
Each move is real (the sim arm moves); the result is which ones the planner found.
"""
import argparse
import asyncio
import json
import sys
import time

sys.path.insert(0, "probes")
sys.path.insert(0, ".")
from viam.proto.common import Pose, PoseInFrame  # noqa: E402
from viam.services.motion import MotionClient  # noqa: E402
from viam_client import connect  # noqa: E402

from shelf import spec  # noqa: E402

MID_TINE = 115.0     # fork frame: mid-tine, this far past the plate face
TIP = 230.0 - MID_TINE


async def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--levels", default="3,4")
    ap.add_argument("--ys", default="-254,-152.4,-50.8,0,50.8,152.4,254")
    ap.add_argument("--z-above-deck", type=float, default=21.0)
    ap.add_argument("--shelf", default="shelf-a")
    ap.add_argument("--out", default=".scratch/reach.json")
    a = ap.parse_args()
    shelf = [s for s in spec.load().shelves if s.name == a.shelf][0]
    front_x = shelf.front_center_mm[0]
    robot = await connect()
    out = []
    try:
        motion = MotionClient.from_robot(robot, "motion")

        async def go(x, y, z):
            t0 = time.time()
            try:
                await motion.move(component_name="gripper", destination=PoseInFrame(
                    reference_frame="world", pose=Pose(x=x, y=y, z=z, o_x=1, o_y=0, o_z=0, theta=0)))
                return True, round(time.time() - t0, 1), ""
            except Exception as e:  # noqa: BLE001
                return False, round(time.time() - t0, 1), str(e)[-400:]
        for lv in [int(v) for v in a.levels.split(",")]:
            z = shelf.levels_mm[lv - 1] + a.z_above_deck
            for y in [float(v) for v in a.ys.split(",")]:
                pre = (front_x - 20.0 - TIP, y, z)
                ins = (front_x - 10.0 + MID_TINE, y, z)
                ok_pre, t_pre, e_pre = await go(*pre)
                ok_ins, t_ins, e_ins = await go(*ins) if ok_pre else (False, 0.0, "pre failed")
                row = {"level": lv, "y": y, "z": z, "pre": ok_pre, "inserted": ok_ins,
                       "t": [t_pre, t_ins], "err": e_pre or e_ins}
                out.append(row)
                print(json.dumps(row), flush=True)
    finally:
        await robot.close()
    with open(a.out, "w") as f:
        json.dump(out, f, indent=1)

asyncio.run(main())
