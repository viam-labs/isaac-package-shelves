"""Record a demo of the running cell: restock, scan labels, pick a carton - all through Viam.

A capture task polls a presentation camera (main view) and the wrist camera as fast as
the sim renders, timestamping each pair with the caption of the step in progress. The
demo runs alongside it through the normal Viam APIs (stocker service, motion service,
gripper). Afterwards the frames are resampled to a constant frame rate, composited
(wrist camera inset, caption bar) and encoded with ffmpeg.

    PKGSHELF_SECRETS=secrets/cloud.json .venv/bin/python probes/demo_video.py \
        [--main photo-hero] [--seed 21] [--out .scratch/video/demo.mp4]
"""

import argparse
import asyncio
import io
import json
import math
import shutil
import subprocess
import sys
import time
from pathlib import Path

import zxingcpp
from PIL import Image, ImageDraw, ImageFont
from viam.components.arm import Arm
from viam.components.camera import Camera
from viam.components.generic import Generic as GenericComponent
from viam.components.gripper import Gripper
from viam.proto.common import (Geometry, GeometriesInFrame, Pose, PoseInFrame,
                               RectangularPrism, Vector3, WorldState)
from viam.proto.component.arm import JointPositions
from viam.services.generic import Generic as GenericService
from viam.services.motion import MotionClient

HERE = Path(__file__).resolve().parent
REPO = HERE.parent
sys.path.insert(0, str(HERE))
sys.path.insert(0, str(REPO / "packages"))
import stocker  # noqa: E402
from label_read import CAM_THETA, label_centre_and_normal  # noqa: E402
from viam_client import connect  # noqa: E402

FONT = REPO / "packages" / "fonts" / "LiberationSans-Bold.ttf"
FONT_R = REPO / "packages" / "fonts" / "LiberationSans-Regular.ttf"
HOME = [0, -60, -60, 0, 120, 0]
FPS = 15


class Recorder:
    def __init__(self, robot, main, wrist, out_dir):
        self.main = Camera.from_robot(robot, main)
        self.wrist = Camera.from_robot(robot, wrist)
        self.dir = out_dir
        self.caption = ("", "")
        self.frames = []
        self.running = True

    async def run(self):
        n = 0
        while self.running:
            t = time.monotonic()
            try:
                (m, _), (w, _) = await asyncio.gather(self.main.get_images(), self.wrist.get_images())
            except Exception:  # noqa: BLE001
                await asyncio.sleep(0.2)
                continue
            mp, wp = self.dir / f"m{n:05d}.jpg", self.dir / f"w{n:05d}.jpg"
            mp.write_bytes(m[0].data)
            wp.write_bytes(w[0].data)
            self.frames.append((t, mp, wp, self.caption))
            n += 1


def world_state_of(boxes):
    return WorldState(obstacles=[GeometriesInFrame(reference_frame="world", geometries=[
        Geometry(center=Pose(x=b["center_mm"][0], y=b["center_mm"][1], z=b["center_mm"][2],
                             o_x=0, o_y=0, o_z=1, theta=b["yaw_deg"]),
                 box=RectangularPrism(dims_mm=Vector3(x=b["dims_mm"][0], y=b["dims_mm"][1], z=b["dims_mm"][2])),
                 label=b["label"]) for b in boxes])])


def decode(jpeg):
    img = Image.open(io.BytesIO(jpeg)).convert("L")
    found = set()
    for im in (img, img.resize((img.width * 2, img.height * 2), Image.BICUBIC)):
        found |= {r.text for r in zxingcpp.read_barcodes(im) if r.format.name == "DataMatrix"}
    return found


