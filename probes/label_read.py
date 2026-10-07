"""G6 readability: point the wrist camera at each placed label and decode it.

For every package on the station's shelf (latest restock manifest, or --seed to restock
first), put the wrist camera STANDOFF mm in front of the label centre, looking at it:
straight on for front labels, from 45 deg above the front edge for top labels (flat
mail). Decode DataMatrix and Code128 with zxing-cpp and compare with the manifest.
Labels the planner cannot reach are reported as unreachable, not as failures to read:
that is the reach study's question, this one is "does the label render readably".

    .venv/bin/python probes/label_read.py --seed 7 [--standoff 300] [--save]
"""

import argparse
import asyncio
import io
import json
import math
import sys
from pathlib import Path

import zxingcpp
from PIL import Image
from viam.components.camera import Camera
from viam.components.generic import Generic
from viam.services.generic import Generic as GenericService
from viam.proto.common import (Geometry, GeometriesInFrame, Pose, PoseInFrame,
                               RectangularPrism, Vector3, WorldState)
from viam.services.motion import MotionClient

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
sys.path.insert(0, str(HERE.parent / "packages"))
import stocker  # noqa: E402
from viam_client import connect  # noqa: E402

CAM_THETA = -90.0   # measured: wrist-cam OV theta that keeps the image upright (camera level)


def quat_rotate(q, v):
    w, x, y, z = q
    # v' = q v q*
    ix = w * v[0] + y * v[2] - z * v[1]
    iy = w * v[1] + z * v[0] - x * v[2]
    iz = w * v[2] + x * v[1] - y * v[0]
    iw = -x * v[0] - y * v[1] - z * v[2]
    return (ix * w + iw * -x + iy * -z - iz * -y,
            iy * w + iw * -y + iz * -x - ix * -z,
            iz * w + iw * -z + ix * -y - iy * -x)


def label_centre_and_normal(m, slot):
    """World centre and outward normal of the label, from the settled pose."""
    q = m["settled_wxyz"]
    p = m["settled_mm"]
    dx, dy, dz = m["dims_mm"]
    if slot["label_face"] == "-y":
        local, n_local = (0.0, -dy / 2, dz / 2), (0.0, -1.0, 0.0)
    else:
        t = slot["visual_thickness_mm"] or dz
        local, n_local = (0.0, 0.0, t), (0.0, 0.0, 1.0)
    off = quat_rotate(q, local)
    n = quat_rotate(q, n_local)
    front = quat_rotate(q, (0.0, -1.0, 0.0))  # the edge the text reads from
    return [p[i] + off[i] for i in range(3)], n, front


def decode(jpeg: bytes):
    """Every code in the frame, as {format: set(texts)}; tries a 2x upscale too, since a
    small DataMatrix at a few px per module is often read at 2x and not at 1x."""
    img = Image.open(io.BytesIO(jpeg)).convert("L")
    out = {}
    for im in (img, img.resize((img.width * 2, img.height * 2), Image.BICUBIC)):
        for r in zxingcpp.read_barcodes(im):
            out.setdefault(r.format.name, set()).add(r.text)
    return out



async def _restock(robot, seed, count):
    """Through the machine's stocker service, so labels are written where Isaac runs
    (locally or in a cloud sim sandbox)."""
    res = await GenericService.from_robot(robot, "stocker").do_command(
        {"command": "restock", "seed": seed, "count": count})
    for m in res["packages"]:   # protobuf Struct numbers come back as floats
        m["level"] = int(m["level"])
        m["attempts"] = int(m.get("attempts", 1))
    return res


