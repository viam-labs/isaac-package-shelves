"""Render a training dataset in Isaac with Replicator: no Viam, no arm, no gRPC per image.

One process = one cell variant (shelves, sizes, levels). For each scene it restocks the
shelves with the SAME planner, labels and wear the deployed cell uses (packages/stocker.py,
driven through an in-process engine instead of the module's DoCommand), randomizes the
lights and materials, then renders a few views from cameras anywhere a mobile robot's base
or arm camera could be. Ground truth comes from the renderer itself (Replicator's tight 2D
boxes over what is actually drawn), not from ray tests.

Output, in the shape scripts/make_datasets.py reads:
    <out>/images/<id>.jpg
    <out>/annotations/<id>.json   {id, width, height, objects: [{label, bbox, slot, ...}], ...}
    <out>/manifests/<restock_id>.json

Run with Isaac's python (the VM's /opt/pkgshelf/isaac-venv/bin/python):
    python datagen/generate.py --variant 7 --scenes 40 --views 6 --out /data/run2/v007
    python datagen/generate.py --smoke --out /data/smoke     # 1 scene, 2 views, overlays
"""

from __future__ import annotations

import argparse
import json
import math
import os
import random
import sys
import time
import types
from pathlib import Path

REPO = Path(__file__).resolve().parent.parent

ap = argparse.ArgumentParser()
ap.add_argument("--variant", type=int, default=0, help="cell variant seed (-1 = configs/cell.json)")
ap.add_argument("--scenes", type=int, default=40)
ap.add_argument("--views", type=int, default=6, help="camera views per scene")
ap.add_argument("--seed0", type=int, default=None, help="first restock seed (default variant*1000)")
ap.add_argument("--width", type=int, default=1280)
ap.add_argument("--height", type=int, default=720)
ap.add_argument("--clutter-frac", type=float, default=0.5)
ap.add_argument("--harsh-frac", type=float, default=0.15)
ap.add_argument("--min-visible", type=float, default=0.15,
                help="drop boxes whose occlusion ratio leaves less than this visible")
ap.add_argument("--subframes", type=int, default=4, help="RTX subframes per capture")
ap.add_argument("--out", required=True)
ap.add_argument("--overlay", action="store_true")
ap.add_argument("--smoke", action="store_true")
a = ap.parse_args()
if a.smoke:
    a.scenes, a.views, a.overlay = 1, 2, True

from isaacsim import SimulationApp  # noqa: E402

app = SimulationApp({"headless": True, "width": a.width, "height": a.height,
                     "renderer": "RaytracedLighting"})

import numpy as np  # noqa: E402
import omni.replicator.core as rep  # noqa: E402
import omni.usd  # noqa: E402
from isaacsim.core.api import World  # noqa: E402
from isaacsim.core.prims import SingleRigidPrim  # noqa: E402
from PIL import Image, ImageDraw  # noqa: E402
from pxr import Gf, Sdf, Usd, UsdGeom, UsdLux, UsdShade  # noqa: E402

try:   # the semantics helpers moved between Isaac releases
    from isaacsim.core.utils.semantics import add_labels, remove_labels

    def set_class(prim, cls):
        remove_labels(prim, include_descendants=False)
        if cls:
            add_labels(prim, labels=[cls], instance_name="class")
except ImportError:  # pragma: no cover - older Isaac
    from isaacsim.core.utils.semantics import add_update_semantics, remove_all_semantics

    def set_class(prim, cls):
        remove_all_semantics(prim)
        if cls:
            add_update_semantics(prim, semantic_label=cls, type_label="class")

sys.path.insert(0, str(REPO / "shelf"))
sys.path.insert(0, str(REPO / "packages"))
sys.path.insert(0, str(REPO / "datagen"))
import build_stage  # noqa: E402
import spec  # noqa: E402
import stocker  # noqa: E402
import variants  # noqa: E402

