"""End-to-end trials: fresh random shelves, one sweep each, scored against the manifest.

Each trial: reset the mailroom (forget every package), restock the shelf from a seed,
run one sweep through the mailroom service exactly as the web app does, then score its
events (score_mailroom.score). The manifest is used for scoring only.

    PKGSHELF_SECRETS=secrets/cloud.json .venv/bin/python probes/mailroom_trials.py \\
        [--trials tidy:11:8:3,4,5 clutter:13:8:3,4 ...] [--out .scratch/mailroom/trials.jsonl]

A trial is layout:seed:count:levels[:key=value...] (masses=random, turn_p=0.3, away_p=0.3,
kinds=carton+mailer). The default set mixes tidy and clutter layouts.
"""

import argparse
import asyncio
import json
import sys
import time
from pathlib import Path
from typing import Optional

from viam.services.generic import Generic

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
from score_mailroom import score  # noqa: E402
from viam_client import connect  # noqa: E402

DEFAULT = ["tidy:21:8:3,4,5", "clutter:22:8:3,4", "tidy:23:10:3,4,5", "clutter:24:10:3,4,5",
           "tidy:25:8:3,4", "clutter:26:12:3,4,5"]


# The sweep runs in package-buddy (viam:package-buddy, commands prefixed sweep_) since the
# switch-over; --service mailroom --prefix "" drives the simulator's own mailroom service.
SERVICE, PREFIX = "package-buddy-main", "sweep_"


class Cell:
    """A connection that reconnects: WebRTC to the VM drops now and then, and the sweep runs
    on the machine regardless, so a dropped poll just reconnects and resumes from `since`."""

    def __init__(self):
        self.robot = None

    async def call(self, name: str, cmd: dict, tries: int = 5) -> dict:
        for k in range(tries):
            try:
                if self.robot is None:
                    self.robot = await connect()
                return await Generic.from_robot(self.robot, name).do_command(cmd)
            except Exception as e:  # noqa: BLE001
                print(f"  ({name} {cmd.get('command')}: {type(e).__name__}; reconnecting)", flush=True)
                try:
                    await self.robot.close()
                except Exception:  # noqa: BLE001
                    pass
                self.robot = None
                await asyncio.sleep(5 * (k + 1))
        raise RuntimeError(f"{name} {cmd.get('command')} failed {tries} times")

    async def close(self):
        if self.robot is not None:
            await self.robot.close()


async def trial(cell: "Cell", layout: str, seed: int, count: int, levels, log: Path,
                extra: Optional[dict] = None) -> dict:
    class _R:
        def __init__(self, name):
            self.name = name

        async def do_command(self, cmd):
            if self.name == SERVICE:
                cmd = {**cmd, "command": PREFIX + cmd["command"]}
            return await cell.call(self.name, cmd)
    mr, st = _R(SERVICE), _R("stocker")
    r = await mr.do_command({"command": "reset", "client_id": "trials"})
    assert r.get("ok"), r
    res = await st.do_command({"command": "restock", "seed": seed, "count": count,
                               "layout": layout, "levels": levels, **(extra or {})})
    placed = sum(1 for p in res["packages"] if p.get("ok", True))
    since = int((await mr.do_command({"command": "poll", "since": -1}))["event_seq"])
    r = await mr.do_command({"command": "start", "levels": levels, "client_id": "trials"})
    assert r.get("ok"), r
    t0, events = time.time(), []
    while True:
        p = await mr.do_command({"command": "poll", "since": since})
        for e in p["events"]:
            events.append(e)
            since = int(e["seq"]) + 1
        if p["state"] in ("idle", "error") and not p["events"]:
            break
        if time.time() - t0 > 3600:
            await mr.do_command({"command": "stop", "client_id": "trials"})
            break
        await asyncio.sleep(1.0)
    dt = time.time() - t0
    with log.open("w") as f:
        for e in events:
            f.write(json.dumps(e) + "\n")
    m = await st.do_command({"command": "manifest"})
    log.with_suffix(".manifest.json").write_text(json.dumps(m))
    tally, rows = score(events, m, "shelf-a", set(levels))
    return {"layout": layout, "seed": seed, "count": count, "levels": levels, "placed": placed,
            "result": p["result"], "error": p.get("last_error"), "seconds": round(dt),
            "stats": p.get("stats"), "tally": dict(tally), "rows": rows, "events": str(log)}


async def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--trials", nargs="*", default=DEFAULT)
    ap.add_argument("--out", default=str(HERE.parent / ".scratch" / "mailroom" / f"trials-{time.strftime('%Y%m%d-%H%M%S')}.jsonl"))
    ap.add_argument("--service", default=SERVICE)
    ap.add_argument("--prefix", default=PREFIX)
    a = ap.parse_args()
    globals().update(SERVICE=a.service, PREFIX=a.prefix)
    out = Path(a.out)
    out.parent.mkdir(parents=True, exist_ok=True)
    robot = Cell()
    try:
        for t in a.trials:
            layout, seed, count, levels, *kv = t.split(":")
            lv = [int(x) for x in levels.split(",")]
            extra = {}
            for item in kv:              # masses=random, turn_p=0.3, away_p=0.3, kinds=carton+mailer
                k, v = item.split("=")
                extra[k] = v.split("+") if k == "kinds" else (float(v) if k.endswith("_p") else v)
            log = out.with_name(f"{out.stem}-{layout}-{seed}.events.jsonl")
            r = await trial(robot, layout, int(seed), int(count), lv, log, extra)
            r["extra"] = extra
            with out.open("a") as f:
                f.write(json.dumps(r) + "\n")
            print(f"{layout:7} seed {seed} levels {levels}: {r['tally']} in {r['seconds']} s "
                  f"({r['result']}{' ' + r['error'] if r['error'] else ''})", flush=True)
            for row in r["rows"]:
                print("   ", *row, flush=True)
    finally:
        await robot.close()
    print("results:", out)


if __name__ == "__main__":
    asyncio.run(main())