async def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--seed", type=int, default=None)
    ap.add_argument("--count", type=int, default=14)
    ap.add_argument("--standoff", type=float, default=300.0)
    ap.add_argument("--save", action="store_true")
    ap.add_argument("--out", default=".scratch/runs/label_read.json")
    a = ap.parse_args()
    pool = {s["name"]: s for s in stocker.load_pool()}
    robot = await connect()
    rows = []
    try:
        world = Generic.from_robot(robot, "sim-world")
        motion = MotionClient.from_robot(robot, "motion")
        cam = Camera.from_robot(robot, "wrist-cam")
        if a.seed is not None:
            res = await _restock(robot, a.seed, a.count)
        else:
            latest = max(stocker.LABEL_ROOT.glob("r*/manifest.json"), key=lambda p: p.stat().st_mtime)
            res = json.loads(latest.read_text())
        station = stocker.spec.load().station.shelf
        boxes = stocker.obstacle_boxes(res)
        world_state = WorldState(obstacles=[GeometriesInFrame(reference_frame="world", geometries=[
            Geometry(center=Pose(x=b["center_mm"][0], y=b["center_mm"][1], z=b["center_mm"][2],
                                 o_x=0, o_y=0, o_z=1, theta=b["yaw_deg"]),
                     box=RectangularPrism(dims_mm=Vector3(x=b["dims_mm"][0], y=b["dims_mm"][1],
                                                          z=b["dims_mm"][2])),
                     label=b["label"]) for b in boxes])])
        save_dir = Path(".scratch/label_read") / res["restock_id"]
        save_dir.mkdir(parents=True, exist_ok=True)
        for m in res["packages"]:
            if m["shelf"] != station or not m["ok"]:
                continue
            slot = pool[m["slot"]]
            c, n, front = label_centre_and_normal(m, slot)
            if slot["label_face"] == "+z":
                view = [front[0] * math.cos(math.radians(45)), front[1] * math.cos(math.radians(45)),
                        math.sin(math.radians(45))]
            else:
                view = n
            if m["sideways"]:
                rows.append({"slot": m["slot"], "result": "sideways (label faces along the shelf)"})
                continue
            row = {"slot": m["slot"], "kind": m["kind"], "level": m["level"],
                   "face": slot["label_face"], "want_dm": m["label"]["package_id"],
                   "want_c128": m["label"]["tracking"], "recipient": m["label"]["recipient"]}
            # Square-on at the standoff first; then closer; then looking up or down at it,
            # which is how a fixed arm sees the levels above and below its own reach.
            tries = []
            for standoff in (a.standoff, 250.0):
                for tilt in (0.0, -25.0, 25.0):
                    t = math.radians(tilt)
                    v = [view[0] * math.cos(t), view[1] * math.cos(t), view[2] * math.cos(t) + math.sin(t)]
                    norm = math.sqrt(sum(x * x for x in v))
                    v = [x / norm for x in v]
                    tries.append((standoff, tilt, v))
            row["result"], why = "unreachable", ""
            for standoff, tilt, v in tries:
                eye = [c[i] + v[i] * standoff for i in range(3)]
                pose = Pose(x=eye[0], y=eye[1], z=eye[2], o_x=-v[0], o_y=-v[1], o_z=-v[2],
                            theta=CAM_THETA)
                try:
                    await motion.move(component_name="wrist-cam", world_state=world_state,
                                      destination=PoseInFrame(reference_frame="world", pose=pose))
                    row.update({"standoff_mm": standoff, "tilt_deg": tilt})
                    row["result"] = "reached"
                    break
                except Exception as exc:  # noqa: BLE001
                    why = str(exc)[:160]
            if row["result"] == "unreachable":
                row["why"] = why
                rows.append(row)
                print(row["slot"], "L", row["level"], "unreachable")
                continue
            await asyncio.sleep(0.4)
            images, _ = await cam.get_images()
            got = decode(images[0].data)
            row.update({"dm": sorted(got.get("DataMatrix", ())), "c128": sorted(got.get("Code128", ()))})
            row["dm_ok"] = row["want_dm"] in row["dm"]
            row["c128_ok"] = row["want_c128"] in row["c128"]
            row["result"] = "read" if row["dm_ok"] else "not read"
            if a.save:
                (save_dir / f"{m['slot']}.jpg").write_bytes(images[0].data)
            rows.append(row)
            print(row["slot"], row["kind"], "L", row["level"], row["face"], "dm", row["dm_ok"],
                  "c128", row["c128_ok"])
    finally:
        await robot.close()
    tried = [r for r in rows if r.get("result") in ("read", "not read")]
    summary = {"restock": res["restock_id"], "on_station_shelf": len(rows),
               "reached": len(tried), "dm_read": sum(r["dm_ok"] for r in tried),
               "c128_read": sum(r["c128_ok"] for r in tried),
               "unreachable": sum(r.get("result") == "unreachable" for r in rows),
               "sideways": sum(str(r.get("result", "")).startswith("sideways") for r in rows)}
    Path(a.out).write_text(json.dumps({"summary": summary, "rows": rows}, indent=1))
    print("SUMMARY", summary)


if __name__ == "__main__":
    asyncio.run(main())