MM = 0.001
LABEL_CLASSES = ("shipping_label", "other_label")
PHYSICS_HZ = 60
SETTLE_STEPS = 90          # 1.5 s after each placement call
OUT = Path(a.out)
for sub in ("images", "annotations", "manifests", "overlays"):
    (OUT / sub).mkdir(parents=True, exist_ok=True)


def package_class(kind: str) -> str:
    return kind if kind in ("envelope", "mailer") else "box"


# --------------------------------------------------------------------------- stage

def wait_loaded():
    ctx = omni.usd.get_context()
    for _ in range(600):
        app.update()
        _, files_loaded, total = ctx.get_stage_loading_status()
        if total == 0 or files_loaded >= total:
            break
    for _ in range(10):
        app.update()


variant_dir = OUT / "cell"
if a.variant < 0:
    cell_json = spec.CELL_JSON
else:
    cell_json = variant_dir / "cell.json"
    variants.write(a.variant, cell_json)
cell = spec.load(cell_json)
stage_path = build_stage.build(cell_json, variant_dir / "cell.usda")
omni.usd.get_context().open_stage(str(stage_path))
wait_loaded()
stage = omni.usd.get_context().get_stage()

pool = stocker.load_pool()
by_name = {s["name"]: s for s in pool}
parks = stocker.park_positions(pool)
for s in pool:
    prim = stage.DefinePrim(f"/World/{s['name']}", "Xform")
    prim.GetReferences().AddReference(str(s["usd"]))
    x = UsdGeom.Xformable(prim)
    x.ClearXformOpOrder()
    x.AddTranslateOp().Set(Gf.Vec3d(*[v * MM for v in parks[s["name"]]]))
    x.AddOrientOp(UsdGeom.XformOp.PrecisionFloat).Set(Gf.Quatf(1, 0, 0, 0))   # as the package USD authors it
cam_prim = UsdGeom.Camera.Define(stage, "/World/DataCam")
cam_prim.CreateClippingRangeAttr(Gf.Vec2f(0.02, 100.0))   # USD's 1.0 m default near plane hides close shelves
wait_loaded()

world = World(stage_units_in_meters=1.0, physics_dt=1.0 / PHYSICS_HZ, rendering_dt=1.0 / PHYSICS_HZ)
bodies = {s["name"]: world.scene.add(SingleRigidPrim(f"/World/{s['name']}", name=s["name"]))
          for s in pool}
world.reset()
world.play()


# --------------------------------------------------------------------------- in-process engine

def step_physics(n=SETTLE_STEPS):
    for _ in range(n):
        world.step(render=False)


def yaw_quat(deg):
    h = math.radians(deg) / 2
    return np.array([math.cos(h), 0.0, 0.0, math.sin(h)])


async def _sleep(seconds, *_a, **_k):
    """stocker's waits for the sim to settle: step physics for that long instead."""
    step_physics(int(round(float(seconds) * PHYSICS_HZ)))


# stocker's own name for asyncio becomes a shim: the real module (Kit's loop) is untouched
stocker.asyncio = types.SimpleNamespace(sleep=_sleep)


def drive(coro):
    """Run a coroutine whose only awaits are do_command and _sleep (neither suspends)."""
    try:
        while True:
            coro.send(None)
    except StopIteration as done:
        return done.value


async def do_command(cmd):
    """The subset of the engine's world DoCommands that stocker.restock() calls."""
    c = cmd["command"]
    if c == "place_props":
        for p in cmd["props"]:
            q = (np.array(p["orientation_wxyz"], dtype=float) if p.get("orientation_wxyz")
                 else yaw_quat(float(p.get("yaw_deg") or 0.0)))
            b = bodies[p["name"]]
            b.set_world_pose(position=np.array(p["position_mm"], dtype=float) * MM, orientation=q)
            b.set_linear_velocity(np.zeros(3))
            b.set_angular_velocity(np.zeros(3))
        step_physics()
        return {"placed": len(cmd["props"])}
    if c == "prop_poses":
        out = {}
        for n in cmd["names"]:
            pos, q = bodies[n].get_world_pose()
            out[n] = {"position_mm": [float(v) / MM for v in pos],
                      "orientation_wxyz": [float(v) for v in q]}
        return {"props": out}
    if c == "set_textures":
        for t in cmd["textures"]:
            sh = UsdShade.Shader(stage.GetPrimAtPath(t["shader"]))
            inp = sh.GetInput(t["input"]) or sh.CreateInput(t["input"], Sdf.ValueTypeNames.Asset)
            inp.Set(Sdf.AssetPath(t["file"]))
        return {}
    raise ValueError(f"datagen engine: unsupported command {c}")


