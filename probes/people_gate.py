"""P2 gate (docs/hallway-monitor-plan.md): people actions one at a time through the stocker;
after each, every package's pose against the one before. Passes when each action's package
lands where it is logged (its shelf's footprint, on the logged level's deck, upright) and no
other package moved more than 5 mm.

    PKGSHELF_SECRETS=secrets/cloud.json .venv/bin/python probes/people_gate.py [--fill 8] [--actions 20]
"""
import argparse
import asyncio
import math
import random
import sys
import time
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path[:0] = [str(HERE), str(HERE.parent / "packages"), str(HERE.parent / "shelf")]
from viam.components.generic import Generic as GenericComponent  # noqa: E402
from viam.services.generic import Generic  # noqa: E402
from viam_client import connect  # noqa: E402

import spec  # noqa: E402
import stocker as st  # noqa: E402


def log(*a):
    print(time.strftime("%H:%M:%S"), *a, flush=True)


async def poses(world, names):
    got = (await world.do_command({"command": "prop_poses", "names": names})).get("props", {})
    return {n: got[n]["position_mm"] for n in names if got.get(n, {}).get("position_mm")}


def on_deck(cell, ev) -> str:
    to = ev.get("to")
    if not to:
        return ""
    s = cell.shelf(to["shelf"])
    p = to.get("settled_mm")          # absent (not None) when the pose was unknown
    if not p:
        return "no settled pose"
    top = s.levels_mm[int(to["level"]) - 1]
    fx, fy = s.front_center_mm
    if not (fx - 5 <= p[0] <= fx + s.depth_mm and abs(p[1] - fy) <= s.width_mm / 2):
        return f"off the shelf's footprint {p}"
    if abs(p[2] - top) > 12:
        return f"z {p[2]:.0f} vs deck {top:.0f}"
    if (to.get("tilt_deg") or 0) > 5:
        return f"tilted {to['tilt_deg']} deg"
    return ""


async def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--fill", type=int, default=8)
    ap.add_argument("--actions", type=int, default=20)
    ap.add_argument("--seed", type=int, default=11)
    a = ap.parse_args()
    cell = spec.load()
    names = [s["name"] for s in st.load_pool()]
    rng = random.Random(a.seed)
    robot = await connect()
    bad = []
    try:
        stocker = Generic.from_robot(robot, "stocker")
        world = GenericComponent.from_robot(robot, "sim-world")
        log("reset:", await stocker.do_command({"command": "people_reset", "seed": a.seed}))
        plan = ["put"] * a.fill + [rng.choice(["put", "take", "move", "move"]) for _ in range(a.actions)]
        for k, kind in enumerate(plan):
            before = await poses(world, names)
            ev = await stocker.do_command({"command": kind})
            if ev.get("skipped"):
                log(f"{k:2d} {kind}: skipped ({ev['skipped']})")
                continue
            await asyncio.sleep(1.0)
            after = await poses(world, names)
            moved = [n for n in names if n != ev["slot"] and n in before and n in after
                     and math.dist(before[n], after[n]) > 5.0]
            why = on_deck(cell, ev)
            if moved or why:
                bad.append((k, kind, ev["slot"], moved, why))
            to, fr = ev.get("to") or {}, ev.get("from") or {}
            log(f"{k:2d} {kind:4s} {ev['slot']:10s} {fr.get('shelf', '')} {fr.get('level', '')} -> "
                f"{to.get('shelf', '')} {to.get('level', '')}  {'OK' if not (moved or why) else f'BAD moved={moved} {why}'}")
        log(f"{'PASS' if not bad else 'FAIL'}: {len(plan)} actions, {len(bad)} bad")
        for b in bad:
            log("  ", b)
    finally:
        await robot.close()

asyncio.run(main())
