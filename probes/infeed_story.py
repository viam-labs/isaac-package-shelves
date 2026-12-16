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
from viam.components.camera import Camera  # noqa: E402,F401  (registered before connecting)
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


async def run_infeed(s, wait_s=0.0, stop_after=""):
    r = await s.do_command({"command": "sweep_infeed", "stop_after": stop_after, "wait_s": wait_s, "client_id": "story"})
    log("infeed:", r)
    if not r.get("ok"):
        return None
    since = (await s.do_command({"command": "sweep_poll", "since": -1})).get("event_seq", 0)
    t0 = time.time()
    while True:
        await asyncio.sleep(2.0)
        q = await s.do_command({"command": "sweep_poll", "since": since})
        for e in q.get("events", []):
            since = max(since, e["seq"] + 1)
            if e.get("flow") == "infeed":
                log(f"  {e['leaf']}: {'ok' if e['ok'] else 'FAIL ' + str(e.get('reason'))} "
                    f"{e.get('s', 0):.1f}s {json.dumps(e.get('evidence'), default=str)[:300]}")
        if q["state"] in ("idle", "error"):
            log(f"infeed {time.time() - t0:.0f}s: {q['state']} {q.get('result')} {q.get('last_error')}")
            return q.get("result")


TINE = "/World/arm/link6/arm_tool/collision/fork_tine_1"


async def trace(world, slot, path):
    """Fork and package poses at 2 Hz: the package in link6's frame, so a slide along the
    tines (or off them) shows as a change there."""
    import numpy as np
    with open(path, "a") as f:
        while True:
            try:
                pr = (await world.do_command({"command": "prim_poses", "paths": ["/World/arm/link6", TINE]}))["prims"]
                pp = (await world.do_command({"command": "prop_poses", "names": [slot]}))["props"][slot]
                L = pr["/World/arm/link6"]
                R = np.column_stack([L["x_axis"], L["y_axis"], L["z_axis"]])
                rel = R.T @ (np.asarray(pp["position_mm"]) - np.asarray(L["position_mm"]))
                f.write(json.dumps({"t": round(time.time(), 2), "slot": slot, "pkg_world": [round(v, 1) for v in pp["position_mm"]],
                                    "pkg_in_link6": [round(float(v), 1) for v in rel],
                                    "tine_world": [round(v, 1) for v in pr[TINE]["position_mm"]],
                                    "tool_axis": [round(v, 3) for v in L["z_axis"]],
                                    # the tines' sideways axis: its world z is the deck's roll
                                    "x_axis": [round(v, 3) for v in L["x_axis"]],
                                    "y_axis": [round(v, 3) for v in L["y_axis"]]}) + "\n")
                f.flush()
            except asyncio.CancelledError:
                raise
            except Exception:  # noqa: BLE001
                pass
            await asyncio.sleep(0.5)