# --------------------------------------------------------------------------- randomizers

def shader_under(path):
    root = stage.GetPrimAtPath(path)
    for p in Usd.PrimRange(root) if root else []:
        if p.IsA(UsdShade.Shader):
            return UsdShade.Shader(p)
    return None


def set_input(shader, name, value, typ):
    if shader is not None:
        (shader.GetInput(name) or shader.CreateInput(name, typ)).Set(value)


STEEL = [(0.08, 0.08, 0.09), (0.35, 0.36, 0.38), (0.75, 0.75, 0.73), (0.92, 0.92, 0.9),
         (0.12, 0.22, 0.45), (0.85, 0.42, 0.08), (0.2, 0.35, 0.2), (0.75, 0.68, 0.5)]


def randomize_look(rng):
    def col(lo, hi):
        g = rng.uniform(lo, hi)
        return Gf.Vec3f(*(min(1.0, max(0.0, g + rng.uniform(-0.06, 0.06))) for _ in range(3)))

    set_input(shader_under("/World/Looks/Floor"), "diffuse_color_constant", col(0.15, 0.7),
              Sdf.ValueTypeNames.Color3f)
    set_input(shader_under("/World/Looks/Wall"), "diffuse_color_constant", col(0.35, 0.95),
              Sdf.ValueTypeNames.Color3f)
    set_input(shader_under("/World/Looks/TableTop"), "diffuse_color_constant", col(0.3, 0.8),
              Sdf.ValueTypeNames.Color3f)
    steel = rng.choice(STEEL)
    set_input(shader_under("/World/Looks/ShelfSteel"), "diffuse_tint",
              Gf.Vec3f(*(min(1.0, v * rng.uniform(0.85, 1.15) * 2.2) for v in steel)),
              Sdf.ValueTypeNames.Color3f)

    # lighting: an overall level, a colour temperature, and how harsh the shadows are
    mood = rng.choices(("bright", "office", "warm", "dim", "harsh"), weights=(3, 4, 2, 2, 2))[0]
    dome = UsdLux.DomeLight(stage.GetPrimAtPath("/World/Lights/Dome"))
    dome.GetIntensityAttr().Set({"bright": 700, "office": 350, "warm": 250, "dim": 60,
                                 "harsh": 40}[mood] * rng.uniform(0.6, 1.5))
    for p in stage.GetPrimAtPath("/World/Lights").GetChildren():
        if not p.GetName().startswith(("Panel_", "Extra_")):
            continue
        api = UsdLux.LightAPI(p)
        on = not (mood == "dim" and rng.random() < 0.5)
        api.GetIntensityAttr().Set((rng.uniform(2500, 14000) if mood != "harsh" else rng.uniform(15000, 40000)) * on)
        api.CreateEnableColorTemperatureAttr(True)
        api.CreateColorTemperatureAttr({"warm": rng.uniform(2600, 3400), "office": rng.uniform(3800, 5000),
                                        "bright": rng.uniform(4500, 6500), "dim": rng.uniform(3000, 5000),
                                        "harsh": rng.uniform(4000, 6000)}[mood])
    # 0-2 point-ish lights anywhere above the floor: side light, backlight, hot spots
    for i in range(2):
        path = f"/World/Lights/Extra_{i}"
        sl = UsdLux.SphereLight.Define(stage, path)
        sl.CreateRadiusAttr(0.08)
        on = rng.random() < (0.7 if mood == "harsh" else 0.35)
        sl.CreateIntensityAttr(rng.uniform(20000, 120000) if on else 0.0)
        sl.CreateEnableColorTemperatureAttr(True)
        sl.CreateColorTemperatureAttr(rng.uniform(2700, 6500))
        x = UsdGeom.Xformable(sl)
        x.ClearXformOpOrder()
        x.AddTranslateOp().Set(Gf.Vec3d(rng.uniform(-2.5, 0.2), rng.uniform(-1.5, 3.5), rng.uniform(0.4, 2.8)))
    return mood


