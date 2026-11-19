"""R1: the fork, the camera bracket and the D435 on the arm, photographed (docs/fork-infeed-plan.md).

    PKGSHELF_SECRETS=secrets/cloud.json .venv/bin/python probes/tool_photo.py OUTDIR

Moves the flange to a level show pose (tool along +x), tries the four rolls about the tool
axis and keeps the one that puts the tines BELOW the flange (read from the collider prims,
not assumed), then saves the tool close-ups, the hero view and the wrist camera's image.
Also checks the authored geometry against the measured numbers: tine pitch, the tine top
below the flange axis, and the camera's distance from the axis.
"""
import asyncio
import json
import sys
from pathlib import Path

import numpy as np

sys.path.insert(0, "probes")
from viam.components.arm import Arm  # noqa: E402
from viam.components.camera import Camera  # noqa: E402
from viam.components.generic import Generic  # noqa: E402
from viam.proto.common import Pose, PoseInFrame  # noqa: E402
from viam.services.motion import MotionClient  # noqa: E402
from viam_client import connect  # noqa: E402

TOOL = "/World/arm/link6/arm_tool"
PRIMS = [f"{TOOL}/collision/fork_tine_{i}" for i in range(4)] + [
    f"{TOOL}/collision/fork_plate", f"{TOOL}/collision/wrist_cam_body", "/World/arm/link6"]


async def save(robot, name, out: Path):
    imgs, _ = await Camera.from_robot(robot, name).get_images()
    img = next(i for i in imgs if "depth" not in (i.name or "")) if len(imgs) > 1 else imgs[0]
    (out / f"{name}.jpg").write_bytes(img.data)
    print("saved", out / f"{name}.jpg")


async def main():
    out = Path(sys.argv[1])
    out.mkdir(parents=True, exist_ok=True)
    robot = await connect()
    try:
        arm = Arm.from_robot(robot, "arm")
        world = Generic.from_robot(robot, "sim-world")
        motion = MotionClient.from_robot(robot, "motion")

        class _A:   # the arm moves through the motion service (the module does no IK)
            async def move_to_position(self, pose):
                await motion.move(component_name="arm",
                                  destination=PoseInFrame(reference_frame="world", pose=pose))
        arm = _A()
        best = None
        for theta in (0.0, 90.0, 180.0, -90.0):
            pose = Pose(x=120, y=-300, z=1140, o_x=0, o_y=-1, o_z=0, theta=theta)
            try:
                await arm.move_to_position(pose)
            except Exception as e:  # noqa: BLE001
                print("theta", theta, "unreachable:", str(e)[:120])
                continue
            await asyncio.sleep(1.5)
            p = (await world.do_command({"command": "prim_poses", "paths": PRIMS}))["prims"]
            flange = np.array(p["/World/arm/link6"]["position_mm"])
            tines = np.array([p[f"{TOOL}/collision/fork_tine_{i}"]["position_mm"] for i in range(4)])
            cam = np.array(p[f"{TOOL}/collision/wrist_cam_body"]["position_mm"])
            dz = tines[:, 2].mean() - flange[2]
            spread = np.ptp(tines[:, 2])
            print(f"theta {theta:6.1f}: tines {dz:+6.1f} mm below/above the flange, height spread "
                  f"{spread:.1f}, camera {cam[2] - flange[2]:+6.1f}")
            if best is None or dz < best[1]:
                best = (theta, dz, p)
        theta, dz, p = best
        await arm.move_to_position(Pose(x=120, y=-300, z=1140, o_x=0, o_y=-1, o_z=0, theta=theta))
        await asyncio.sleep(2.0)
        p = (await world.do_command({"command": "prim_poses", "paths": PRIMS}))["prims"]
        flange = np.array(p["/World/arm/link6"]["position_mm"])
        axis = np.array(p["/World/arm/link6"]["z_axis"])
        tines = np.array([p[f"{TOOL}/collision/fork_tine_{i}"]["position_mm"] for i in range(4)])
        cam = np.array(p[f"{TOOL}/collision/wrist_cam_body"]["position_mm"])
        across = sorted(np.dot(tines - flange, np.cross(axis, [0, 0, 1])))
        off_axis = lambda q: float(np.linalg.norm((q - flange) - np.dot(q - flange, axis) * axis))  # noqa: E731
        check = {"theta": theta, "tine_pitch_mm": np.round(np.diff(across), 1).tolist(),
                 "tine_centre_off_axis_mm": round(float(np.mean([off_axis(t) for t in tines[1:3]])), 1),
                 "camera_box_off_axis_mm": round(off_axis(cam), 1),
                 "tines_below_flange_mm": round(float(dz), 1)}
        print(json.dumps(check))
        (out / "geometry.json").write_text(json.dumps(check, indent=1))
        for name in ("photo-tool-side", "photo-tool-front", "photo-tool-iso", "photo-hero", "wrist-cam"):
            await save(robot, name, out)
    finally:
        await robot.close()

asyncio.run(main())
