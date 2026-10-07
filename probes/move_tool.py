"""Move the gripper (tool frame) to a world pose with the motion service, then snap.

    .venv/bin/python probes/move_tool.py --xyz 200,0,1100 --ov 1,0,0,0 [--frame gripper] [--snap tag]

Obstacles are whatever the frame system holds (shelves, table, floor as fake components).
"""

import argparse
import asyncio
import sys
import time
from pathlib import Path

from viam.components.arm import Arm
from viam.proto.common import Pose, PoseInFrame
from viam.services.motion import MotionClient

sys.path.insert(0, str(Path(__file__).resolve().parent))
from viam_client import connect, package_world_state  # noqa: E402


async def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--xyz", required=True)
    ap.add_argument("--ov", default="1,0,0,0")
    ap.add_argument("--frame", default="gripper")
    ap.add_argument("--snap", default="")
    a = ap.parse_args()
    x, y, z = (float(v) for v in a.xyz.split(","))
    ox, oy, oz, th = (float(v) for v in a.ov.split(","))
    robot = await connect()
    try:
        motion = MotionClient.from_robot(robot, "motion")
        ws = await package_world_state(robot)
        t = time.time()
        try:
            ok = await motion.move(world_state=ws, component_name=a.frame, destination=PoseInFrame(
                reference_frame="world", pose=Pose(x=x, y=y, z=z, o_x=ox, o_y=oy, o_z=oz, theta=th)))
            print("move ok", ok, f"{time.time() - t:.1f}s")
        except Exception as exc:  # noqa: BLE001
            print("move FAILED", f"{time.time() - t:.1f}s", str(exc)[:500])
        got = (await motion.get_pose(component_name=a.frame, destination_frame="world")).pose
        print("now", round(got.x, 1), round(got.y, 1), round(got.z, 1),
              [round(v, 3) for v in (got.o_x, got.o_y, got.o_z)], round(got.theta, 1))
        print("joints", [round(v, 1) for v in (await Arm.from_robot(robot, "arm").get_joint_positions()).values])
    finally:
        await robot.close()
    if a.snap:
        import subprocess
        subprocess.run([sys.executable, str(Path(__file__).parent / "snap.py"), "--tag", a.snap], check=False)


if __name__ == "__main__":
    asyncio.run(main())
