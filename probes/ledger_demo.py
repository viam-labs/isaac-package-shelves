"""The ledger demo, driven through Viam as the app sees it: restock the shelf, sweep, take one
notified package off the shelf (the stocker's park position), sweep twice more so the ledger
records it picked up. Touches STOP when done so the page recorder stops.

    PKGSHELF_SECRETS=secrets/cloud.json .venv/bin/python probes/ledger_demo.py STOP [seed] [count]

Recorded with probes/record_page.mjs on package-buddy's packages app (2026-11-18: seed 1, 5 packages).
"""
import asyncio, json, math, sys, time
from pathlib import Path
sys.path.insert(0, "probes"); sys.path.insert(0, ".")
from viam.components.generic import Generic as GenericComponent
from viam.services.generic import Generic
from viam_client import connect
from packages import stocker as st

STOP = Path(sys.argv[1])
SEED = int(sys.argv[2]) if len(sys.argv) > 2 else 21
COUNT = int(sys.argv[3]) if len(sys.argv) > 3 else 6
LEVELS = [3, 4]


def log(*a):
    print(time.strftime("%H:%M:%S"), *a, flush=True)


async def sweep(s, n):
    r = await s.do_command({"command": "sweep_start", "levels": LEVELS, "client_id": "demo"})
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
    robot = await connect()
    try:
        s = Generic.from_robot(robot, "package-buddy-main")
        stocker = Generic.from_robot(robot, "stocker")
        world = GenericComponent.from_robot(robot, "sim-world")
        log("ledger", (await s.do_command({"command": "ledger_packages"}))["packages"].__len__(), "packages at start")
        # pick-and-turn off: a failed pick can leave a package in the gripper, which stops
        # every later sweep (found 2026-11-18); this demo is about the record
        log("turn off:", (await s.do_command({"command": "sweep_config", "turn": False}))["config"]["turn"])
        await asyncio.sleep(8)
        # every label facing the front: this demo is about the record, not pick-and-turn
        r = await stocker.do_command({"command": "restock", "seed": SEED, "count": COUNT, "layout": "tidy",
                                      "levels": LEVELS, "shelves": ["shelf-a"], "sideways": False, "turn_p": 0.0, "away_p": 0.0})
        man = (await stocker.do_command({"command": "manifest"})).get("packages", [])
        log("restocked", len(man), "packages:", [p["slot"] for p in man])
        await asyncio.sleep(5)
        await sweep(s, 1)
        reg = (await s.do_command({"command": "sweep_packages", "status": "notified"}))["packages"]
        log("notified after sweep 1:", [(e["recipient"], e["key"][:30]) for e in reg])
        if reg:
            e = reg[0]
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
        await sweep(s, 2)
        await sweep(s, 3)
        pk = (await s.do_command({"command": "ledger_packages"}))["packages"]
        log("final:", [(p["status"], p.get("recipient", "")) for p in pk])
        await asyncio.sleep(12)
    finally:
        STOP.touch()
        await robot.close()

asyncio.run(main())
