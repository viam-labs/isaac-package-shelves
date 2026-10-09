"""Run one live sweep through the mailroom service and save its events for scoring.

Test setup (restocking) goes through the stocker; the sweep itself only through the
mailroom service's DoCommand, exactly as the web app drives it.

    PKGSHELF_SECRETS=secrets/cloud.json .venv/bin/python probes/mailroom_sweep.py \\
        [--restock SEED] [--layout tidy] [--count 12] [--levels 3,4,5]
    then: probes/score_mailroom.py --events <printed path>
"""

import argparse
import asyncio
import json
import sys
import time
from pathlib import Path

from viam.services.generic import Generic

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
from viam_client import connect  # noqa: E402


async def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--restock", type=int, default=None)
    ap.add_argument("--layout", default="tidy")
    ap.add_argument("--count", type=int, default=12)
    ap.add_argument("--levels", default="3,4,5")
    a = ap.parse_args()
    robot = await connect()
    out = HERE.parent / ".scratch" / "mailroom" / f"live-{time.strftime('%Y%m%d-%H%M%S')}.jsonl"
    out.parent.mkdir(parents=True, exist_ok=True)
    try:
        mr = Generic.from_robot(robot, "mailroom")
        if a.restock is not None:
            res = await Generic.from_robot(robot, "stocker").do_command(
                {"command": "restock", "seed": a.restock, "count": a.count, "layout": a.layout})
            print("restocked:", res.get("restock_id"), len(res["packages"]), "packages")
        first = await mr.do_command({"command": "poll", "since": -1})
        since = int(first["event_seq"])
        r = await mr.do_command({"command": "start", "levels": [int(x) for x in a.levels.split(",")],
                                 "client_id": "probe"})
        print("start:", r)
        if not r.get("ok"):
            return
        t0, last = time.time(), None
        with out.open("w") as f:
            while True:
                p = await mr.do_command({"command": "poll", "since": since})
                for e in p["events"]:
                    f.write(json.dumps(e) + "\n")
                    since = int(e["seq"]) + 1
                    if e["leaf"] not in ("control",):
                        ok = "ok" if e["ok"] else f"FAIL {e['reason']}"
                        print(f"{time.time() - t0:6.1f}s {e['leaf']:18} {ok:22} {e.get('candidate') or ''}")
                cur = (p.get("current") or {}).get("leaf")
                if cur != last:
                    last = cur
                if p["state"] in ("idle", "error") and not p["events"]:
                    print("result:", p["result"], p.get("last_error"), p.get("stats"))
                    break
                await asyncio.sleep(0.5)
        posts = await mr.do_command({"command": "posts", "since": 0})
        print("dry-run posts:")
        for t in posts["posts"][-20:]:
            print("  ", t.replace("\n", " | "))
        print("events:", out)
    finally:
        await robot.close()


if __name__ == "__main__":
    asyncio.run(main())
