"""Score a mailroom run against the stocker's manifest (ground truth: scoring only).

For each package the manifest puts on the swept shelf and levels, find the run's notice or
escalation at that place (same level, within --tol mm along the shelf). Reports:
  correct    notified, right person
  WRONG      notified, wrong person          (the number that must stay 0)
  escalated  posted as unreadable / uncertain / no label
  missed     no notice and no escalation (never seen)
  duplicate  a package notified more than once across the run's sweeps

    PKGSHELF_SECRETS=secrets/cloud.json .venv/bin/python probes/score_mailroom.py \\
        --events .scratch/mailroom/events-*.jsonl [--levels 3,4,5]
"""

import argparse
import asyncio
import json
import sys
from collections import Counter
from pathlib import Path

from viam.services.generic import Generic

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
from viam_client import connect  # noqa: E402


async def manifest():
    robot = await connect()
    try:
        return await Generic.from_robot(robot, "stocker").do_command({"command": "manifest"})
    finally:
        await robot.close()


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--events", required=True)
    ap.add_argument("--shelf", default="shelf-a")
    ap.add_argument("--levels", default="3,4,5")
    ap.add_argument("--tol", type=float, default=150.0)
    a = ap.parse_args()
    levels = {int(x) for x in a.levels.split(",")}
    events = [json.loads(l) for l in Path(a.events).read_text().splitlines()]
    notes = [e for e in events if e["leaf"] == "Notify" and e["ok"]]
    known = [e for e in events if e["leaf"] in ("IsKnown", "AlreadyNotified") and e["ok"]]
    escs = [e for e in events if e["leaf"] == "Escalate" and e["ok"]]
    m = asyncio.run(manifest())
    pk = [p for p in m["packages"] if p["shelf"] == a.shelf and int(p["level"]) in levels and p.get("ok", True)]
    tally, rows = Counter(), []
    for p in pk:
        lv, y = int(p["level"]), p["settled_mm"][1]
        near = lambda e: e["evidence"].get("level") == lv and abs(e["evidence"]["position_mm"][1] - y) <= a.tol  # noqa: E731
        got = [e for e in notes if near(e)]
        if got:
            who = {e["evidence"]["recipient"] for e in got}
            ok = who == {p["label"]["recipient_id"]}
            tally["correct" if ok else "WRONG"] += 1
            tally["duplicate"] += len(got) > 1
            rows.append((p["slot"], lv, "correct" if ok else f"WRONG {who}"))
        elif any(e["evidence"].get("level") == lv and "position_mm" in e["evidence"] and near(e) for e in known):
            tally["already_notified"] += 1
            rows.append((p["slot"], lv, "already notified (recognised)"))
        elif any(near(e) for e in escs):
            r = next(e for e in escs if near(e))["evidence"]["reason"]
            tally[f"escalated_{r}"] += 1
            rows.append((p["slot"], lv, f"escalated {r}"))
        else:
            tally["missed"] += 1
            rows.append((p["slot"], lv, "missed"))
    for r in rows:
        print(*r)
    print("SCORE", dict(tally), f"of {len(pk)} packages")


if __name__ == "__main__":
    main()
