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
import subprocess  # noqa: E402

from viam.components.camera import Camera  # noqa: E402
from viam_client import connect  # noqa: E402

FPS = 10


class Recorder:
    """Polls each camera as fast as it answers; frames keep their capture time."""

    def __init__(self, robot, names, out_dir):
        self.cams = {n: Camera.from_robot(robot, n) for n in names}
        self.dir, self.frames, self.running = out_dir, {n: [] for n in names}, True

    async def _one(self, name):
        n = 0
        while self.running:
            try:
                imgs, _ = await self.cams[name].get_images()
            except Exception:  # noqa: BLE001
                await asyncio.sleep(0.2)
                continue
            p = self.dir / f"{name}-{n:05d}.jpg"
            p.write_bytes(imgs[0].data)
            self.frames[name].append((time.monotonic(), p))
            n += 1
            await asyncio.sleep(0.05)

    async def run(self):
        await asyncio.gather(*(self._one(n) for n in self.cams))


def encode(frames, out_mp4, fps=FPS):
    """Constant-rate video of the frames as captured (each held until the next one)."""
    if not frames:
        return
    t0, t1 = frames[0][0], frames[-1][0]
    proc = subprocess.Popen(["ffmpeg", "-y", "-loglevel", "error", "-f", "image2pipe", "-framerate", str(fps),
                             "-i", "-", "-vf", "scale=trunc(iw/2)*2:trunc(ih/2)*2", "-c:v", "libx264",
                             "-pix_fmt", "yuv420p", "-crf", "20", "-movflags", "+faststart", str(out_mp4)],
                            stdin=subprocess.PIPE)
    i = 0
    for k in range(int((t1 - t0) * fps) + 1):
        t = t0 + k / fps
        while i + 1 < len(frames) and frames[i + 1][0] <= t:
            i += 1
        proc.stdin.write(frames[i][1].read_bytes())
    proc.stdin.close()
    proc.wait()


async def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--seed", type=int, default=1)
    ap.add_argument("--count", type=int, default=8)
    ap.add_argument("--levels", default="3,4")
    ap.add_argument("--layout", default="clutter")
    ap.add_argument("--kinds", default="")
    ap.add_argument("--wear", type=float, default=1.0)
    ap.add_argument("--cameras", default="photo-hero,mailroom-view,inspect-cam,wrist-cam")
    ap.add_argument("--masses", default="", help="pool | random")
    ap.add_argument("--turn-p", type=float, default=None, help="share of cartons with the label to a side")
    ap.add_argument("--away-p", type=float, default=0.0, help="share of cartons with the label to the back")
    ap.add_argument("--out", default="")
    a = ap.parse_args()
    stamp = time.strftime("%Y%m%d-%H%M%S")
    out = Path(a.out or HERE.parent / ".scratch" / "video" / f"mailroom-{stamp}")
    frames_dir = out.parent / f"frames-{stamp}"
    frames_dir.mkdir(parents=True, exist_ok=True)
    robot = await connect()
    rec = Recorder(robot, a.cameras.split(","), frames_dir)
    task = None
    log = []
    try:
        mr, stocker = Generic.from_robot(robot, "mailroom"), Generic.from_robot(robot, "stocker")
        await stocker.do_command({"command": "clear"})
        await mr.do_command({"command": "reset", "client_id": "video"})     # a fresh registry
        task = asyncio.create_task(rec.run())
        await asyncio.sleep(2)
        res = await stocker.do_command({"command": "restock", "seed": a.seed, "count": a.count,
                                        "shelves": ["shelf-a"], "wear": a.wear, "layout": a.layout,
                                        "levels": [int(x) for x in a.levels.split(",")],
                                        "kinds": [k for k in a.kinds.split(",") if k],
                                        **({"masses": a.masses} if a.masses else {}),
                                        **({"turn_p": a.turn_p} if a.turn_p is not None else {}),
                                        **({"away_p": a.away_p} if a.away_p else {})})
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
            if p["state"] in ("idle", "error") and not p["events"]:
                break
            await asyncio.sleep(0.5)
        posts = (await mr.do_command({"command": "posts", "since": posts0}))["posts"]
        await asyncio.sleep(4)
        for x in posts:
            print("POST", x.replace("\n", " | "))
    finally:
        rec.running = False
        if task:
            await task
        await robot.close()
    Path(f"{out}.events.jsonl").write_text("".join(json.dumps(e) + "\n" for e in log))
    for name, frames in rec.frames.items():
        encode(frames, Path(f"{out}-{name}.mp4"))
        print("video:", f"{out}-{name}.mp4", f"{len(frames)} frames")
    shutil.rmtree(frames_dir)


if __name__ == "__main__":
    asyncio.run(main())
