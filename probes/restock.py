"""Restock the running cell from a seed and print the manifest summary.

    .venv/bin/python probes/restock.py --seed 3 [--count 12] [--snap tag]
"""

import argparse
import asyncio
import json
import sys
from pathlib import Path

from viam.components.generic import Generic

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
sys.path.insert(0, str(HERE.parent / "packages"))
import stocker  # noqa: E402
from viam_client import connect  # noqa: E402


async def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--seed", type=int, default=1)
    ap.add_argument("--count", type=int, default=12)
    ap.add_argument("--snap", default="")
    a = ap.parse_args()
    robot = await connect()
    try:
        world = Generic.from_robot(robot, "sim-world")
        res = await stocker.restock(world.do_command, a.seed, a.count)
    finally:
        await robot.close()
    for m in res["packages"]:
        print(f"{m['slot']:12s} {m['shelf']} L{m['level']} {m['label']['recipient']:20s} "
              f"xy_err={m['xy_err_mm']} z_err={m['z_err_mm']} tilt={m['tilt_deg']} ok={m['ok']}")
    print("place_report", json.dumps(res.get("place_report"))[:800])
    print(f"restock {res['restock_id']}: {res['count']} packages, all_ok={res['all_ok']}")
    if a.snap:
        import subprocess
        subprocess.run([sys.executable, str(HERE / "snap.py"), "--tag", a.snap,
                        "--cams", "overview-cam"], check=False)


if __name__ == "__main__":
    asyncio.run(main())
