"""Where the frame system puts the arm, tool and camera; and (on a live sim) where Isaac does.

G2: for N joint configurations, compare the arm's end pose from Viam's FK (motion
GetPose on the arm, i.e. the kinematics file the planner uses) with the arm's own
GetEndPosition (Isaac's link6 prim, converted to Viam's orientation vector). Reports the
position residual and Isaac's link6 expressed in Viam's end-effector frame (by RDK's own
transform_pose), which should be one constant transform: the one every tool and camera
mount is derived through.

    .venv/bin/python probes/frames_check.py [--configs 25] [--seed 1] [--zero-only]
"""

from __future__ import annotations

import argparse
import asyncio
import json
import math
import random
import sys
from pathlib import Path

import numpy as np
from viam.components.arm import Arm
from viam.proto.component.arm import JointPositions
from viam.proto.common import PoseInFrame
from viam.services.motion import MotionClient

sys.path.insert(0, str(Path(__file__).resolve().parent))
from viam_client import connect  # noqa: E402


HOME = [0.0, -60.0, -60.0, 0.0, 120.0, 0.0]


async def pose_in_world(motion, name):
    pif = await motion.get_pose(component_name=name, destination_frame="world")
    p = pif.pose
    return np.array([p.x, p.y, p.z]), (p.o_x, p.o_y, p.o_z, p.theta)


async def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--configs", type=int, default=25)
    ap.add_argument("--seed", type=int, default=1)
    ap.add_argument("--zero-only", action="store_true")
    ap.add_argument("--out", default=".scratch/runs/frames_check.json")
    args = ap.parse_args()

    robot = await connect()
    try:
        motion = MotionClient.from_robot(robot, "motion")
        arm = Arm.from_robot(robot, "arm")
        report = {"static": {}}
        for name in ("arm", "gripper", "wrist-cam", "shelf-a", "table"):
            try:
                pos, ov = await pose_in_world(motion, name)
                report["static"][name] = {"pos_mm": pos.round(1).tolist(), "ov": [round(v, 4) for v in ov]}
            except Exception as exc:  # noqa: BLE001
                report["static"][name] = {"error": str(exc)[:200]}
        print(json.dumps(report["static"], indent=1))

        rng = random.Random(args.seed)
        # Home, not zero: at all-zero joints the tool tip is 53 mm below the table top.
        configs = [list(HOME)]
        if not args.zero_only:
            for _ in range(args.configs):
                # Pointed away from the shelf (+x) and kept above the table, so contact
                # cannot push the arm off the pose being compared.
                waist = rng.choice((-1, 1)) * rng.uniform(70, 170)
                configs.append([waist, rng.uniform(-40, 20), rng.uniform(-120, -40),
                                rng.uniform(-150, 150), rng.uniform(-30, 90), rng.uniform(-170, 170)])
        rows = []
        for q in configs:
            # Direct joint moves are straight lines in joint space, not in space: going
            # from waist -150 to +150 extended swings the arm through the shelf in front of
            # it (it did, in the sim sandbox, and shoved two cartons 52 and 298 mm). So
            # tuck, turn the waist while tucked (tool within ~200 mm of the base), then
            # extend - on the side away from the shelf.
            cur = list((await arm.get_joint_positions()).values)
            for step in ([cur[0]] + HOME[1:], [q[0]] + HOME[1:], q):
                await arm.move_to_joint_positions(JointPositions(values=step))
            got = list((await arm.get_joint_positions()).values)
            fk_pos, fk_ov = await pose_in_world(motion, "arm")
            ee = await arm.get_end_position()
            # Isaac's link6, expressed in Viam's end-effector frame by RDK's own math (no
            # hand-rolled orientation-vector conversion): position ~0 and a constant
            # orientation if the two frames are rigidly related.
            rel = (await robot.transform_pose(PoseInFrame(reference_frame="world", pose=ee), "arm")).pose
            rows.append({"cmd": q, "got": [round(v, 2) for v in got],
                         "fk_pos": fk_pos.round(2).tolist(),
                         "isaac_pos": [round(ee.x, 2), round(ee.y, 2), round(ee.z, 2)],
                         "rel_pos_mm": [round(rel.x, 2), round(rel.y, 2), round(rel.z, 2)],
                         "rel_ov": [round(rel.o_x, 4), round(rel.o_y, 4), round(rel.o_z, 4), round(rel.theta, 2)],
                         "pos_err_mm": round(math.dist((rel.x, rel.y, rel.z), (0, 0, 0)), 2)})
            print(f"q={[round(v) for v in q]} pos_err={rows[-1]['pos_err_mm']} mm rel_ov={rows[-1]['rel_ov']}")
        ovs = np.array([r["rel_ov"] for r in rows])
        report.update({
            "rows": rows,
            "pos_err_mm": {"max": max(r["pos_err_mm"] for r in rows),
                           "median": float(np.median([r["pos_err_mm"] for r in rows]))},
            "rel_ov_mean": ovs.mean(0).round(4).tolist(),
            "rel_ov_spread": (ovs.max(0) - ovs.min(0)).round(4).tolist(),
        })
        Path(args.out).write_text(json.dumps(report, indent=1))
        print("position error", report["pos_err_mm"])
        print("Isaac link6 in Viam EE frame, orientation vector mean", report["rel_ov_mean"],
              "spread", report["rel_ov_spread"])
    finally:
        await robot.close()


if __name__ == "__main__":
    asyncio.run(main())
