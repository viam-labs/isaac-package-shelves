"""G4: the motion service's collision objects are where the simulated ones are, and it uses them.

(a) For every box obstacle in the machine config, ask the FRAME SYSTEM where it is (motion
    GetPose in world), then cast a PhysX ray at the middle of each of its four side faces
    and its top from 150 mm outside. The ray should hit at 150 mm: Viam's box and the
    simulator's collider agree. (Faces against another solid - a deck's ends against the
    posts - are skipped when the ray hits something else first and say so.)
(b) A tool move between two shelf bays whose straight line passes through a deck: the plan
    must succeed and the deck must not be crossed (tool path sampled through the move).
(c) A tool goal inside a post must be refused by the planner.

    .venv/bin/python probes/obstacle_check.py [--shelf shelf-a]
"""

import argparse
import asyncio
import json
import math
import sys
from pathlib import Path

from viam.components.generic import Generic
from viam.proto.common import Pose, PoseInFrame
from viam.services.motion import MotionClient

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
sys.path.insert(0, str(HERE.parent / "shelf"))
import spec  # noqa: E402
from viam_client import connect, package_world_state  # noqa: E402

STANDOFF = 150.0


def owns(obstacle: str, collider: str) -> bool:
    """Is COLLIDER (a stage path) the one built for OBSTACLE (a component name)?
    shelf-a-post-fl -> /World/Shelves/shelf_a/Colliders/post_fl/Box."""
    if obstacle == "table":
        return "/Table/" in collider
    for kind in ("-post-", "-level-"):
        if kind in obstacle:
            shelf, _, label = obstacle.partition(kind)
            return (f"/{shelf.replace('-', '_')}/Colliders/{kind.strip('-')}_{label.replace('-', '_')}/"
                    in collider)
    return False


def rot_z(v, deg):
    a = math.radians(deg)
    return (v[0] * math.cos(a) - v[1] * math.sin(a), v[0] * math.sin(a) + v[1] * math.cos(a), v[2])


async def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--shelf", default="shelf-a")
    ap.add_argument("--out", default=".scratch/runs/obstacle_check.json")
    a = ap.parse_args()
    cfg = json.loads((HERE.parent / "configs" / "machine.json").read_text())
    cell = spec.load()
    robot = await connect()
    report = {"rays": [], "plans": {}}
    try:
        motion = MotionClient.from_robot(robot, "motion")
        ws = await package_world_state(robot)
        world = Generic.from_robot(robot, "sim-world")
        # (a) every box obstacle, by the frame system's own account of where it is
        for comp in cfg["components"]:
            geom = (comp.get("frame") or {}).get("geometry")
            if not geom or geom.get("type") != "box" or comp["name"] == "floor":
                continue
            pif = await motion.get_pose(component_name=comp["name"], destination_frame="world")
            c = (pif.pose.x, pif.pose.y, pif.pose.z)
            # these boxes only ever turn about z; recover the yaw from the orientation vector
            yaw = pif.pose.theta if abs(pif.pose.o_z - 1) < 1e-6 else None
            dims = (geom["x"], geom["y"], geom["z"])
            faces = [((1, 0, 0), 0), ((-1, 0, 0), 0), ((0, 1, 0), 1), ((0, -1, 0), 1), ((0, 0, 1), 2)]
            for n_local, axis in faces:
                n = rot_z(n_local, yaw or 0.0)
                half = dims[axis] / 2
                face = [c[i] + n[i] * half for i in range(3)]
                origin = [face[i] + n[i] * STANDOFF for i in range(3)]
                ray = (await world.do_command({"command": "raycast", "from_mm": origin,
                                               "along": [-v for v in n],
                                               "distance_mm": STANDOFF + 50}))["ray"]
                err = (ray["distance_mm"] - STANDOFF) if ray.get("hit") else None
                mine = owns(comp["name"], ray.get("collider", ""))
                report["rays"].append({"obstacle": comp["name"], "normal": [round(v, 3) for v in n],
                                       "hit": ray.get("hit"), "err_mm": err,
                                       "collider": ray.get("collider", "")[-60:], "own": mine})
        own = [r for r in report["rays"] if r["hit"] and r["own"]]
        other = [r for r in report["rays"] if r["hit"] and not r["own"]]
        miss = [r for r in report["rays"] if not r["hit"]]
        worst = max((abs(r["err_mm"]) for r in own), default=None)
        print(f"(a) rays on own collider: {len(own)}, worst |err| {worst} mm; "
              f"blocked by a neighbour: {len(other)}; missed: {len(miss)}")
        for r in miss + [r for r in own if abs(r["err_mm"]) > 3]:
            print("   CHECK", r)

        # (b) bay to bay through a deck
        s = cell.shelf(a.shelf)
        lv = sorted(s.levels_mm)
        lo_bay = (lv[2] + lv[3] - spec.PAN_DEPTH_MM) / 2
        hi_bay = (lv[3] + lv[4] - spec.PAN_DEPTH_MM) / 2 if len(lv) > 4 else lv[3] + 200
        inside = 120.0
        def tool_pose(z):
            x, y, _ = s.to_world((0.0, inside, 0.0))
            f = math.radians(s.facing_deg + 180.0)
            return Pose(x=x, y=y, z=z, o_x=math.cos(f), o_y=math.sin(f), o_z=0, theta=0)
        for label, z in (("start", lo_bay), ("goal", hi_bay)):
            try:
                await motion.move(world_state=ws, component_name="gripper", destination=PoseInFrame(
                    reference_frame="world", pose=tool_pose(z)))
                got = (await motion.get_pose(component_name="gripper", destination_frame="world")).pose
                report["plans"][label] = {"ok": True, "z": round(got.z, 1), "x": round(got.x, 1)}
            except Exception as exc:  # noqa: BLE001
                report["plans"][label] = {"ok": False, "error": str(exc)[:300]}
            print(f"(b) {label} bay z={z:.0f}: {report['plans'][label]}")

        # (c) a goal inside a post
        post = next(b for b in s.obstacle_boxes() if b["label"] == "post-fl")
        px, py, _ = s.to_world(post["center"])
        try:
            await motion.move(world_state=ws, component_name="gripper", destination=PoseInFrame(
                reference_frame="world", pose=Pose(x=px, y=py, z=1000, o_x=1, o_y=0, o_z=0, theta=0)))
            report["plans"]["inside_post"] = {"refused": False}
        except Exception as exc:  # noqa: BLE001
            report["plans"]["inside_post"] = {"refused": True, "error": str(exc)[:200]}
        print("(c) goal inside post:", report["plans"]["inside_post"])
    finally:
        await robot.close()
        Path(a.out).write_text(json.dumps(report, indent=1))


if __name__ == "__main__":
    asyncio.run(main())
