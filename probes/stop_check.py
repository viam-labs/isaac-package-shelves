"""Does arm.stop() halt an in-flight motion.move on the Isaac arm? (fable-bt1 §12,
fable-webapp1 §4: the mailroom's Stop relies on it.)

Starts a long wrist-cam move, calls arm.stop() mid-move, then samples the joints: they
should stop changing within ~0.5 s. Also reports what the cancelled motion.move call did.

    PKGSHELF_SECRETS=secrets/cloud.json .venv/bin/python probes/stop_check.py [--cancel]
"""

import asyncio
import sys
import time
from pathlib import Path

from viam.components.arm import Arm
from viam.proto.common import Pose, PoseInFrame
from viam.services.motion import MotionClient

sys.path.insert(0, str(Path(__file__).resolve().parent))
from viam_client import connect  # noqa: E402

A = Pose(x=150, y=-300, z=1050, o_x=1, o_y=0, o_z=0, theta=-90)
B = Pose(x=150, y=300, z=1450, o_x=1, o_y=0, o_z=0, theta=-90)


async def joints(arm):
    return [round(v, 2) for v in (await arm.get_joint_positions()).values]


async def main():
    robot = await connect()
    try:
        arm, motion = Arm.from_robot(robot, "arm"), MotionClient.from_robot(robot, "motion")
        await motion.move(component_name="wrist-cam", destination=PoseInFrame(reference_frame="world", pose=A))
        start = await joints(arm)
        move = asyncio.create_task(motion.move(component_name="wrist-cam",
                                               destination=PoseInFrame(reference_frame="world", pose=B)))
        t0 = time.monotonic()
        while await joints(arm) == start and time.monotonic() - t0 < 10:
            await asyncio.sleep(0.05)
        await asyncio.sleep(0.3)
        cancel = "--cancel" in sys.argv
        print(f"moving after {time.monotonic() - t0:.2f}s; {'cancelling motion.move, then ' if cancel else ''}calling arm.stop()")
        t_stop = time.monotonic()
        if cancel:      # what the mailroom service's stop does: cancel the call, then stop
            move.cancel()
            try:
                await move
            except BaseException:  # noqa: BLE001
                pass
        await arm.stop()
        print(f"arm.stop returned in {time.monotonic() - t_stop:.2f}s")
        samples = []
        for _ in range(8):
            samples.append(await joints(arm))
            await asyncio.sleep(0.25)
        drift = max(max(abs(a - b) for a, b in zip(samples[i], samples[i + 1])) for i in range(len(samples) - 1))
        print("joint samples after stop:", samples[0], "...", samples[-1])
        print(f"max change between samples after stop: {drift:.2f} deg ->",
              "HALTED" if drift < 0.5 else "STILL MOVING")
        try:
            r = await asyncio.wait_for(move, 20) if not move.done() else "cancelled"
            print("motion.move returned:", r)
        except Exception as e:  # noqa: BLE001
            print("motion.move ended with:", type(e).__name__, str(e)[:200])
    finally:
        await robot.close()


if __name__ == "__main__":
    asyncio.run(main())