def look_at(eye, target, roll_deg):
    f = target - eye
    f /= np.linalg.norm(f)
    up = np.array([0.0, 0.0, 1.0])
    r = np.cross(f, up)
    if np.linalg.norm(r) < 1e-6:
        r = np.array([1.0, 0.0, 0.0])
    r /= np.linalg.norm(r)
    u = np.cross(r, f)
    t = math.radians(roll_deg)
    r, u = r * math.cos(t) + u * math.sin(t), -r * math.sin(t) + u * math.cos(t)
    z = -f   # USD cameras look down their -z
    m = Gf.Matrix4d(r[0], r[1], r[2], 0, u[0], u[1], u[2], 0, z[0], z[1], z[2], 0,
                    eye[0], eye[1], eye[2], 1)
    x = UsdGeom.Xformable(cam_prim)
    x.ClearXformOpOrder()
    x.AddTransformOp().Set(m)


H_APERTURE_MM = 20.955


def set_fov(hfov_deg):
    cam_prim.GetHorizontalApertureAttr().Set(H_APERTURE_MM)
    cam_prim.GetVerticalApertureAttr().Set(H_APERTURE_MM * a.height / a.width)
    cam_prim.GetFocalLengthAttr().Set(H_APERTURE_MM / (2 * math.tan(math.radians(hfov_deg) / 2)))


def place_camera(rng, manifest):
    """A view a mobile robot could have: its base camera (low, level-ish, 0.6-3 m back) or
    its arm camera (close, any height the arm reaches, tilted and rolled). Aimed at a
    package or a random point on a level, with some aim error so packages fall anywhere in
    the frame."""
    pk = [m for m in manifest["packages"] if m.get("settled_mm")]
    if pk and rng.random() < 0.75:
        m = rng.choice(pk)
        target = np.array(m["settled_mm"]) * MM + np.array([0, 0, m["dims_mm"][2] * MM / 2])
        shelf = cell.shelf(m["shelf"])
    else:
        shelf = rng.choice(cell.shelves)
        lv = rng.choice(shelf.levels_mm)
        target = np.array(shelf.to_world((rng.uniform(-0.45, 0.45) * shelf.width_mm,
                                          shelf.depth_mm * rng.uniform(0.2, 0.6), lv + 80.0))) * MM
    face = math.radians(shelf.facing_deg)
    out = np.array([math.cos(face), math.sin(face), 0.0])     # from the shelf toward the aisle
    side = np.array([-out[1], out[0], 0.0])
    if rng.random() < 0.45:   # base camera
        kind, hfov = "base", rng.choice((69.0, 87.0, 90.0))
        dist, lat = rng.uniform(0.7, 3.0), rng.uniform(-0.9, 0.9)
        eye = target + out * dist + side * lat
        eye[2] = rng.uniform(0.25, 1.3)
        roll = rng.uniform(-3, 3)
    else:                     # arm camera
        kind, hfov = "arm", rng.choice((87.0, 90.0, 69.0))
        dist, lat = rng.uniform(0.25, 0.9), rng.uniform(-0.4, 0.4)
        eye = target + out * dist + side * lat
        eye[2] = target[2] + rng.uniform(-0.35, 0.55)
        roll = rng.uniform(-25, 25)
    eye[2] = max(0.12, eye[2])
    aim = target + side * rng.uniform(-0.2, 0.2) + np.array([0, 0, rng.uniform(-0.12, 0.12)])
    look_at(eye, aim, roll)
    set_fov(hfov)
    return {"view": kind, "hfov": hfov, "eye_m": [round(float(v), 3) for v in eye]}


