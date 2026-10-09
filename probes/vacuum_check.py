"""The vacuum model on the live cell: does the AS1200 seal, hold and let go the way the
statics say (probes/vacuum_statics.py)?

Each case puts one package on the table at a set mass (world set_masses), brings the cups
to a face, grabs, lifts 150 mm, holds 2 s, swings 300 mm sideways and back, and reports the
gripper's vacuum readout (cups sealed and why not, hold margin, what let go) against where
the package actually went (prop_poses; test harness only).

  top     cups down on the top face (optionally tilted, or offset toward an edge)
  side    cup axis horizontal into the face toward the arm, on the table
  shelf   the shelf pick (Gate H): the package on shelf-a's level 3 (level=4), label face
          out, cup axis +x into its front face; pull out 200 mm, then carry over the table.
          The weight is shear and its centre of mass sits half the depth out

    PKGSHELF_SECRETS=secrets/cloud.json .venv/bin/python probes/vacuum_check.py \\
        --cases top:carton_03:0.5 top:carton_03:0.5:tilt=30 side:carton_11:1.0 side:carton_11:3.0
"""

import argparse
import asyncio
import json
import math
import sys
import time
from pathlib import Path

from viam.components.generic import Generic
from viam.services.generic import Generic as Service
from viam.components.gripper import Gripper
from viam.proto.common import Pose, PoseInFrame
from viam.services.motion import MotionClient

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
sys.path.insert(0, str(HERE.parent / "packages"))
sys.path.insert(0, str(HERE.parent / "shelf"))
import spec  # noqa: E402
import stocker  # noqa: E402
from viam_client import connect, package_world_state  # noqa: E402

SPOT_MM = (230.0, 170.0)    # on the table, clear of the arm base (grip_check.py)
TABLE_TOP_MM = 750.0
SHELF_FRONT_X_MM = 450.0
DECK_TOP_MM = {3: 900.0, 4: 1310.0}


def parse(case: str) -> dict:
    parts = case.split(":")
    out = {"approach": parts[0], "prop": parts[1], "mass": float(parts[2]), "tilt": 0.0,
           "offset": 0.0, "theta": 0.0, "level": 3}
    for kv in parts[3:]:
        k, v = kv.split("=")
        out[k] = float(v)
    return out


