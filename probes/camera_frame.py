"""Measure where the wrist camera's lens really is, as a Viam frame on the arm.

Reads the lens prim's world pose from Isaac, turns its USD camera axes (x right, y up,
looking down -z) into Viam's camera axes (x right, y down, looking down +z), converts to an
orientation vector with the engine's quat_to_ov (the conversion GetEndPosition uses, which
frames_check.py showed agrees with RDK), and expresses it in the arm's end-effector frame
with RDK's own transform_pose. Prints the `viam_frame` block for configs/cell.json
(extras.wrist_cam.viam_frame) and, with --write, writes it there.

    .venv/bin/python probes/camera_frame.py [--write]
"""

import argparse
import asyncio
import json
import math
import sys
from pathlib import Path

import numpy as np
from viam.components.generic import Generic
from viam.proto.common import Pose, PoseInFrame

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
sys.path.insert(0, str(Path.home() / "viam" / "wt-isaac-sim-xarm6" / "src" / "isaac_module"))
from spatial import quat_to_ov  # noqa: E402  (engine's pure-python conversion)
from viam_client import connect  # noqa: E402

LENS = "/World/arm/link6/wrist_cam_body/asset/wrist_cam_lens"
CELL = HERE.parent / "configs" / "cell.json"


def matrix_to_quat(m):
    """Rotation matrix (columns = axes) -> (w, x, y, z)."""
    t = np.trace(m)
    if t > 0:
        s = math.sqrt(t + 1.0) * 2
        return ((0.25 * s), (m[2, 1] - m[1, 2]) / s, (m[0, 2] - m[2, 0]) / s, (m[1, 0] - m[0, 1]) / s)
    i = int(np.argmax(np.diag(m)))
    if i == 0:
        s = math.sqrt(1.0 + m[0, 0] - m[1, 1] - m[2, 2]) * 2
        return ((m[2, 1] - m[1, 2]) / s, 0.25 * s, (m[0, 1] + m[1, 0]) / s, (m[0, 2] + m[2, 0]) / s)
    if i == 1:
        s = math.sqrt(1.0 + m[1, 1] - m[0, 0] - m[2, 2]) * 2
        return ((m[0, 2] - m[2, 0]) / s, (m[0, 1] + m[1, 0]) / s, 0.25 * s, (m[1, 2] + m[2, 1]) / s)
    s = math.sqrt(1.0 + m[2, 2] - m[0, 0] - m[1, 1]) * 2
    return ((m[1, 0] - m[0, 1]) / s, (m[0, 2] + m[2, 0]) / s, (m[1, 2] + m[2, 1]) / s, 0.25 * s)


async def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--write", action="store_true")
    ap.add_argument("--key", default=None, help="cell.json extras.wrist_cam key to write (default: "
                    "viam_frame_fork when extras.tool.kind is fork, else viam_frame)")
    a = ap.parse_args()
    robot = await connect()
    try:
        world = Generic.from_robot(robot, "sim-world")
        p = (await world.do_command({"command": "prim_poses", "paths": [LENS]}))["prims"][LENS]
        x, y, z = (np.array(p[k]) for k in ("x_axis", "y_axis", "z_axis"))
        viam_axes = np.column_stack([x, -y, -z])  # USD camera -> Viam camera convention
        ox, oy, oz, th = quat_to_ov(matrix_to_quat(viam_axes))
        world_pose = Pose(x=p["position_mm"][0], y=p["position_mm"][1], z=p["position_mm"][2],
                          o_x=ox, o_y=oy, o_z=oz, theta=math.degrees(th))
        rel = (await robot.transform_pose(PoseInFrame(reference_frame="world", pose=world_pose), "arm")).pose
        frame = {
            "translation": {"x": round(rel.x, 2), "y": round(rel.y, 2), "z": round(rel.z, 2)},
            "orientation": {"type": "ov_degrees", "value": {
                "x": round(rel.o_x, 5), "y": round(rel.o_y, 5), "z": round(rel.o_z, 5),
                "th": round(rel.theta, 3)}},
        }
        print(json.dumps(frame, indent=1))
        if a.write:
            cell = json.loads(CELL.read_text())
            key = a.key or ("viam_frame_fork" if cell.get("extras", {}).get("tool", {}).get("kind") == "fork"
                            else "viam_frame")
            cell.setdefault("extras", {}).setdefault("wrist_cam", {})[key] = frame
            cell["extras"]["wrist_cam"]["viam_frame_note"] = (
                "measured by probes/camera_frame.py from the lens prim; regenerate after "
                "changing the mount")
            CELL.write_text(json.dumps(cell, indent=2, ensure_ascii=False) + "\n")
            print("wrote", CELL)
    finally:
        await robot.close()


if __name__ == "__main__":
    asyncio.run(main())
