"""P5 (docs/hallway-monitor-plan.md): score hall_watch as it ran live on the machine. Its ledger
events (source "monitor") are read from package-buddy-main and matched to recorded people
logs with the replay's rules (probes/watch_replay.py).

    PKGSHELF_SECRETS=secrets/cloud.json .venv/bin/python probes/watch_live_score.py \
        .scratch/hall/rec/live-1 [.scratch/hall/rec/live-2 ...] [--blind shelf-a:1,shelf-a:2]
"""
import argparse
import asyncio
import json
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
from viam.services.generic import Generic  # noqa: E402
from viam_client import connect  # noqa: E402

import watch_replay as W  # noqa: E402

KIND = {"appeared": "added", "removed": "removed", "gone": "removed", "missing": "removed", "moved": "moved"}


async def ledger_events(n: int):
    robot = await connect()
    try:
        s = Generic.from_robot(robot, "package-buddy-main")
        r = await s.do_command({"command": "ledger", "n": n})
        hw = await s.do_command({"command": "hall_watch"})
        return r.get("recent", []), hw
    finally:
        await robot.close()


def to_dets(evs):
    out = []
    for e in evs:
        if e.get("source") != "monitor" or e.get("event") not in KIND or e.get("y_mm") is None:
            continue
        d = {"kind": KIND[e["event"]], "t": float(e.get("seen_s") or e["at_ms"] / 1000.0),
             "unit": e.get("shelf"), "level": int(e.get("level", 0)), "y": float(e["y_mm"]),
             "y0": float(e["y_mm"]), "y1": float(e["y_mm"]), "key": e.get("key")}
        if d["kind"] == "moved":
            if e.get("from_shelf") is None:
                continue
            d["src"] = {"unit": e["from_shelf"], "level": int(e["from_level"]),
                        "y0": float(e["from_y_mm"]), "y1": float(e["from_y_mm"])}
        out.append(d)
    return out


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("recs", nargs="+")
    ap.add_argument("--blind", default="shelf-a:1,shelf-a:2")
    ap.add_argument("-n", type=int, default=5000)
    ap.add_argument("-v", action="store_true")
    a = ap.parse_args()
    blind = {(x.split(":")[0], int(x.split(":")[1])) for x in a.blind.split(",") if x}
    evs, hw = asyncio.run(ledger_events(a.n))
    dets = to_dets(evs)
    print(f"{len(dets)} monitor events in the ledger; hall_watch: captures {hw.get('captures')}, "
          f"calibration {json.dumps(hw.get('calibration'))[:400]}")
    tot = {"actions": 0, "adds": 0, "adds_found": 0, "removes": 0, "removes_found": 0, "moves": 0,
           "moves_as_moves": 0, "wrong": 0, "false": 0, "unscored": 0}
    starts = sorted(json.loads((Path(r) / "frames.jsonl").read_text().splitlines()[0])["wall_ms"] / 1000.0 for r in a.recs)
    for rp in a.recs:
        rec = Path(rp)
        events = json.loads((rec / "events.json").read_text())
        rounds = [json.loads(x) for x in (rec / "frames.jsonl").read_text().splitlines() if x.strip()]
        t0, t1 = rounds[0]["wall_ms"] / 1000.0, rounds[-1]["wall_ms"] / 1000.0
        # from armed to a minute after the last action: the reset that clears the shelves
        # before each recording isn't in the people log
        armed = t0 + 30.0
        last = max(e["wall_ms"] for e in events) / 1000.0 if events else t1
        nxt = min([x for x in starts if x > t0 + 1.0], default=float("inf"))   # the next recording's reset
        mine = [d for d in dets if armed <= d["t"] <= min(last + 60.0, nxt - 5.0)]
        s = W.score(events, mine, blind, armed_t=armed)
        print(f"{rec.name}: {s['actions']} actions; adds {s['adds_found']}/{s['adds']}, removes "
              f"{s['removes_found']}/{s['removes']}, moves {s['moves_as_moves']}/{s['moves']}, "
              f"wrong {len(s['wrong_transfers'])}, false {len(s['false'])}, unscored {len(s['unscored'])}")
        if a.v:
            for m in s["missed"]:
                print("   missed", m)
            for f in s["false"]:
                print("   false", {k: f[k] for k in ("kind", "t", "unit", "level", "y")})
        for k, v in (("actions", s["actions"]), ("adds", s["adds"]), ("adds_found", s["adds_found"]),
                     ("removes", s["removes"]), ("removes_found", s["removes_found"]), ("moves", s["moves"]),
                     ("moves_as_moves", s["moves_as_moves"]), ("wrong", len(s["wrong_transfers"])),
                     ("false", len(s["false"])), ("unscored", len(s["unscored"]))):
            tot[k] += v
    ar = (tot["adds_found"] + tot["removes_found"]) / max(1, tot["adds"] + tot["removes"])
    print(f"LIVE TOTAL {tot['actions']} actions: add/remove recall {ar:.1%}, moves {tot['moves_as_moves']}/{tot['moves']}, "
          f"wrong {tot['wrong']}, false {tot['false']} ({100 * tot['false'] / max(1, tot['actions']):.1f} per 100), "
          f"unscored {tot['unscored']}")


if __name__ == "__main__":
    main()
