"""G6 placement half: restock N seeds and report how many packages arrive, upright, in place.

    .venv/bin/python probes/restock_sweep.py [--seeds 20] [--count 12]
"""

import argparse
import asyncio
import json
import sys
from pathlib import Path

from viam.components.generic import Generic
from viam.services.generic import Generic as GenericService

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
sys.path.insert(0, str(HERE.parent / "packages"))
import stocker  # noqa: E402
from viam_client import connect  # noqa: E402



async def _restock(robot, seed, count):
    """Through the machine's stocker service, so labels are written where Isaac runs
    (locally or in a cloud sim sandbox)."""
    res = await GenericService.from_robot(robot, "stocker").do_command(
        {"command": "restock", "seed": seed, "count": count})
    for m in res["packages"]:   # protobuf Struct numbers come back as floats
        m["level"] = int(m["level"])
        m["attempts"] = int(m.get("attempts", 1))
    return res


async def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--seeds", type=int, default=20)
    ap.add_argument("--count", type=int, default=12)
    ap.add_argument("--out", default=".scratch/runs/restock_sweep.json")
    a = ap.parse_args()
    robot = await connect()
    rows = []
    try:
        world = Generic.from_robot(robot, "sim-world")
        for seed in range(100, 100 + a.seeds):
            res = await _restock(robot, seed, a.count)
            pk = res["packages"]
            rows.append({"seed": seed, "n": len(pk), "ok": sum(m["ok"] for m in pk),
                         "retried": sum(m["attempts"] > 1 for m in pk),
                         "worst_xy": max(m["xy_err_mm"] or 0 for m in pk),
                         "worst_tilt": max(m["tilt_deg"] or 0 for m in pk),
                         "bad": [m["slot"] for m in pk if not m["ok"]]})
            print(rows[-1])
    finally:
        await robot.close()
    total = sum(r["n"] for r in rows)
    ok = sum(r["ok"] for r in rows)
    summary = {"seeds": len(rows), "packages": total, "ok": ok,
               "retried": sum(r["retried"] for r in rows),
               "worst_xy_mm": max(r["worst_xy"] for r in rows),
               "worst_tilt_deg": max(r["worst_tilt"] for r in rows)}
    Path(a.out).write_text(json.dumps({"summary": summary, "rows": rows}, indent=1))
    print("SUMMARY", summary)


if __name__ == "__main__":
    asyncio.run(main())
