"""The full mailroom cycle for the package-ledger video, driven through Viam as the app sees it.

    PKGSHELF_SECRETS=secrets/cloud.json .venv/bin/python probes/ledger_story.py STOP [--seed 32]

1. Restock the story's cartons (labels, masses), then place each one (LAYOUT): five on shelf-a
   levels 3 and 4, labels facing out, except carton_04, turned so its label faces the side; two
   more wait off the shelf (ARRIVE).
2. Sweep 1: each package is found and read and its recipient notified; carton_04's label can't
   be seen, so the arm picks it, turns it at the inspection camera, reads it and puts it back
   (ledger: turning, then resolved into the notified package). The one beside the inspection
   post is out of reach: needs attention.
3. Two notified packages are collected (LEAVE), the one that needed attention disappears
   (VANISH), and two new ones arrive (ARRIVE), one where a collected one stood.
4. Sweep 2: the arrivals are notified; the ones that left are "not seen: checking".
5. Sweep 3: the collected ones are picked up; the one nobody was told about is missing.

Touches STOP when done so the page recorder (probes/record_page.mjs) stops.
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

# The shelf, placed explicitly (2026-11-19: random restocks put heavy cartons where the arm
# can't read or hold them). slot: (level, y_mm across the shelf, label facing).
# Level 3 left is beside the inspection post: the arm can't reach it, so that package needs
# attention, then disappears (missing). carton_04 shows its label to the side: pick and turn.
LAYOUT = {
    "carton_20": (3, -250.0, "front"),
    "carton_04": (3, 0.0, "side"),
    "carton_19": (3, 280.0, "front"),
    "carton_17": (4, -250.0, "front"),
    "carton_03": (4, 280.0, "front"),
}
ARRIVE = {"carton_10": (4, 10.0, "front"),          # a new package, in an empty spot
          "carton_01": (3, 262.0, "front")}         # a new package, where carton_19 was
LEAVE = ["carton_19", "carton_03"]                  # collected by their recipients
VANISH = ["carton_20"]                              # needed attention; gone without anyone told
TURN = "carton_04"
# Label dressing (art, wear) comes from the restock seed. Two restocks whose dressings read in
# the 2026-11-19 runs on the L4 VM; boxes the second one parks keep the first one's dressing.
DRESS = [
    {"seed": 32, "kinds": ["carton_21", "carton_04", "carton_19", "carton_17", "carton_20", "carton_01", "carton_03"],
     "count": 7, "levels": [2, 3, 4]},       # carton_19, carton_17 (and carton_01)
    {"seed": 32, "kinds": ["carton_01", "carton_03", "carton_04", "carton_05", "carton_08", "carton_10", "carton_17",
                           "carton_18", "carton_19", "carton_20", "carton_21", "carton_22", "carton_24"],
     "count": 12, "levels": [3, 4]},          # carton_04 (read by turning), carton_03, carton_10
]


def check_no_overlap(by, gap_mm=20.0, edge_mm=914.4 / 2 - 78.0):
    """Every spot the story uses (the shelf at the start, and after the swaps) has its boxes
    at least `gap_mm` apart across the shelf, level by level."""
    after = {n: v for n, v in LAYOUT.items() if n not in LEAVE + VANISH} | ARRIVE
    for name, spots in (("start", LAYOUT), ("after the swaps", after)):
        for level in (3, 4):
            ext = sorted((y - along(n, f, by) / 2, y + along(n, f, by) / 2, n)
                         for n, (lv, y, f) in spots.items() if lv == level)
            for lo, hi, n in ext:
                if lo < -edge_mm or hi > edge_mm:
                    raise SystemExit(f"{name}: {n} runs into a post on level {level} ({lo:.0f}..{hi:.0f} mm)")
            for (lo1, hi1, n1), (lo2, hi2, n2) in zip(ext, ext[1:]):
                if lo2 - hi1 < gap_mm:
                    raise SystemExit(f"{name}: {n1} and {n2} overlap on level {level} ({lo2 - hi1:.0f} mm apart)")


def along(slot, facing, by):
    dims = by[slot]["dims_mm"]
    return dims[1] if facing == "side" else dims[0]


def place(slot, level, y_mm, facing, dims):
    """A world pose on shelf-a, the way the stocker computes one (stocker.plan)."""
    shelf = [x for x in st.spec.load().shelves if x.name == "shelf-a"][0]
    deep = dims[0] if facing == "side" else dims[1]
    local = [-y_mm, 25.0 + deep / 2, shelf.levels_mm[level - 1] + st.DROP_MM]
    yaw = shelf.facing_deg + 90.0 + (90.0 if facing == "side" else 0.0)
    return {"name": slot, "position_mm": [round(v, 1) for v in shelf.to_world(local)],
            "yaw_deg": yaw % 360.0, "upright": True}


def log(*a):
    print(time.strftime("%H:%M:%S"), *a, flush=True)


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


async def ledger(s):
    return (await s.do_command({"command": "ledger_packages"}))["packages"]


def nearest(man, pos):
    """The manifest package for a registry position (the registry has the front face, the
    manifest the centre: match across the shelf and in height, not depth)."""
    yz = lambda p: math.dist(p["settled_mm"][1:], pos[1:])  # noqa: E731
    m = min(man, key=yz)
    return m, yz(m)


async def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("stop")
    ap.add_argument("--seed", type=int, default=32, help="label dressing and masses")
    ap.add_argument("--only-first", action="store_true", help="rehearsal: stop after sweep 1")
    a = ap.parse_args()
    levels = [3, 4]
    robot = await connect()
    try:
        s = Generic.from_robot(robot, "package-buddy-main")
        stocker = Generic.from_robot(robot, "stocker")
        world = GenericComponent.from_robot(robot, "sim-world")
        g = Gripper.from_robot(robot, "gripper")
        if (await g.is_holding_something()).is_holding_something:
            await g.open()
            log("gripper was holding something: opened")
        log("ledger", len(await ledger(s)), "packages at start")
        log("turn:", (await s.do_command({"command": "sweep_config", "turn": True}))["config"]["turn"])
        parks = st.park_positions(st.load_pool())

        # 1. the shelf: restock the boxes (labels and masses), then put each where the story needs it
        names = list(LAYOUT) + list(ARRIVE)
        by = {}
        for d in DRESS:
            await stocker.do_command({"command": "restock", "seed": d["seed"], "count": d["count"], "layout": "tidy",
                                      "levels": d["levels"], "shelves": ["shelf-a"], "kinds": d["kinds"],
                                      "sideways": False, "turn_p": 0.0, "away_p": 0.0})
            man = (await stocker.do_command({"command": "manifest"})).get("packages", [])
            by.update({p["slot"]: p for p in man})
        missing = [n for n in names if n not in by]
        if missing:
            raise SystemExit(f"restock didn't dress {missing}")
        check_no_overlap(by)
        # two restocks from one seed reuse labels (carton_08 and carton_19 both carry Priya
        # Raman's SL2461352659441336): the ledger would rightly call them one package
        trk = {}
        for n in names:
            t = (by[n].get("label") or {}).get("tracking")
            if t in trk:
                raise SystemExit(f"{n} and {trk[t]} carry the same label {t}")
            trk[t] = n
        log("labels:", {n: (by[n]["label"].get("recipient"), by[n]["label"].get("tracking")) for n in names})
        moves = [place(n, *LAYOUT[n], by[n]["dims_mm"]) for n in LAYOUT]
        # everything else the restocks put on the shelf goes back to the floor (2026-11-19: two
        # cartons the second restock placed were left where they were, inside the story's boxes)
        moves += [{"name": n, "position_mm": parks[n], "yaw_deg": 0.0, "upright": True}
                  for n in by if n not in LAYOUT]
        await world.do_command({"command": "place_props", "props": moves})
        log("on the shelf:", [(n, LAYOUT[n], by[n].get("mass_kg")) for n in LAYOUT])
        log("to arrive later:", list(ARRIVE))
        await asyncio.sleep(8)

        # 2. sweep 1: identify, notify, turn
        await sweep(s, 1, levels)
        pk = await ledger(s)
        log("after sweep 1:", [(p["status"], p.get("recipient", ""), p.get("level"), p.get("detail", "")) for p in pk])
        if a.only_first:
            await asyncio.sleep(10)
            return
        await asyncio.sleep(10)

        # 3. some leave, some arrive
        await world.do_command({"command": "place_props", "props": [
            {"name": n, "position_mm": parks[n], "yaw_deg": 0.0, "upright": True} for n in LEAVE + VANISH]})
        log("collected:", LEAVE, "vanished:", VANISH)
        await asyncio.sleep(6)
        await world.do_command({"command": "place_props", "props": [
            place(n, *ARRIVE[n], by[n]["dims_mm"]) for n in ARRIVE]})
        log("arrived:", list(ARRIVE))
        await asyncio.sleep(8)

        # 4-5. sweeps 2 and 3
        for n in (2, 3):
            await sweep(s, n, levels)
            pk = await ledger(s)
            log(f"after sweep {n}:", [(p["status"], p.get("recipient", ""), p.get("level"), p.get("detail", "")) for p in pk])
            await asyncio.sleep(10)
    finally:
        Path(a.stop).touch()
        await robot.close()

asyncio.run(main())