async def demo(robot, rec, seed):
    motion = MotionClient.from_robot(robot, "motion")
    arm = Arm.from_robot(robot, "arm")
    grip = Gripper.from_robot(robot, "gripper")
    stock = GenericService.from_robot(robot, "stocker")
    world = GenericComponent.from_robot(robot, "sim-world")
    wrist = Camera.from_robot(robot, "wrist-cam")
    pool = {s["name"]: s for s in stocker.load_pool()}

    rec.caption = ("Isaac Sim mailroom cell, driven through Viam", "xArm6 + UFACTORY AS1200 vacuum gripper + RealSense D455")
    await arm.move_to_joint_positions(JointPositions(values=HOME))
    await asyncio.sleep(3)

    rec.caption = ("Clearing the shelves", "stocker.do_command({'command': 'clear'})")
    await stock.do_command({"command": "clear"})
    await asyncio.sleep(2.5)
    rec.caption = (f"Restocking: seed {seed}", "12 packages, each with a freshly generated shipping label")
    res = await stock.do_command({"command": "restock", "seed": seed, "count": 12})
    await asyncio.sleep(3)

    station = stocker.spec.load().station.shelf
    boxes = stocker.obstacle_boxes(res)
    ws = world_state_of(boxes)
    scanned = 0
    cands = [m for m in res["packages"] if m["shelf"] == station and m["ok"] and not m["sideways"]
             and pool[m["slot"]]["label_face"] == "-y" and m["level"] >= 3]
    for m in cands[:4]:
        c, n, _ = label_centre_and_normal(m, pool[m["slot"]])
        name = m["label"]["recipient"]
        rec.caption = (f"Scanning level {int(m['level'])}", "motion.move(wrist-cam) with the packages as WorldState obstacles")
        done = False
        for standoff in (300.0, 250.0):
            for tilt in (0.0, -25.0, 25.0):
                t = math.radians(tilt)
                v = [n[0] * math.cos(t), n[1] * math.cos(t), n[2] * math.cos(t) + math.sin(t)]
                k = math.sqrt(sum(x * x for x in v))
                v = [x / k for x in v]
                eye = [c[i] + v[i] * standoff for i in range(3)]
                try:
                    await motion.move(component_name="wrist-cam", world_state=ws, destination=PoseInFrame(
                        reference_frame="world", pose=Pose(x=eye[0], y=eye[1], z=eye[2], o_x=-v[0],
                                                           o_y=-v[1], o_z=-v[2], theta=CAM_THETA)))
                    done = True
                    break
                except Exception:  # noqa: BLE001
                    continue
            if done:
                break
        if not done:
            continue
        await asyncio.sleep(0.6)
        imgs, _ = await wrist.get_images()
        ids = decode(imgs[0].data)
        want = m["label"]["package_id"]
        if want in ids:
            rec.caption = (f"Read {want}  ->  {name}  ({m['label']['mailstop']})",
                           "DataMatrix decoded from the wrist camera; recipient from the label")
        else:
            rec.caption = (f"Label in view: {name}", "DataMatrix not decoded from this pose")
        scanned += 1
        await asyncio.sleep(3.0)

    # Pick a carton off the table with the AS1200
    spot = (230.0, 170.0)
    prop = "carton_03"
    top = 750.0 + pool[prop]["dims_mm"][2]

    async def cup(x, y, z):
        await motion.move(component_name="gripper", destination=PoseInFrame(
            reference_frame="world", pose=Pose(x=x, y=y, z=z, o_x=0, o_y=0, o_z=-1, theta=0)))

    rec.caption = ("Vacuum pick on the table", "AS1200: Isaac surface gripper, collision boxes as viam:ufactory:vacuum_gripper")
    await arm.move_to_joint_positions(JointPositions(values=HOME))
    await cup(spot[0], spot[1], top + 150)
    await grip.open()
    await world.do_command({"command": "place_props", "props": [
        {"name": prop, "position_mm": [spot[0], spot[1], 753.0], "yaw_deg": 0.0, "upright": True}]})
    await asyncio.sleep(1.5)
    await cup(spot[0], spot[1], top + 3)
    rec.caption = ("gripper.grab()", "suction on")
    held = await grip.grab()
    rec.caption = ("Carrying", f"holding: {held}")
    await cup(spot[0], spot[1], top + 200)
    await cup(spot[0], -spot[1], top + 200)
    await cup(spot[0], -spot[1], top + 4)
    rec.caption = ("gripper.open()", "released")
    await grip.open()
    await asyncio.sleep(1.0)
    await cup(spot[0], -spot[1], top + 150)
    rec.caption = ("Home", f"{scanned} labels scanned, one carton moved - all through standard Viam APIs")
    await arm.move_to_joint_positions(JointPositions(values=HOME))
    await asyncio.sleep(3)


