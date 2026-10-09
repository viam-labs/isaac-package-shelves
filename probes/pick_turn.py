"""Pick-and-turn, scripted, on the live cell: the moves the manipulation branch will make.

A carton goes on shelf-a level 3 with its shipping label facing `--label` (front, left,
right, back). The arm picks it by its front face (cup axis +x, the cups' long side
vertical), pulls it out, carries it cups-down to the inspection spot, and turns it in front
of inspect-cam: four wrist turns show its four sides. Each view goes through the labels
detector and the reader. Then the carton is set down on the table.

Placement and the label direction are test setup (the stocker's world); the robot side
(motion, gripper, cameras, vision, reader) is what the branch will use.

    PKGSHELF_SECRETS=secrets/cloud.json .venv/bin/python probes/pick_turn.py \\
        --prop carton_07 --label left [--mass 1.0] [--out .scratch/pickturn]
"""

import argparse
import asyncio
import json
import math
import sys
import time
from pathlib import Path

from PIL import ImageDraw
from viam.components.camera import Camera
from viam.components.generic import Generic
from viam.components.gripper import Gripper
from viam.proto.common import Geometry, Pose, PoseInFrame, RectangularPrism, Transform, Vector3, WorldState
from viam.proto.service.motion import Constraints, LinearConstraint, OrientationConstraint
from viam.services.generic import Generic as Service
from viam.services.motion import MotionClient
from viam.services.vision import VisionClient

HERE = Path(__file__).resolve().parent
REPO = HERE.parent
sys.path.insert(0, str(REPO))
sys.path.insert(0, str(HERE))
sys.path.insert(0, str(REPO / "packages"))
sys.path.insert(0, str(REPO / "shelf"))
import spec  # noqa: E402
import stocker  # noqa: E402
from viam_client import connect, package_world_state  # noqa: E402

from mailroom import recipient  # noqa: E402
from mailroom import viam_io as io  # noqa: E402

SHELF_FRONT_X_MM = 450.0
DECK3_MM = 900.0
TABLE_TOP_MM = 750.0
LEVEL_GAP_MM = 410.0
PAN_MM = 75.0       # the deck boxes in the frame system are 75 mm thick
# how far back the cups reach with the tool horizontal, by height (measured: .scratch/eval/reach.py)
REACH = [(980.0, 400.0), (1060.0, 350.0), (1140.0, 200.0), (1380.0, 150.0)]


def reach_x(z):
    if z <= REACH[0][0]:
        return REACH[0][1]
    for (z0, x0), (z1, x1) in zip(REACH, REACH[1:]):
        if z <= z1:
            return x0 + (x1 - x0) * (z - z0) / (z1 - z0)
    return REACH[-1][1]


YAW_FOR_LABEL = {"front": -90.0, "back": 90.0, "left": 0.0, "right": 180.0}   # box -y face -> where


