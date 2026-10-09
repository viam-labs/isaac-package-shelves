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


def facing(p) -> str:
    """Where the package's shipping label faces (manifest; scoring only): front (toward the
    arm), top, back, side, or none."""
    sys.path.insert(0, str(HERE.parent))
    from mailroom.ground_truth import label_of
    lab = label_of(p)
    if lab is None:
        return "none"
    nx, ny, nz = lab["normal"]
    if nz > 0.7:
        return "top"
    if nz < -0.7:
        return "down"
    if nx < -0.5:
        return "front"
    if nx > 0.5:
        return "back"
    return "side"


def where(p):
    """A package's reference point: its shipping label's centre, else its settled centre."""
    sys.path.insert(0, str(HERE.parent))
    from mailroom.ground_truth import label_of
    lab = label_of(p)
    return lab["centre"] if lab else p["settled_mm"]


def score(events, m, shelf: str, levels, tol: float = 250.0):
    """(tally, rows) for one run's events against the manifest `m`. Each notice, escalation
    and recognition is matched to at most one package: the nearest on its level (3D, to the
    label centre or the package centre, whichever is nearer), within `tol` mm, nearest pairs first. Clutter puts packages a hand apart,
    so a radius match alone credits one report to several packages. `extra` counts reports
    matched to no package (a phantom, or one package reported twice)."""
    import math
    reps = [e for e in events if e["ok"] and "position_mm" in (e.get("evidence") or {})
            and e["leaf"] in ("Notify", "Escalate", "IsKnown", "AlreadyNotified")]
    pk = [p for p in m["packages"] if p["shelf"] == shelf and int(p["level"]) in levels and p.get("ok", True)]
    # a report without a label (not visible) is placed on the package's visible face, which
    # may be far from a label on its back: measure to the nearer of label and package centre
    pairs = sorted((min(math.dist(where(p), e["evidence"]["position_mm"]),
                        math.dist(p["settled_mm"], e["evidence"]["position_mm"])), i, j)
                   for i, p in enumerate(pk) for j, e in enumerate(reps)
                   if int(e["evidence"].get("level", -1)) == int(p["level"]))
    got = {i: [] for i in range(len(pk))}
    taken = set()
    for d, i, j in pairs:
        if d > tol or j in taken:
            continue
        # a package takes every notice near it (to count duplicates) but one escalation
        if got[i] and reps[j]["leaf"] != "Notify":
            continue
        got[i].append(reps[j])
        taken.add(j)
    tally, rows = Counter(), []
    for i, p in enumerate(pk):
        lv, kind = int(p["level"]), p.get("kind") or p.get("name", "").split("_")[0]
        es = got[i]
        notes = [e for e in es if e["leaf"] == "Notify"]
        face = facing(p)
        if notes:
            who = {e["evidence"]["recipient"] for e in notes}
            ok = who == {p["label"]["recipient_id"]}
            tally["correct" if ok else "WRONG"] += 1
            tally["duplicate"] += len(notes) > 1
            rows.append((p.get("slot"), lv, kind, "correct" if ok else f"WRONG {who}"))
        elif any(e["leaf"] in ("IsKnown", "AlreadyNotified") for e in es):
            tally["already_notified"] += 1
            rows.append((p.get("slot"), lv, kind, "already notified (recognised)"))
        elif es:
            why = es[0]["evidence"]["reason"]
            tally[f"escalated_{why}"] += 1
            if why == "not_visible" and face in ("front", "top"):
                tally["not_visible_but_label_" + face] += 1     # a detector miss, or covered
            rows.append((p.get("slot"), lv, kind, f"escalated {why}", f"label faces {face}"))
        else:
            tally["missed"] += 1
            rows.append((p.get("slot"), lv, kind, "missed", f"label faces {face}"))
    tally["extra"] = sum(1 for j, e in enumerate(reps) if j not in taken and e["leaf"] in ("Notify", "Escalate"))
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