def compose(frames, out_mp4, fps=FPS):
    if not frames:
        raise RuntimeError("no frames captured")
    t0 = frames[0][0]
    t_end = frames[-1][0]
    big = ImageFont.truetype(str(FONT), 40)
    small = ImageFont.truetype(str(FONT_R), 26)
    tag = ImageFont.truetype(str(FONT), 22)
    w0, h0 = Image.open(frames[0][1]).size
    W, H = w0 - w0 % 2, h0 - h0 % 2
    proc = subprocess.Popen(["ffmpeg", "-y", "-loglevel", "error", "-f", "image2pipe", "-framerate", str(fps),
                             "-i", "-", "-c:v", "libx264", "-pix_fmt", "yuv420p", "-crf", "20",
                             "-movflags", "+faststart", str(out_mp4)], stdin=subprocess.PIPE)
    i, n_out = 0, int((t_end - t0) * fps) + 1
    cache = {}
    for k in range(n_out):
        t = t0 + k / fps
        while i + 1 < len(frames) and frames[i + 1][0] <= t:
            i += 1
        if i not in cache:
            cache.clear()
            _, mp, wp, (line1, line2) = frames[i]
            img = Image.open(mp).convert("RGB").resize((W, H))
            wr = Image.open(wp).convert("RGB")
            iw = W // 3
            wr = wr.resize((iw, iw * wr.height // wr.width))
            d = ImageDraw.Draw(img)
            x0, y0 = W - iw - 24, 24
            d.rectangle([x0 - 4, y0 - 4, x0 + iw + 4, y0 + wr.height + 4], fill=(20, 20, 20))
            img.paste(wr, (x0, y0))
            d.rectangle([x0, y0 + wr.height - 34, x0 + 230, y0 + wr.height], fill=(0, 0, 0))
            d.text((x0 + 10, y0 + wr.height - 30), "wrist-cam (D455)", font=tag, fill=(255, 255, 255))
            d.rectangle([0, H - 120, W, H], fill=(12, 12, 14))
            d.text((32, H - 108), line1, font=big, fill=(255, 255, 255))
            d.text((32, H - 56), line2, font=small, fill=(190, 196, 205))
            buf = io.BytesIO()
            img.save(buf, format="JPEG", quality=92)
            cache[i] = buf.getvalue()
        proc.stdin.write(cache[i])
    proc.stdin.close()
    proc.wait()
    return n_out / fps


async def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--main", default="photo-hero")
    ap.add_argument("--seed", type=int, default=21)
    ap.add_argument("--out", default=str(REPO / ".scratch" / "video" / "demo.mp4"))
    a = ap.parse_args()
    out = Path(a.out)
    frames_dir = out.parent / f"frames_{out.stem}"
    shutil.rmtree(frames_dir, ignore_errors=True)
    frames_dir.mkdir(parents=True)
    robot = await connect()
    rec = Recorder(robot, a.main, "wrist-cam", frames_dir)
    task = asyncio.create_task(rec.run())
    try:
        await demo(robot, rec, a.seed)
    finally:
        rec.running = False
        await task
        await robot.close()
    secs = len(rec.frames) and (rec.frames[-1][0] - rec.frames[0][0])
    print(f"captured {len(rec.frames)} frame pairs over {secs:.1f} s "
          f"({len(rec.frames) / max(secs, 1e-6):.1f} fps)")
    dur = compose(rec.frames, out)
    print(f"wrote {out} ({dur:.1f} s, {out.stat().st_size // 1024} KiB)")
    (out.parent / f"{out.stem}.json").write_text(json.dumps(
        [{"t": f[0], "caption": f[3]} for f in rec.frames]))


if __name__ == "__main__":
    asyncio.run(main())