# --------------------------------------------------------------------------- labels

def apply_semantics(manifest):
    used = {m["slot"]: m for m in manifest["packages"]}
    for s in pool:
        prim = stage.GetPrimAtPath(f"/World/{s['name']}")
        m = used.get(s["name"])
        UsdGeom.Imageable(prim).GetVisibilityAttr().Set("inherited" if m else "invisible")
        set_class(prim, package_class(s["kind"]) if m else None)
        decals = {d["name"]: d for d in (m or {}).get("decals", [])}
        for d in s["decals"]:
            q = stage.GetPrimAtPath(f"/World/{s['name']}/Decals/{d['name']}/Quad")
            if q and q.IsValid():
                cls = decals.get(d["name"], {}).get("class")
                set_class(q, cls if cls in LABEL_CLASSES else None)


render = rep.create.render_product(str(cam_prim.GetPath()), (a.width, a.height))
rgb_an = rep.AnnotatorRegistry.get_annotator("rgb")
box_an = rep.AnnotatorRegistry.get_annotator("bounding_box_2d_tight")
loose_an = rep.AnnotatorRegistry.get_annotator("bounding_box_2d_loose")   # full extent, hidden parts too
for an in (rgb_an, box_an, loose_an):
    an.attach([render])


def capture():
    rep.orchestrator.step(rt_subframes=a.subframes)
    img = np.asarray(rgb_an.get_data())[..., :3]
    return img, box_an.get_data(), loose_an.get_data()


def boxes_from(raw, loose):
    """Tight boxes (visible pixels) for every labelled prim, dropping those mostly hidden:
    tight area / loose area (the whole object, hidden parts included) is the visible share.
    (occlusionRatio comes back unset from this annotator in Isaac 6.1.)"""
    full = {}
    lpaths = loose["info"].get("primPaths") or []
    for i, row in enumerate(loose["data"]):
        if i < len(lpaths):
            full[lpaths[i]] = max(1.0, float(row["x_max"] - row["x_min"] + 1) * float(row["y_max"] - row["y_min"] + 1))
    data, info = raw["data"], raw["info"]
    id2 = {int(k): v for k, v in info["idToLabels"].items()}
    paths = info.get("primPaths") or []
    objs, seen = [], {}
    for i, row in enumerate(data):
        # labels merge down the hierarchy ("mailer,shipping_label"): the most specific wins
        names = [c.strip() for c in str(id2.get(int(row["semanticId"]), {}).get("class", "")).split(",")]
        cls = next((c for c in names if c in LABEL_CLASSES), None) or \
            next((c for c in names if c in ("box", "envelope", "mailer")), None)
        if not cls:
            continue
        x0, y0, x1, y1 = (float(row[k]) for k in ("x_min", "y_min", "x_max", "y_max"))
        if x1 - x0 < 24 or y1 - y0 < 16 or (x1 - x0) * (y1 - y0) < 900:
            continue
        path = paths[i] if i < len(paths) else ""
        visible = (x1 - x0 + 1) * (y1 - y0 + 1) / full.get(path, (x1 - x0 + 1) * (y1 - y0 + 1))
        if visible < a.min_visible:
            continue
        occ = round(1.0 - min(1.0, visible), 3)
        parts = path.split("/")
        o = {"label": cls, "bbox": [x0, y0, x1 + 1, y1 + 1], "occlusion": round(occ, 3),
             "slot": parts[2] if len(parts) > 2 else "",
             "set": "labels" if cls in LABEL_CLASSES else "packages"}
        if a.smoke:
            o["classes"] = names
        if "Decals" in parts:
            o["decal"] = parts[parts.index("Decals") + 1]
        # A package can carry its class on more than one prim (the slot and its mesh), which
        # gen1 reported as two identical boxes: one object per (class, slot, decal).
        key = (cls, o["slot"], o.get("decal", ""))
        if o["slot"] and key in seen:
            prev = seen[key]
            prev["bbox"] = [min(prev["bbox"][0], o["bbox"][0]), min(prev["bbox"][1], o["bbox"][1]),
                            max(prev["bbox"][2], o["bbox"][2]), max(prev["bbox"][3], o["bbox"][3])]
            prev["occlusion"] = min(prev["occlusion"], o["occlusion"])
            continue
        seen[key] = o
        objs.append(o)
    return objs


