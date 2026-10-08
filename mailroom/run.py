"""Run mailroom sweeps.

    .venv/bin/python -m mailroom.run --fake                        # synthetic shelf, prints posts
    PKGSHELF_SECRETS=secrets/cloud.json .venv/bin/python -m mailroom.run --live \\
        [--levels 3,4,5] [--labels-vision NAME] [--packages-vision NAME] [--slack] [--sweeps 1]

Live posts go to stdout unless --slack (then to the private sim channel). The registry
(what has been notified) persists in --registry; every leaf transition is logged to --log
as JSONL for scoring (probes/score_mailroom.py).
"""

from __future__ import annotations

import argparse
import asyncio
import time
from pathlib import Path

from . import recipient
from .registry import Registry
from .tree import Config, Context, sweep

REPO = Path(__file__).resolve().parent.parent


async def live(a) -> None:
    from . import viam_io as io
    robot = await io.connect()
    try:
        dks = await io.decks(robot, a.shelf)
        levels = {int(x) for x in a.levels.split(",")} if a.levels else None
        vps = io.viewpoints(dks, levels)
        mover = io.Mover(robot)
        ctx = Context(mover=mover, camera=io.Camera(robot, mover),
                      perception=io.Perception(robot, dks, a.labels_vision, a.packages_vision),
                      reader=io.Reader(), gripper=io.Gripper(robot),
                      notifier=io.SlackNotifier() if a.slack else io.PrintNotifier(),
                      registry=Registry(Path(a.registry)), people=recipient.load_roster(),
                      viewpoints=vps, config=Config(standoff_mm=a.standoff), log_path=Path(a.log))
        print(f"{len(dks)} decks, {len(vps)} viewpoints on levels {sorted({v.level for v in vps})}")
        for i in range(a.sweeps):
            st = await sweep(ctx)
            print(f"sweep {i + 1}: {st.name} {dict(ctx.stats)}")
    finally:
        await robot.close()


async def fake(a) -> None:
    from . import fakes
    P = fakes.FakePackage
    z = {3: 900.0, 4: 1310.0, 5: 1720.0}
    w = fakes.FakeWorld([P("a", "shelf-a", 3, -200, z[3], "Alex Moreno", "ENG-2 / 214", "SL1"),
                         P("b", "shelf-a", 4, 100, z[4], "Wei Zhang", "ENG-1 / 105", "SL2", read="garbled"),
                         P("c", "shelf-a", 5, 0, z[5], "Jo Smith", "FIN-1 / 118", "SL3", label_visible=False)])
    ctx = Context(**fakes.ports(w), registry=Registry(Path(a.registry)), people=recipient.load_roster(),
                  viewpoints=w.viewpoints("shelf-a", (3, 4, 5), (-250.0, 250.0), z.get),
                  log_path=Path(a.log))
    for i in range(a.sweeps):
        st = await sweep(ctx, tick_s=0)
        print(f"sweep {i + 1}: {st.name} {dict(ctx.stats)}")
    for p in w.posts:
        print("[slack]", p.replace("\n", " | "))


def main() -> None:
    ap = argparse.ArgumentParser()
    mode = ap.add_mutually_exclusive_group(required=True)
    mode.add_argument("--fake", action="store_true")
    mode.add_argument("--live", action="store_true")
    ap.add_argument("--shelf", default="shelf-a")
    ap.add_argument("--levels", default="3,4,5")
    ap.add_argument("--labels-vision", default="")
    ap.add_argument("--packages-vision", default="")
    ap.add_argument("--standoff", type=float, default=150.0)
    ap.add_argument("--slack", action="store_true")
    ap.add_argument("--sweeps", type=int, default=1)
    stamp = time.strftime("%Y%m%d-%H%M%S")
    ap.add_argument("--registry", default=str(REPO / ".scratch" / "mailroom" / "registry.json"))
    ap.add_argument("--log", default=str(REPO / ".scratch" / "mailroom" / f"events-{stamp}.jsonl"))
    a = ap.parse_args()
    if a.fake and a.registry.endswith("mailroom/registry.json"):
        a.registry = str(REPO / ".scratch" / "mailroom" / f"fake-registry-{stamp}.json")
    asyncio.run(live(a) if a.live else fake(a))


if __name__ == "__main__":
    main()
