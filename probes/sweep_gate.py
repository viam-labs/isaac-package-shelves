"""P1a / P3 gate (docs/hallway-monitor-plan.md): restock N cartons on shelf-a, labels facing
out, run one package-buddy sweep, and count how many of the manifest's tracking numbers the
ledger now holds.

    PKGSHELF_SECRETS=secrets/cloud.json .venv/bin/python probes/sweep_gate.py [--seed 32] [--count 7]
"""
import argparse
import asyncio
import json
import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from viam.services.generic import Generic  # noqa: E402
from viam_client import connect  # noqa: E402


def log(*a):
    print(time.strftime("%H:%M:%S"), *a, flush=True)


def norm(s) -> str:
    return "".join(ch for ch in str(s or "").upper() if ch.isalnum())


async def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--seed", type=int, default=32)
    ap.add_argument("--count", type=int, default=7)
    ap.add_argument("--levels", default="3,4,5")
    ap.add_argument("--out", default="")
    a = ap.parse_args()
    levels = [int(x) for x in a.levels.split(",")]
    robot = await connect()
    try:
        s = Generic.from_robot(robot, "package-buddy-main")
        stocker = Generic.from_robot(robot, "stocker")
        r = await stocker.do_command({"command": "restock", "seed": a.seed, "count": a.count, "layout": "tidy",
                                      "levels": levels, "shelves": ["shelf-a"], "sideways": False,
                                      "turn_p": 0.0, "away_p": 0.0})
        man = r.get("packages", [])
        log("restocked:", len(man), "all ok" if r.get("all_ok", all(m.get("ok") for m in man)) else "NOT all ok",
            [(m["slot"], int(m["level"]), m.get("ok")) for m in man])
        log("sweep_reset:", await s.do_command({"command": "sweep_reset"}))
        t0 = time.time()
        r = await s.do_command({"command": "sweep_start", "levels": levels, "client_id": "gate"})
        log("sweep_start:", r)
        while True:
            await asyncio.sleep(5)
            p = await s.do_command({"command": "sweep_poll", "since": 10**9})
            if p["state"] in ("idle", "error"):
                log(f"sweep {time.time() - t0:.0f}s: {p['state']} {p.get('result')} {p.get('last_error')}")
                break
        pk = (await s.do_command({"command": "ledger_packages"})).get("packages", [])
        got = {norm(x.get("tracking")) for x in pk if x.get("tracking")}
        rows = []
        for m in man:
            t = norm((m.get("label") or {}).get("tracking"))
            rows.append({"slot": m["slot"], "level": int(m["level"]), "tracking": t, "read": t in got})
        n = sum(r["read"] for r in rows)
        log(f"READ {n} of {len(rows)}")
        for r_ in rows:
            log("  ", r_)
        log("ledger:", [(x.get("status"), x.get("recipient"), x.get("level"), x.get("bay")) for x in pk])
        if a.out:
            Path(a.out).write_text(json.dumps({"seed": a.seed, "rows": rows, "ledger": pk}, indent=1, default=str))
    finally:
        await robot.close()

asyncio.run(main())