async def sweep(s, n, levels):
    r = await s.do_command({"command": "sweep_start", "levels": levels, "client_id": "story"})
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
    ap.add_argument("--slot", default="", help="one package (default: the first that fits)")
    ap.add_argument("--packages", default="", help="several, one after another, e.g. carton_19,carton_03,envelope_01")
    ap.add_argument("--sweeps", type=int, default=0, help="sweeps after the infeed (tracking)")
    ap.add_argument("--take", default="", help="before the sweeps, take this placed package away (picked up)")
    ap.add_argument("--wait", action="store_true", help="start the infeed first and let it wait for the arrival")
    ap.add_argument("--stop-after", default="")
    ap.add_argument("--no-run", action="store_true", help="stage the package only")
    ap.add_argument("--rail-gap", type=float, default=2.0, help="the package stops this far short of the stop rail (mm)")
    ap.add_argument("--trace", default="", help="log fork and package poses at 2 Hz to this JSONL")
    ap.add_argument("--lead-s", type=float, default=6.0, help="pause before the belt moves (recording lead-in)")
    ap.add_argument("--rec-file", default="", help="touch this before --rec-before goes on the belt (a recorder waits for it)")
    ap.add_argument("--rec-before", default="", help="the package the recording starts with")
    ap.add_argument("--rec-lead-s", type=float, default=20.0, help="after touching --rec-file: the recorder's start-up")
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
        # an envelope (flat mail, label on top): a second dressing, another seed, so its
        # label can't repeat a carton's
        names = [n for n in a.packages.split(",") if n] or [a.slot or next(
            (n for n in PREFER if n in man and fits(man[n])), None) or next(n for n, p in man.items() if fits(p))]
        # anything asked for that the first dressing didn't label (flat mail, other cartons):
        # a second dressing with another seed, so its labels can't repeat the first's
        extra = [n for n in names if n not in man]
        if extra:
            await stocker.do_command({"command": "restock", "seed": 33, "count": len(extra), "layout": "tidy",
                                      "levels": [2, 3], "shelves": ["shelf-a"], "kinds": extra,
                                      "sideways": False, "turn_p": 0.0, "away_p": 0.0})
            man.update({p["slot"]: p for p in (await stocker.do_command({"command": "manifest"})).get("packages", [])
                        if p["slot"] in extra})
            await world.do_command({"command": "place_props", "props": [
                {"name": n, "position_mm": parks[n], "yaw_deg": 0.0, "upright": True} for n in extra]})
            missing = [n for n in names if n not in man]
            if missing:
                raise SystemExit(f"couldn't dress {missing}")
        for slot in names:
            p = man[slot]
            w, d, h = p["dims_mm"]
            lab = p.get("label") or {}
            log("package:", slot, f"{w:.0f} x {d:.0f} x {h:.0f} mm", p.get("mass_kg"), "kg,",
                lab.get("recipient"), lab.get("tracking"))
            if a.rec_file and slot == a.rec_before:
                Path(a.rec_file).touch()
                log("recording from here")
                await asyncio.sleep(a.rec_lead_s)
            if a.wait:
                r = await s.do_command({"command": "sweep_infeed", "wait_s": 240.0, "client_id": "story"})
                log("infeed started first, waiting for the arrival:", r)
                await asyncio.sleep(45.0)       # the arm takes its look over the staging area
            # cartons: label toward the arm (+y), yaw 180 (yaw 270 faces it -x; measured in
            # probes/ledger_story.py): dims[0] runs along x, dims[1] along y. Flat mail lies
            # label up, its long side along y.
            yaw = 180.0 if slot.startswith("carton") else 90.0
            wx, dy = (w, d) if yaw == 180.0 else (d, w)
            near = stg["near_y_mm"] - 25.0             # its arm-side face: the heel clear of the camera
            y = near - dy / 2
            z = feed["top_mm"] + st.DROP_MM
            x0 = feed["x_range_mm"][0] + wx / 2 + 40.0
            x1 = stg["rail_x_mm"] - a.rail_gap - wx / 2
            await world.do_command({"command": "place_props", "props": [
                {"name": slot, "position_mm": [x0, y, z], "yaw_deg": yaw, "upright": True}]})
            log(f"on the infeed at x {x0:.0f}; riding to {x1:.0f} (the stop rail)")
            await asyncio.sleep(a.lead_s)
            x, step = x0, 30.0                         # the belt: steps along +x
            while x < x1:
                x = min(x1, x + step)
                await world.do_command({"command": "place_props", "props": [
                    {"name": slot, "position_mm": [x, y, z], "yaw_deg": yaw, "upright": True}]})
                await asyncio.sleep(0.12)
            await asyncio.sleep(3.0)
            pose = (await world.do_command({"command": "prop_poses", "names": [slot]})).get("props", {}).get(slot, {})
            log("at the stop:", [round(v) for v in pose.get("position_mm", [])])
            if a.no_run:
                continue
            if a.wait:
                since = (await s.do_command({"command": "sweep_poll", "since": -1})).get("event_seq", 0)
                while True:
                    await asyncio.sleep(2.0)
                    q = await s.do_command({"command": "sweep_poll", "since": since})
                    for e in q.get("events", []):
                        since = max(since, e["seq"] + 1)
                        if e.get("flow") == "infeed":
                            log(f"  {e['leaf']}: {'ok' if e['ok'] else 'FAIL ' + str(e.get('reason'))} "
                                f"{e.get('s', 0):.1f}s {json.dumps(e.get('evidence'), default=str)[:300]}")
                    if q["state"] in ("idle", "error"):
                        log(f"infeed: {q['state']} {q.get('result')} {q.get('last_error')}")
                        break
                result = q.get("result") or ""
            else:
                tracer = asyncio.get_running_loop().create_task(trace(world, slot, a.trace)) if a.trace else None
                result = await run_infeed(s, stop_after=a.stop_after) or ""
                if tracer:
                    tracer.cancel()
            if "shelved" not in result and "flat mail" not in result:
                # a failure: what the cameras saw, for the diagnosis
                from viam.components.camera import Camera
                shots = Path(a.stop).parent / "failures"
                shots.mkdir(parents=True, exist_ok=True)
                for cam in ("photo-infeed", "photo-place", "sweep-view"):
                    try:
                        imgs, _ = await Camera.from_robot(robot, cam).get_images(timeout=60)
                        img = next(i for i in imgs if "depth" not in (i.name or ""))
                        (shots / f"{slot}-{cam}.jpg").write_bytes(img.data)
                    except Exception as e:  # noqa: BLE001
                        log("couldn't save", cam, str(e)[:80])
            if "shelved" not in result:
                # not shelved (flat mail, or a failure): a person takes it off the staging slats
                await world.do_command({"command": "place_props", "props": [
                    {"name": slot, "position_mm": parks[slot], "yaw_deg": 0.0, "upright": True}]})
                log(slot, "taken off the staging slats by hand:", result)
            pose = (await world.do_command({"command": "prop_poses", "names": [slot]})).get("props", {}).get(slot, {})
            log(slot, "now at", [round(v) for v in pose.get("position_mm", [])])

        if a.sweeps:
            await asyncio.sleep(5)
            if a.take:
                await world.do_command({"command": "place_props", "props": [
                    {"name": a.take, "position_mm": parks[a.take], "yaw_deg": 0.0, "upright": True}]})
                log("collected:", a.take)
                await asyncio.sleep(5)
            levels = [3, 4]
            for n in range(1, a.sweeps + 1):
                await sweep(s, n, levels)
                pk = (await s.do_command({"command": "ledger_packages"}))["packages"]
                log(f"after sweep {n}:", [(x["status"], x.get("recipient", ""), x.get("level"), x.get("bay"),
                                           x.get("detail", "")) for x in pk])
        pk = (await s.do_command({"command": "ledger_packages"}))["packages"]
        log("ledger:", [(x["status"], x.get("recipient", ""), x.get("shelf"), x.get("level"), x.get("bay")) for x in pk])
        await asyncio.sleep(8)
    finally:
        Path(a.stop).touch()
        await robot.close()

asyncio.run(main())
