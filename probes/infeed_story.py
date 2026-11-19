"""R3 + R4: a package comes in on the infeed, is read and catalogued, forked off the staging
slats and set down on the shelf (docs/fork-infeed-plan.md), driven through Viam as the app
sees it.

    PKGSHELF_SECRETS=secrets/cloud.json .venv/bin/python probes/infeed_story.py STOP \\
        [--slot carton_19] [--seed 32] [--stop-after pick|place|""] [--no-run]

1. Every pool package goes back to its park spot (an empty shelf, an empty staging area).
2. A restock dresses the labels (seed 32: the dressings that read on the L4 VM), then the
   chosen carton is put on the far end of the infeed belt, label toward the arm.
3. It rides the belt (place_props steps) across onto the staging slats, up to the stop rail.
4. package-buddy's `sweep_infeed` runs: look, measure, read, catalogue, fork pick, place,
   notify. The probe polls and logs every step.
Touches STOP when done so the page recorder (probes/record_page.mjs) stops.
"""
import argparse
import asyncio
import json
import sys
import time
from pathlib import Path

sys.path.insert(0, "probes")
sys.path.insert(0, ".")
from viam.components.generic import Generic as GenericComponent  # noqa: E402
from viam.services.generic import Generic  # noqa: E402
from viam_client import connect  # noqa: E402

from packages import stocker as st  # noqa: E402
from shelf import slats, spec  # noqa: E402

PREFER = ["carton_19", "carton_17", "carton_03", "carton_10", "carton_01"]
DRESS = {"seed": 32, "kinds": ["carton_21", "carton_04", "carton_19", "carton_17", "carton_20", "carton_01", "carton_03"],
         "count": 7, "levels": [2, 3, 4]}


def log(*a):
    print(time.strftime("%H:%M:%S"), *a, flush=True)


def fits(p) -> bool:
    w, d, h = p["dims_mm"]
    return w <= 300 and d <= 300 and 60 <= h <= 260 and p.get("mass_kg", 1.0) <= 3.0


async def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("stop")
    ap.add_argument("--slot", default="")
    ap.add_argument("--stop-after", default="")
    ap.add_argument("--no-run", action="store_true", help="stage the package only")
    ap.add_argument("--lead-s", type=float, default=6.0, help="pause before the belt moves (recording lead-in)")
    a = ap.parse_args()
    cell = spec.load()
    stg, feed = slats.staging(cell), slats.infeed(cell)
    robot = await connect()
    try:
        s = Generic.from_robot(robot, "package-buddy-main")
        stocker = Generic.from_robot(robot, "stocker")
        world = GenericComponent.from_robot(robot, "sim-world")
        pool = st.load_pool()
        parks = st.park_positions(pool)

        # 1-2. dress the labels (the restock places them), then park everything
        await stocker.do_command({"command": "restock", "seed": DRESS["seed"], "count": DRESS["count"], "layout": "tidy",
                                  "levels": DRESS["levels"], "shelves": ["shelf-a"], "kinds": DRESS["kinds"],
                                  "sideways": False, "turn_p": 0.0, "away_p": 0.0})
        man = {p["slot"]: p for p in (await stocker.do_command({"command": "manifest"})).get("packages", [])}
        await world.do_command({"command": "place_props", "props": [
            {"name": n, "position_mm": parks[n], "yaw_deg": 0.0, "upright": True} for n in parks]})
        slot = a.slot or next((n for n in PREFER if n in man and fits(man[n])), None) \
            or next(n for n, p in man.items() if fits(p))
        p = man[slot]
        w, d, h = p["dims_mm"]
        lab = p.get("label") or {}
        log("package:", slot, f"{w:.0f} x {d:.0f} x {h:.0f} mm", p.get("mass_kg"), "kg,",
            lab.get("recipient"), lab.get("tracking"))
        # label toward the arm (+y): yaw 180 (yaw 270 faces it -x, the shelf front; measured
        # in probes/ledger_story.py); then dims[0] runs along x, dims[1] along y
        near = stg["near_y_mm"] - 25.0                 # its arm-side face: the heel clear of the camera
        y = near - d / 2
        z = feed["top_mm"] + st.DROP_MM
        x0 = feed["x_range_mm"][0] + w / 2 + 40.0
        x1 = stg["rail_x_mm"] - 2.0 - w / 2
        await world.do_command({"command": "place_props", "props": [
            {"name": slot, "position_mm": [x0, y, z], "yaw_deg": 180.0, "upright": True}]})
        log(f"on the infeed at x {x0:.0f}; riding to {x1:.0f} (the stop rail)")
        await asyncio.sleep(a.lead_s)

        # 3. the belt: steps along +x
        x, step = x0, 30.0
        while x < x1:
            x = min(x1, x + step)
            await world.do_command({"command": "place_props", "props": [
                {"name": slot, "position_mm": [x, y, z], "yaw_deg": 180.0, "upright": True}]})
            await asyncio.sleep(0.12)
        await asyncio.sleep(3.0)
        pose = (await world.do_command({"command": "prop_poses", "names": [slot]})).get("props", {}).get(slot, {})
        log("at the stop:", json.dumps(pose)[:200])
        if a.no_run:
            return

        # 4. the infeed
        r = await s.do_command({"command": "sweep_infeed", "stop_after": a.stop_after, "client_id": "story"})
        log("infeed:", r)
        if not r.get("ok"):
            return
        since, t0 = 10**9, time.time()
        first = await s.do_command({"command": "sweep_poll", "since": -1})
        since = first.get("event_seq", 0)
        while True:
            await asyncio.sleep(2.0)
            q = await s.do_command({"command": "sweep_poll", "since": since})
            for e in q.get("events", []):
                since = max(since, e["seq"] + 1)
                if e.get("flow") == "infeed" or e.get("leaf") in ("control",):
                    log(f"  {e['leaf']}: {'ok' if e['ok'] else 'FAIL ' + str(e.get('reason'))} "
                        f"{e.get('s', 0):.1f}s {json.dumps(e.get('evidence'), default=str)[:300]}")
            if q["state"] in ("idle", "error"):
                log(f"infeed {time.time() - t0:.0f}s: {q['state']} {q.get('result')} {q.get('last_error')}")
                break
        pk = (await s.do_command({"command": "ledger_packages"}))["packages"]
        log("ledger:", [(x["status"], x.get("recipient", ""), x.get("shelf"), x.get("level"), x.get("bay")) for x in pk])
        await asyncio.sleep(8)
    finally:
        Path(a.stop).touch()
        await robot.close()

asyncio.run(main())