COLOURS = {"box": (40, 200, 255), "envelope": (255, 200, 40), "mailer": (255, 120, 40),
           "shipping_label": (40, 255, 80), "other_label": (255, 60, 200)}


def save(view_id, img, objs, meta):
    im = Image.fromarray(img.astype(np.uint8), "RGB")
    im.save(OUT / "images" / f"{view_id}.jpg", quality=90)
    rec = {"id": view_id, "camera": "datagen", "width": a.width, "height": a.height,
           "objects": objs, **meta}
    (OUT / "annotations" / f"{view_id}.json").write_text(json.dumps(rec, indent=1))
    if a.overlay:
        dr = ImageDraw.Draw(im)
        for o in objs:
            dr.rectangle(o["bbox"], outline=COLOURS[o["label"]], width=2)
            dr.text((o["bbox"][0] + 3, o["bbox"][1] + 2), o["label"], fill=COLOURS[o["label"]])
        im.save(OUT / "overlays" / f"{view_id}.jpg", quality=85)


# --------------------------------------------------------------------------- main loop

def main():
    seed0 = a.seed0 if a.seed0 is not None else max(0, a.variant) * 1000
    stats = {"images": 0, "objects": {}, "scenes": 0, "seconds": 0.0}
    t0 = time.monotonic()
    for i in range(a.scenes):
        seed = seed0 + i
        rng = random.Random(seed)
        layout = "clutter" if rng.random() < a.clutter_frac else "tidy"
        wear = 1.5 if rng.random() < a.harsh_frac else rng.uniform(0.5, 1.2)
        n_shelf_slots = sum(len(s.levels_mm) for s in cell.shelves)
        count = min(len(pool) - 4, rng.randint(max(6, n_shelf_slots), max(8, 2 * n_shelf_slots + 6)))
        try:
            manifest = drive(stocker.restock(do_command, seed=seed, count=count, settle_s=0.0,
                                             cell=cell, wear_scale=wear, layout=layout))
        except Exception as e:  # noqa: BLE001 - a planner that cannot fill this variant
            print(f"scene {seed}: restock failed: {e}", flush=True)
            continue
        (OUT / "manifests" / f"{manifest['restock_id']}.json").write_text(json.dumps(manifest))
        apply_semantics(manifest)
        mood = randomize_look(rng)
        for _ in range(3):      # let RTX stream the new label textures before the first capture
            rep.orchestrator.step(rt_subframes=2)
        for v in range(a.views):
            meta = place_camera(rng, manifest)
            img, raw, loose = capture()
            objs = boxes_from(raw, loose)
            view_id = f"v{max(0, a.variant):03d}_s{seed}_{v}"
            save(view_id, img, objs, {"restock": manifest["restock_id"], "seed": seed,
                                      "variant": a.variant, "view_index": v, "layout": layout,
                                      "wear": round(wear, 2), "light": mood, **meta})
            stats["images"] += 1
            for o in objs:
                stats["objects"][o["label"]] = stats["objects"].get(o["label"], 0) + 1
        stats["scenes"] += 1
        stats["seconds"] = round(time.monotonic() - t0, 1)
        print(f"scene {seed} ({layout}, {mood}): {stats}", flush=True)
    (OUT / "stats.json").write_text(json.dumps(stats, indent=1))
    print("DONE", stats, flush=True)


main()
app.close()
