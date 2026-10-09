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


def score(events, m, shelf: str, levels, tol: float = 150.0):
    """(tally, rows) for one run's events against the manifest `m`. `extra` counts notices
    and escalations at no package (phantoms, or one package reported twice)."""
    notes = [e for e in events if e["leaf"] == "Notify" and e["ok"]]
    known = [e for e in events if e["leaf"] in ("IsKnown", "AlreadyNotified") and e["ok"]]
    escs = [e for e in events if e["leaf"] == "Escalate" and e["ok"]]
    pk = [p for p in m["packages"] if p["shelf"] == shelf and int(p["level"]) in levels and p.get("ok", True)]
    tally, rows, used = Counter(), [], set()
    for p in pk:
        lv, y = int(p["level"]), p["settled_mm"][1]
        near = lambda e: e["evidence"].get("level") == lv and abs(e["evidence"]["position_mm"][1] - y) <= tol  # noqa: E731
        got = [e for e in notes if near(e)]
        kind = p.get("kind") or p.get("name", "").split("_")[0]
        if got:
            who = {e["evidence"]["recipient"] for e in got}
            ok = who == {p["label"]["recipient_id"]}
            tally["correct" if ok else "WRONG"] += 1
            tally["duplicate"] += len(got) > 1
            used.update(id(e) for e in got)
            rows.append((p.get("slot"), lv, kind, "correct" if ok else f"WRONG {who}"))
        elif any(e["evidence"].get("level") == lv and "position_mm" in e["evidence"] and near(e) for e in known):
            tally["already_notified"] += 1
            rows.append((p.get("slot"), lv, kind, "already notified (recognised)"))
        elif any(near(e) for e in escs):
            e = next(e for e in escs if near(e))
            used.add(id(e))
            tally[f"escalated_{e['evidence']['reason']}"] += 1
            rows.append((p.get("slot"), lv, kind, f"escalated {e['evidence']['reason']}"))
        else:
            tally["missed"] += 1
            rows.append((p.get("slot"), lv, kind, "missed"))
    tally["extra"] = sum(1 for e in notes + escs if id(e) not in used
                         and not any(e["evidence"].get("level") == int(p["level"])
                                     and abs(e["evidence"]["position_mm"][1] - p["settled_mm"][1]) <= tol for p in pk))
    tally["packages"] = len(pk)
    return tally, rows


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--events", required=True)
    ap.add_argument("--shelf", default="shelf-a")
    ap.add_argument("--levels", default="3,4,5")
    ap.add_argument("--tol", type=float, default=150.0)
    a = ap.parse_args()
    levels = {int(x) for x in a.levels.split(",")}
    events = [json.loads(l) for l in Path(a.events).read_text().splitlines()]
    tally, rows = score(events, asyncio.run(manifest()), a.shelf, levels, a.tol)
    for r in rows:
        print(*r)
    print("SCORE", dict(tally))


if __name__ == "__main__":
    main()