async def run_case(robot, c: dict, pool: dict, base_xy) -> dict:
    world = Generic.from_robot(robot, "sim-world")
    motion = MotionClient.from_robot(robot, "motion")
    grip = Gripper.from_robot(robot, "gripper")
    ws = await package_world_state(robot)
    dims = pool[c["prop"]]["dims_mm"]
    # the package's -y face (its label face) toward the arm base
    dx, dy = SPOT_MM[0] - base_xy[0], SPOT_MM[1] - base_xy[1]
    toward = math.atan2(dy, dx)                         # base -> spot
    yaw = math.degrees(toward) - 90.0                   # box -y then points back at the base
    out = {**c, "yaw_deg": round(yaw, 1)}

    async def move(p, o, theta):
        await motion.move(world_state=ws, component_name="gripper", destination=PoseInFrame(
            reference_frame="world", pose=Pose(x=p[0], y=p[1], z=p[2], o_x=o[0], o_y=o[1], o_z=o[2], theta=theta)))

    async def where():
        p = (await world.do_command({"command": "prop_poses", "names": [c["prop"]]}))["props"][c["prop"]]
        return p["position_mm"]

    await grip.open()
    if c["approach"] == "shelf":
        # on shelf-a's level (default 3) at y = offset, label (-y) face toward the arm
        lv = int(c.get("level", 3))
        deck = DECK_TOP_MM[lv]
        yaw, toward = -90.0, 0.0
        out["yaw_deg"] = yaw
        spot = (SHELF_FRONT_X_MM + 30 + dims[1] / 2, c["offset"], deck + 3)
    else:
        spot = (SPOT_MM[0], SPOT_MM[1], TABLE_TOP_MM + 3)
    await world.do_command({"command": "place_props", "props": [
        {"name": c["prop"], "position_mm": list(spot), "yaw_deg": yaw, "upright": True}]})
    got = await world.do_command({"command": "set_masses", "masses": {c["prop"]: c["mass"]}})
    out["mass_set"] = got["masses"][c["prop"]].get("mass_kg")
    await asyncio.sleep(1.5)
    p0 = await where()
    if c["approach"] == "top":
        t = math.radians(c["tilt"])
        axis = (math.sin(t) * math.cos(toward), math.sin(t) * math.sin(toward), -math.cos(t))
        face = (p0[0] + c["offset"] * math.cos(toward), p0[1] + c["offset"] * math.sin(toward), TABLE_TOP_MM + dims[2])
    elif c["approach"] == "side":
        axis = (math.cos(toward), math.sin(toward), 0.0)
        half = dims[1] / 2
        face = (p0[0] - half * axis[0], p0[1] - half * axis[1], TABLE_TOP_MM + dims[2] / 2 + c["offset"])
    else:
        axis = (1.0, 0.0, 0.0)
        face = (p0[0] - dims[1] / 2, p0[1], DECK_TOP_MM[int(c.get("level", 3))] + dims[2] / 2)
    pre = tuple(face[i] - 60 * axis[i] for i in range(3))
    touch = tuple(face[i] + 2 * axis[i] for i in range(3))
    try:
        await move(pre, axis, c["theta"])
        await move(touch, axis, c["theta"])
    except Exception as e:  # noqa: BLE001
        out["error"] = f"approach: {str(e)[:160]}"
        return out
    out["grabbed"] = bool(await grip.grab())
    vac = await grip.do_command({"command": "vacuum"})
    out["sealed"] = vac.get("sealed")
    out["cups"] = [x.get("why") or "ok" for x in vac.get("cups", [])]
    phase = []
    try:
        if c["approach"] == "shelf":
            # straight out of the bay, a little up, then over the table
            await move((touch[0] - 120, touch[1], touch[2] + 15), axis, c["theta"])
            await asyncio.sleep(1.0)
            phase.append(("pull", await grip.do_command({"command": "vacuum"})))
            up = (touch[0] - 150, touch[1], touch[2] + 80)
            toward = 0.0
        else:
            up = (touch[0] - 40 * axis[0], touch[1] - 40 * axis[1], touch[2] + 150)
        await move(up, axis, c["theta"])
        await asyncio.sleep(2.0)
        phase.append(("lift", await grip.do_command({"command": "vacuum"})))
        side = (-math.sin(toward), math.cos(toward))
        swing = 200 if c["approach"] == "shelf" else 300
        await move((up[0] + swing * side[0], up[1] + swing * side[1], up[2]), axis, c["theta"])
        await move(up, axis, c["theta"])
        phase.append(("swing", await grip.do_command({"command": "vacuum"})))
    except Exception as e:  # noqa: BLE001
        out["error"] = f"carry: {str(e)[:160]}"
    p1 = await where()
    holding = (await grip.is_holding_something()).is_holding_something
    out["lift_mm"] = round(p1[2] - p0[2], 1)
    out["held_at_end"] = holding and out["lift_mm"] > (50 if c["approach"] == "shelf" else 100)
    last = phase[-1][1] if phase else vac
    out["min_margin"] = last.get("min_margin")
    out["released_by"] = last.get("released_by")
    out["phase_at_end"] = last.get("phase")
    out["load"] = last.get("load")
    await grip.open()
    await asyncio.sleep(1.0)
    return out


async def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--cases", nargs="+", required=True)
    ap.add_argument("--out", default=f".scratch/runs/vacuum_check-{time.strftime('%H%M%S')}.json")
    a = ap.parse_args()
    pool = {s["name"]: s for s in stocker.load_pool()}
    (bx, by, _), _ = spec.load().arm_base_mm()
    robot = await connect()
    rows = []
    try:
        if any(c.startswith("shelf") for c in a.cases):
            await Service.from_robot(robot, "stocker").do_command({"command": "clear"})
        for case in a.cases:
            r = await run_case(robot, parse(case), pool, (bx, by))
            rows.append(r)
            print(json.dumps({k: v for k, v in r.items() if k != "load"}), flush=True)
    finally:
        await robot.close()
    Path(a.out).write_text(json.dumps(rows, indent=1))
    print("results:", a.out)


if __name__ == "__main__":
    asyncio.run(main())
