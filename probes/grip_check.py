"""G5a: the AS1200 picks a carton off the table, carries it, and lets it go.

Each round: place the carton upright on the table, put the cup face 40 mm above it, cast
a PhysX ray from the cup (what the gripper will see), descend to 3 mm, grab, lift 200 mm,
hold 5 s, check the carton rose with the cup, release, check it was let go. Then one
NEGATIVE round: hover 30 mm above the carton (beyond the 20 mm grip distance) and grab;
it must report nothing held - which shows the hold is the surface gripper's, not a
re-parent that would hold anything.

    .venv/bin/python probes/grip_check.py [--rounds 5] [--prop carton_03]
"""

import argparse
import asyncio
import json
import sys
from pathlib import Path

from viam.components.generic import Generic
from viam.components.gripper import Gripper
from viam.proto.common import Pose, PoseInFrame
from viam.services.motion import MotionClient

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
sys.path.insert(0, str(HERE.parent / "packages"))
import stocker  # noqa: E402
from viam_client import connect, package_world_state  # noqa: E402

SPOT_MM = (230.0, 170.0)    # on the table, clear of the arm base
TABLE_TOP_MM = 750.0


async def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--rounds", type=int, default=5)
    ap.add_argument("--prop", default="carton_03")
    ap.add_argument("--out", default=".scratch/runs/grip_check.json")
    a = ap.parse_args()
    pool = {s["name"]: s for s in stocker.load_pool()}
    height = pool[a.prop]["dims_mm"][2]
    top = TABLE_TOP_MM + height
    robot = await connect()
    rows = []
    try:
        world = Generic.from_robot(robot, "sim-world")
        motion = MotionClient.from_robot(robot, "motion")
        ws = await package_world_state(robot)
        grip = Gripper.from_robot(robot, "gripper")

        async def cup_to(z):
            await motion.move(world_state=ws, component_name="gripper", destination=PoseInFrame(
                reference_frame="world",
                pose=Pose(x=SPOT_MM[0], y=SPOT_MM[1], z=z, o_x=0, o_y=0, o_z=-1, theta=0)))

        async def prop_z():
            p = (await world.do_command({"command": "prop_poses", "names": [a.prop]}))["props"][a.prop]
            return p["position_mm"][2], p["orientation_wxyz"]

        async def place():
            await grip.open()
            await world.do_command({"command": "place_props", "props": [
                {"name": a.prop, "position_mm": [SPOT_MM[0], SPOT_MM[1], TABLE_TOP_MM + 3],
                 "yaw_deg": 0.0, "upright": True}]})
            await asyncio.sleep(1.0)

        for r in range(a.rounds + 1):
            negative = r == a.rounds
            row = {"round": r, "negative": negative}
            await cup_to(top + 120)
            await place()
            await cup_to(top + 40)
            ray = (await world.do_command({"command": "raycast", "from_mm": [SPOT_MM[0], SPOT_MM[1], top + 40],
                                           "along": [0, 0, -1], "distance_mm": 80}))["ray"]
            row["ray"] = {"hit": ray.get("hit"), "distance_mm": ray.get("distance_mm"),
                          "collider": ray.get("collider", "")[-40:]}
            await cup_to(top + (30 if negative else 3))
            z0, _ = await prop_z()
            row["grabbed"] = bool(await grip.grab())
            await cup_to(top + 200)
            await asyncio.sleep(5.0)
            z1, q1 = await prop_z()
            row["lift_mm"] = round(z1 - z0, 1)
            holding = await grip.is_holding_something()
            row["holding_after_5s"] = holding.is_holding_something
            await grip.open()
            await asyncio.sleep(1.5)
            z2, _ = await prop_z()
            row["after_release_drop_mm"] = round(z1 - z2, 1)
            if negative:
                row["pass"] = (not row["grabbed"]) and abs(row["lift_mm"]) < 5
            else:
                row["pass"] = (row["grabbed"] and row["holding_after_5s"] and 180 < row["lift_mm"] < 220
                               and row["after_release_drop_mm"] > 50)
            rows.append(row)
            print(row)
        await cup_to(top + 150)
    finally:
        await robot.close()
    summary = {"positive_pass": sum(r["pass"] for r in rows if not r["negative"]),
               "rounds": a.rounds, "negative_pass": all(r["pass"] for r in rows if r["negative"])}
    Path(a.out).write_text(json.dumps({"summary": summary, "rows": rows}, indent=1))
    print("SUMMARY", summary)


if __name__ == "__main__":
    asyncio.run(main())
