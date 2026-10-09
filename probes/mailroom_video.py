"""Video of one full mailroom cycle: restock, then the mailroom service sweeps, reads every
label and posts each notice (Slack dry run), all through Viam.

The sweep runs only through the mailroom service's DoCommand, as the web app drives it;
the stocker sets the scene (test setup). Frames come from a presentation camera with the
wrist camera inset (probes/demo_video.py's recorder and compositor); the caption is the
running leaf and package, and the latest notice.

    PKGSHELF_SECRETS=secrets/cloud.json .venv/bin/python probes/mailroom_video.py \\
        [--seed 1] [--count 4] [--levels 3,4] [--kinds carton] [--main photo-hero]
"""

import argparse
import asyncio
import json
import shutil
import sys
import time
from pathlib import Path

from viam.services.generic import Generic

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
from demo_video import Recorder, compose  # noqa: E402
from viam_client import connect  # noqa: E402


async def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--seed", type=int, default=1)
    ap.add_argument("--count", type=int, default=4)
    ap.add_argument("--levels", default="3,4")
    ap.add_argument("--kinds", default="carton")
    ap.add_argument("--wear", type=float, default=1.0)
    ap.add_argument("--main", default="photo-hero")
    ap.add_argument("--out", default="")
    a = ap.parse_args()
    stamp = time.strftime("%Y%m%d-%H%M%S")
    out = Path(a.out or HERE.parent / ".scratch" / "video" / f"mailroom-{stamp}.mp4")
    frames_dir = out.parent / f"frames-{stamp}"
    frames_dir.mkdir(parents=True, exist_ok=True)
    robot = await connect()
    rec = Recorder(robot, a.main, "wrist-cam", frames_dir)
    task = None
    log = []
    try:
        mr, stocker = Generic.from_robot(robot, "mailroom"), Generic.from_robot(robot, "stocker")
        await stocker.do_command({"command": "clear"})
        task = asyncio.create_task(rec.run())
        rec.caption = ("Mailroom cell: Isaac Sim, driven through Viam",
                       "xArm6 + AS1200 vacuum gripper + RealSense D455 on the wrist")
        await asyncio.sleep(3)
        rec.caption = (f"Restocking: {a.count} packages", "each with a freshly generated, worn shipping label")
        res = await stocker.do_command({"command": "restock", "seed": a.seed, "count": a.count,
                                        "shelves": ["shelf-a"], "wear": a.wear,
                                        "levels": [int(x) for x in a.levels.split(",")],
                                        "kinds": a.kinds.split(","), "sideways": False})
        print("restocked", res["restock_id"], [(p["slot"], int(p["level"])) for p in res["packages"]])
        posts0 = int((await mr.do_command({"command": "posts", "since": 0}))["count"])
        since = int((await mr.do_command({"command": "poll", "since": -1}))["event_seq"])
        r = await mr.do_command({"command": "start", "client_id": "video"})
        print("start", r)
        last_post, t0 = "", time.time()
        while True:
            p = await mr.do_command({"command": "poll", "since": since})
            for e in p["events"]:
                since = int(e["seq"]) + 1
                log.append(e)
                if e["leaf"] != "control":
                    print(f"{time.time() - t0:6.1f}s {e['leaf']:18} {'ok' if e['ok'] else e['reason']:16} {e.get('candidate') or ''}")
            posts = await mr.do_command({"command": "posts", "since": posts0})
            if posts["posts"]:
                last_post = posts["posts"][-1].split("\n")[0].replace(":package:", "").replace("*", "").strip()
            cur = p.get("current") or {}
            gt = " [ground-truth perception]" if p.get("ground_truth") else ""
            line1 = f"{cur.get('leaf') or p['state']}" + (f"  {cur['candidate']}" if cur.get("candidate") else "") + gt
            rec.caption = (line1, last_post or "next: " + " -> ".join((p.get("next_ok") or [])[:3]))
            if p["state"] in ("idle", "error") and not p["events"]:
                break
            await asyncio.sleep(0.5)
        posts = (await mr.do_command({"command": "posts", "since": posts0}))["posts"]
        rec.caption = ("Sweep done: Slack notices (dry run)", " | ".join(x.split("\n")[0].replace(":package:", "").replace("*", "").strip()
                                                                     for x in posts if x.startswith(":package:"))[:120])
        await asyncio.sleep(4)
        for x in posts:
            print("POST", x.replace("\n", " | "))
    finally:
        rec.running = False
        if task:
            await task
        await robot.close()
    (out.with_suffix(".events.jsonl")).write_text("".join(json.dumps(e) + "\n" for e in log))
    compose(rec.frames, out)
    shutil.rmtree(frames_dir)
    print("video:", out, f"{len(rec.frames)} frames")


if __name__ == "__main__":
    asyncio.run(main())
