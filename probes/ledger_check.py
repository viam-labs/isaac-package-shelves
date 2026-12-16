"""The package ledger on the running cell: the queue's state (package-buddy-main's `ledger`
DoCommand) and the `package-ledger` sensor as a non-data-manager caller (it must consume
nothing). Repeat with --watch to see events go from queued to synced.

    PKGSHELF_SECRETS=secrets/cloud.json .venv/bin/python probes/ledger_check.py [--watch 300]
"""
from __future__ import annotations

import argparse
import asyncio
import json
import sys
import time
from pathlib import Path

from viam.components.sensor import Sensor
from viam.services.generic import Generic

sys.path.insert(0, str(Path(__file__).resolve().parent))
from viam_client import connect  # noqa: E402


async def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--watch", type=float, default=0, help="seconds to keep sampling the queue")
    ap.add_argument("--every", type=float, default=10)
    ap.add_argument("--recent", type=int, default=50)
    ap.add_argument("--out", default="", help="write the recent events here as JSON lines")
    a = ap.parse_args()
    robot = await connect()
    try:
        svc = Generic.from_robot(robot, "package-buddy-main")
        sensor = Sensor.from_robot(robot, "package-ledger")
        t0 = time.time()
        while True:
            st = await svc.do_command({"command": "ledger", "n": a.recent})
            rd = await sensor.get_readings()
            print(f"{time.time() - t0:6.0f}s  queue={ {k: st.get(k) for k in ('queued', 'awaiting_sync', 'last_seq', 'committed_seq')} }"
                  f"  sensor={dict(rd)}", flush=True)
            if time.time() - t0 >= a.watch:
                break
            await asyncio.sleep(a.every)
        recent = st.get("recent") or []
        for ev in recent[-a.recent:]:
            print(json.dumps(ev))
        if a.out:
            Path(a.out).write_text("".join(json.dumps(e) + "\n" for e in recent))
    finally:
        await robot.close()


if __name__ == "__main__":
    asyncio.run(main())