async def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--prop", default="carton_07")
    ap.add_argument("--label", default="left", choices=sorted(YAW_FOR_LABEL))
    ap.add_argument("--mass", type=float, default=None)
    ap.add_argument("--y", type=float, default=0.0)
    ap.add_argument("--seed", type=int, default=1)
    ap.add_argument("--out", default=str(REPO / ".scratch" / "pickturn"))
    a = ap.parse_args()
    out = Path(a.out)
    out.mkdir(parents=True, exist_ok=True)
    cell = spec.load()
    ins = cell.extras["inspect"]
    pool = {s["name"]: s for s in stocker.load_pool()}
    dims = pool[a.prop]["dims_mm"]
    rep = {"prop": a.prop, "label": a.label, "dims_mm": dims, "steps": []}
    robot = await connect()
    t0 = time.time()

    def step(name, ok, **kw):
        rep["steps"].append({"step": name, "ok": ok, "t": round(time.time() - t0, 1), **kw})
        print(f"{time.time() - t0:6.1f}s {name:14} {'ok' if ok else 'FAIL'} {json.dumps(kw)[:200]}", flush=True)

    try:
        world = Generic.from_robot(robot, "sim-world")
        motion = MotionClient.from_robot(robot, "motion")
        grip = Gripper.from_robot(robot, "gripper")
        icam = Camera.from_robot(robot, "inspect-cam")
        labels = VisionClient.from_robot(robot, "labels-vision")
        reader = io.Reader(labels)
        people = recipient.load_roster()
        ws = await package_world_state(robot)
        here = {}

        async def move(p, o, theta, name):
            try:
                await motion.move(world_state=ws, component_name="gripper", destination=PoseInFrame(
                    reference_frame="world", pose=Pose(x=p[0], y=p[1], z=p[2], o_x=o[0], o_y=o[1], o_z=o[2], theta=theta)))
                here["p"] = tuple(p)
                return True
            except Exception as e:  # noqa: BLE001
                step(name, False, error=str(e)[:200])
                return False

        # setup (test harness)
        await grip.open()
        # a fresh label on this one package (the stocker dresses what it places), then moved
        # to the test spot; the manifest says who it is for (scoring only)
        man = await Service.from_robot(robot, "stocker").do_command(
            {"command": "restock", "seed": a.seed, "count": 1, "kinds": [a.prop], "levels": [3]})
        truth = next((m for m in man.get("packages", []) if m["slot"] == a.prop), {})
        rep["truth"] = {"recipient": (truth.get("label") or {}).get("recipient"),
                        "tracking": (truth.get("label") or {}).get("tracking")}
        step("setup", bool(truth), **rep["truth"])
        ws = await package_world_state(robot)       # empty now: the shelf was cleared
        # the carton's depth along x: a box turned for a side label shows its long side
        depth = dims[1] if a.label in ("front", "back") else dims[0]
        spot = [SHELF_FRONT_X_MM + 30 + depth / 2, a.y, DECK3_MM + 3]
        await world.do_command({"command": "place_props", "props": [
            {"name": a.prop, "position_mm": spot, "yaw_deg": YAW_FOR_LABEL[a.label], "upright": True}]})
        if a.mass:
            await world.do_command({"command": "set_masses", "masses": {a.prop: a.mass}})
        await asyncio.sleep(2.0)
        p0 = (await world.do_command({"command": "prop_poses", "names": [a.prop]}))["props"][a.prop]["position_mm"]
        ax = (1.0, 0.0, 0.0)
        # the roll: the cups' long side vertical if the face is tall enough, else across; the
        # cup array (91.6 x 122.5 mm) must clear the deck, so a short face is gripped as low
        # as the deck allows and its top cups may hang over the edge (and not seal)
        h = dims[2]
        roll = 90 if h >= 122.5 + 10 else 0
        half = (122.5 if roll == 90 else 91.6) / 2
        if h < 91.6 * 0.6:
            step("too_small", False, height_mm=h)
            return
        face = (p0[0] - depth / 2, p0[1], max(DECK3_MM + h / 2, DECK3_MM + half + 6))
        rep["roll"] = roll

        # pick: the front face, the cups' long side vertical
        lin = Constraints(linear_constraint=[LinearConstraint(line_tolerance_mm=8, orientation_tolerance_degs=4)])
        keep = Constraints(orientation_constraint=[OrientationConstraint(orientation_tolerance_degs=5)])

        async def line(p, o, theta, name, seg_mm=50.0):
            """Straight, in segments: cbirrt is off for linear moves, so a long straight line
            needs a direct IK path the whole way, which a 150 mm rise near the reach limit
            doesn't have."""
            start = here.get("p")
            if start is not None:
                n = max(1, int(math.dist(start, p) // seg_mm))
                for k in range(1, n):
                    q = tuple(start[i] + (p[i] - start[i]) * k / n for i in range(3))
                    if not await line1(q, o, theta, name):
                        return False
            return await line1(p, o, theta, name)

        async def line1(p, o, theta, name, depth=0):
            try:
                await motion.move(world_state=ws, component_name="gripper", constraints=lin,
                                  destination=PoseInFrame(reference_frame="world", pose=Pose(
                                      x=p[0], y=p[1], z=p[2], o_x=o[0], o_y=o[1], o_z=o[2], theta=theta)))
                here["p"] = tuple(p)
                return True
            except Exception as e:  # noqa: BLE001
                start = here.get("p")
                if depth == 0 and start is not None and math.dist(start, p) > 25:
                    # no direct IK path the whole way: halve it
                    mid = tuple((start[i] + p[i]) / 2 for i in range(3))
                    if await line1(mid, o, theta, name, 1) and await line1(p, o, theta, name, 1):
                        return True
                try:                    # last: keep the tool's orientation, path free
                    await motion.move(world_state=ws, component_name="gripper", constraints=keep,
                                      destination=PoseInFrame(reference_frame="world", pose=Pose(
                                          x=p[0], y=p[1], z=p[2], o_x=o[0], o_y=o[1], o_z=o[2], theta=theta)))
                    here["p"] = tuple(p)
                    return True
                except Exception:  # noqa: BLE001
                    pass
                if depth == 0:
                    step(name, False, error=str(e)[:200])
                return False

        if not await move((face[0] - 60, face[1], face[2]), ax, roll, "approach"):
            return
        if not await line((face[0] + 2, face[1], face[2]), ax, roll, "touch"):
            return
        ok = await grip.grab()
        vac = await grip.do_command({"command": "vacuum"})
        step("grab", ok, sealed=vac.get("sealed"), cups=[c.get("why") or "ok" for c in vac.get("cups", [])])
        if not ok:
            return

        # extract: up as far as the deck above allows (the arm reaches back further higher up),
        # then straight out to the reach limit at that height
        z_pull = min(DECK3_MM + LEVEL_GAP_MM - PAN_MM - dims[2] / 2 - 25, face[2] + 230)
        x_pull = reach_x(z_pull) + 15
        rear = x_pull + depth
        if not await line((face[0] - 5, face[1], face[2] + 10), ax, roll, "unstick"):
            return
        vac = await grip.do_command({"command": "vacuum"})
        step("unstick", vac.get("phase") == "holding", margin=vac.get("margin"), load=vac.get("load"),
             mass=vac.get("mass_kg"), com=vac.get("com_local_m"))
        if not await line((face[0] - 40, face[1], z_pull), ax, roll, "rise"):
            return
        vac = await grip.do_command({"command": "vacuum"})
        step("rise", vac.get("phase") == "holding", margin=vac.get("margin"), phase=vac.get("phase"), released_by=vac.get("released_by"))
        if not await line((x_pull, face[1], z_pull), ax, roll, "pull_out"):
            return
        vac = await grip.do_command({"command": "vacuum"})
        step("pull_out", vac.get("phase") == "holding", margin=vac.get("margin"), phase=vac.get("phase"),
             cup_x=round(x_pull), rear_x=round(rear), clear=rear < SHELF_FRONT_X_MM)
        if vac.get("phase") != "holding":
            pz = (await world.do_command({"command": "prop_poses", "names": [a.prop]}))["props"][a.prop]
            step("released", False, vacuum={k: vac.get(k) for k in ("released_by", "load", "margin_at_release", "t", "mass_kg", "com_local_m", "body")},
                 prop_mm=[round(v) for v in pz["position_mm"]])
            return

        # from here on the planner knows the carton: a box on the cups, so a free move doesn't
        # swing it into the shelf, the table or the stand (it can't before: it starts in the bay)
        side = max(dims[0], dims[1], dims[2])
        held = Transform(reference_frame="held-package", pose_in_observer_frame=PoseInFrame(
            reference_frame="gripper", pose=Pose(x=0, y=0, z=depth / 2 + 3, o_x=0, o_y=0, o_z=1, theta=0)),
            physical_object=Geometry(center=Pose(o_z=1), box=RectangularPrism(dims_mm=Vector3(
                x=side + 20, y=side + 20, z=depth + 6)), label="held-package"))
        ws_free = ws
        ws = WorldState(obstacles=list(ws.obstacles) if ws else [], transforms=[held])

        # present: cup axis +x at four rolls (four side faces), then toward the camera (back)
        sx, sy, sz = ins["spot_mm"]
        views = [((sx - 125, sy, sz), ax, th, f"side_{th}") for th in (90, 0, 270, 180)]
        views += [((sx + dx, sy + 125, sz + dz), (0.0, -1.0, 0.0), th, "back")
                  for dx, dz, th in ((0, 0, 90), (60, 60, 90), (0, 0, 270), (-60, 60, 90), (60, -40, 270))]
        found = None
        from mailroom.model import Frame
        ic = ins["camera"]
        eye = tuple(v * 1000.0 for v in ic["mount_m"])
        look = tuple(ic["target"][i] - ic["mount_m"][i] for i in range(3))
        icam_io = io.Camera(icam, None)

        async def inspect_frame():
            """inspect-cam's colour and depth, with its fixed pose (a level camera)."""
            imgs, _ = await icam.get_images()
            from viam.media.utils.pil import viam_to_pil_image
            colour = [i for i in imgs if i.mime_type != "image/vnd.viam.dep"][0]
            dep = next((i for i in imgs if i.mime_type == "image/vnd.viam.dep"), None)
            img = viam_to_pil_image(colour).convert("RGB")
            if icam_io.fx is None:
                k = (await icam.get_properties()).intrinsic_parameters
                icam_io.fx = k.focal_x_px
            return Frame(image=img, viewpoint=None, camera_pose=((eye, look), icam_io.fx),
                         depth=io._depth(dep.data) if dep else None)
        done = set()
        for pos, o, th, name in views:
            if name in done:
                continue
            if not await move(pos, o, th, name):
                continue
            done.add(name)
            await asyncio.sleep(0.6)
            vac = await grip.do_command({"command": "vacuum"})
            if vac.get("phase") != "holding":
                step(name, False, phase=vac.get("phase"), released_by=vac.get("released_by"))
                return
            f = await inspect_frame()
            im = f.image.copy()
            dets = [d for d in await labels.get_detections(io._viam(f.image)) if d.confidence >= 0.2]
            ship = sorted([d for d in dets if d.class_name == "shipping_label"], key=lambda d: -d.confidence)
            others = [(d.x_min, d.y_min, d.x_max, d.y_max) for d in dets if d.class_name == "other_label" and d.confidence >= 0.4]
            dr = ImageDraw.Draw(im)
            for d in dets:
                dr.rectangle([d.x_min, d.y_min, d.x_max, d.y_max], outline=(60, 220, 90) if d in ship else (255, 0, 255), width=3)
            read = None
            # every candidate label, best first, then the whole frame: a view counts only when
            # its text names someone on the roster
            for region in [(d.x_min, d.y_min, d.x_max, d.y_max) for d in ship[:3]] + [None]:
                r = await asyncio.to_thread(reader._read_region, f, region, others if region else [])
                m = recipient.resolve(r.ship_to, people) if r.ship_to else None
                read = {"tracking": r.tracking, "ship_to": r.ship_to[:3], "region": "label" if region else "frame",
                        "who": m.person.name if m and m.person else None, "why": m.reason if m else ""}
                if read["who"]:
                    break
            im.save(out / f"{a.prop}_{a.label}_{name}.jpg", quality=88)
            step(name, True, margin=vac.get("margin"), labels=len(ship), read=read)
            if read and read["who"]:
                found = {"view": name, **read}
                break
        rep["found"] = found
        if found:
            rep["correct"] = found["who"] == rep["truth"]["recipient"]
            step("read", rep["correct"], who=found["who"], truth=rep["truth"]["recipient"], view=found["view"])

        # put it back as it was: the way out, reversed
        if not await move((x_pull, face[1], z_pull), ax, roll, "return"):
            return
        ws = ws_free
        if not await line((face[0] - 40, face[1], z_pull), ax, roll, "push_in"):
            return
        if not await line((face[0] + 2, face[1], face[2] + 6), ax, roll, "lower"):
            return
        await grip.open()
        await asyncio.sleep(1.0)
        await line((face[0] - 60, face[1], face[2]), ax, roll, "retract")
        p1 = (await world.do_command({"command": "prop_poses", "names": [a.prop]}))["props"][a.prop]["position_mm"]
        moved = [round(p1[i] - p0[i], 1) for i in range(3)]
        step("placed_back", max(abs(v) for v in moved) < 25, moved_mm=moved)
    finally:
        (out / f"{a.prop}_{a.label}.json").write_text(json.dumps(rep, indent=1))
        await robot.close()


if __name__ == "__main__":
    asyncio.run(main())
