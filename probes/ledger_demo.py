"""The ledger demo, driven through Viam as the app sees it: restock the shelf, sweep, take one
notified package off the shelf (the stocker's park position), sweep twice more so the ledger
records it picked up. Touches STOP when done so the page recorder stops.

    PKGSHELF_SECRETS=secrets/cloud.json .venv/bin/python probes/ledger_demo.py STOP \\
        [--seed 1] [--count 5] [--levels 3,4] [--turn] [--away-p 0.5] [--kinds carton] [--sweeps 3]

Without --turn every label faces the front and pick-and-turn is off (2026-11-18, seed 1, 5
packages); with --turn labels may face a side (turn_p) or the back (away_p) and the arm picks
those packages to read them at the inspection camera. Recorded with probes/record_page.mjs on
package-buddy's packages app.
"""
import argparse
import asyncio
import math
import sys
import time
from pathlib import Path

sys.path.insert(0, "probes")
sys.path.insert(0, ".")
from viam.components.generic import Generic as GenericComponent  # noqa: E402
from viam.components.gripper import Gripper  # noqa: E402
from viam.services.generic import Generic  # noqa: E402
from viam_client import connect  # noqa: E402

from packages import stocker as st  # noqa: E402


def _facing(v) -> str:
    if not v:
        return "?"
    x, y = v[0], v[1]
    if abs(x) >= abs(y):
        return "front" if x < 0 else "back"
    return "side"


def log(*a):
    print(time.strftime("%H:%M:%S"), *a, flush=True)


async def sweep(s, n, levels):
    r = await s.do_command({"command": "sweep_start", "levels": levels, "client_id": "demo"})
    if not r.get("ok"):
        log(f"sweep {n} refused:", r)
        return
    t0 = time.time()
    while True:
        await asyncio.sleep(3)
        p = await s.do_command({"command": "sweep_poll", "since": 10**9})
        if p["state"] in ("idle", "error"):
            log(f"sweep {n}: {time.time()-t0:.0f}s {p['state']} {p.get('result')}")
            return


async def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("stop")
    ap.add_argument("--seed", type=int, default=1)
    ap.add_argument("--count", type=int, default=5)
    ap.add_argument("--levels", default="3,4")
    ap.add_argument("--turn", action="store_true", help="labels may face away; pick-and-turn on")
    ap.add_argument("--turn-p", type=float, default=0.3, help="with --turn: chance a label faces a side")
    ap.add_argument("--away-p", type=float, default=0.3, help="with --turn: chance a label faces the back")
    ap.add_argument("--kinds", default="", help="e.g. carton")
    ap.add_argument("--sweeps", type=int, default=3, help="sweeps in all (the first, then after taking one)")
    ap.add_argument("--max-first", type=int, default=3, help="with --take turned: sweeps to wait for a turned read")
    ap.add_argument("--take", default="notified", help="which package to take off after sweep 1: notified | turned | none")
    a = ap.parse_args()
    levels = [int(x) for x in a.levels.split(",")]
    robot = await connect()
    try:
        s = Generic.from_robot(robot, "package-buddy-main")
        stocker = Generic.from_robot(robot, "stocker")
        world = GenericComponent.from_robot(robot, "sim-world")
        g = Gripper.from_robot(robot, "gripper")
        if (await g.is_holding_something()).is_holding_something:
            await g.open()
            log("gripper was holding something: opened")
        log("ledger", len((await s.do_command({"command": "ledger_packages"}))["packages"]), "packages at start")
        log("turn:", (await s.do_command({"command": "sweep_config", "turn": a.turn}))["config"]["turn"])
        await asyncio.sleep(8)
        stock = {"command": "restock", "seed": a.seed, "count": a.count, "layout": "tidy",
                 "levels": levels, "shelves": ["shelf-a"]}
        if a.kinds:
            stock["kinds"] = a.kinds.split(",")
        if a.turn:
            stock.update(sideways=True, turn_p=a.turn_p, away_p=a.away_p)
        else:                         # every label facing the front
            stock.update(sideways=False, turn_p=0.0, away_p=0.0)
        await stocker.do_command(stock)
        man = (await stocker.do_command({"command": "manifest"})).get("packages", [])
        # which way each label looks, in the world (-x: toward the arm, the shelf front)
        faces = {p["slot"]: _facing(p.get("label_face_world")) for p in man}
        log("restocked", len(man), "packages, labels:", faces)
        await asyncio.sleep(5)
        n, pick = 0, []
        # --take turned: sweep until a package has been read by turning (up to --max-first)
        while n < (a.max_first if a.take == "turned" else 1):
            n += 1
            await sweep(s, n, levels)
            reg = (await s.do_command({"command": "sweep_packages", "status": "notified"}))["packages"]
            log(f"notified after sweep {n}:", [(e["recipient"], e["key"][:30], e.get("label_hidden")) for e in reg])
            pick = [e for e in reg if (e.get("label_hidden") if a.take == "turned" else True)]
            if pick:
                break
        if pick and a.take != "none" and a.sweeps > 1:
            e = pick[0]
            # the registry has the front face, the manifest the package centre: match across
            # the shelf (y) and in height (z), not depth
            yz = lambda p: math.dist(p["settled_mm"][1:], e["position_mm"][1:])  # noqa: E731
            near = min(man, key=yz)
            park = st.park_positions(st.load_pool())[near["slot"]]
            await world.do_command({"command": "place_props", "props": [
                {"name": near["slot"], "position_mm": park, "yaw_deg": 0.0, "upright": True}]})
            log(f"took {near['slot']} ({e['recipient']}) off the shelf,",
                f"{yz(near):.0f} mm across/up from the registry's position")
        await asyncio.sleep(5)
        for k in range(a.sweeps - 1):
            await sweep(s, n + 1 + k, levels)
        pk = (await s.do_command({"command": "ledger_packages"}))["packages"]
        log("final:", [(p["status"], p.get("recipient", ""), p.get("detail", "")) for p in pk])
        await asyncio.sleep(12)
    finally:
        Path(a.stop).touch()
        await robot.close()

asyncio.run(main())
