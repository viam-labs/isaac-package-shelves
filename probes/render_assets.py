"""Render mirrored assets side by side from a few viewpoints, in one Isaac session.

For looking at assets before building a cell on them. Each --asset is
`usd_path@x,y,z[@yaw_deg[@scale]]` (metres); each --view is `ex,ey,ez:tx,ty,tz:focal_mm`.

    scripts/run_guarded.sh ~/viam/isaac-arcade/.venv-isaac/bin/python probes/render_assets.py \
        --asset assets/mirror/.../heavydutysteelshelving_a01.usd@0,0,0 \
        --view 2.5,1.2,1.4:0,0,0.9:18 --out .scratch/renders/shelf
"""

import argparse
import math
import sys
from pathlib import Path


def parse_asset(text):
    parts = text.split("@")
    xyz = tuple(float(v) for v in parts[1].split(",")) if len(parts) > 1 else (0.0, 0.0, 0.0)
    yaw = float(parts[2]) if len(parts) > 2 else 0.0
    scale = float(parts[3]) if len(parts) > 3 else 1.0
    return str(Path(parts[0]).resolve()), xyz, yaw, scale


def parse_view(text):
    eye, target, focal = text.split(":")
    return (tuple(float(v) for v in eye.split(",")),
            tuple(float(v) for v in target.split(",")), float(focal))


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--asset", action="append", required=True)
    ap.add_argument("--view", action="append", required=True)
    ap.add_argument("--out", default=".scratch/renders/assets")
    ap.add_argument("--res", default="1280x720")
    ap.add_argument("--subframes", type=int, default=8)
    args = ap.parse_args()
    assets = [parse_asset(a) for a in args.asset]
    views = [parse_view(v) for v in args.view]
    w, h = (int(v) for v in args.res.split("x"))
    out = Path(args.out)
    out.mkdir(parents=True, exist_ok=True)

    from isaacsim import SimulationApp

    app = SimulationApp({"headless": True})

    import numpy as np
    import omni.replicator.core as rep
    import omni.usd
    from PIL import Image
    from pxr import Gf, Sdf, UsdGeom, UsdLux

    stage = omni.usd.get_context().get_stage()
    UsdGeom.SetStageUpAxis(stage, UsdGeom.Tokens.z)
    UsdGeom.SetStageMetersPerUnit(stage, 1.0)
    UsdGeom.Xform.Define(stage, "/World")

    dome = UsdLux.DomeLight.Define(stage, "/World/Dome")
    dome.CreateIntensityAttr(600.0)
    sun = UsdLux.DistantLight.Define(stage, "/World/Key")
    sun.CreateIntensityAttr(2500.0)
    sun.CreateAngleAttr(2.0)
    UsdGeom.Xformable(sun).AddRotateXYZOp().Set(Gf.Vec3f(-40.0, 25.0, 0.0))

    floor = UsdGeom.Mesh.Define(stage, "/World/Floor")
    floor.CreatePointsAttr([(-10, -10, 0), (10, -10, 0), (10, 10, 0), (-10, 10, 0)])
    floor.CreateFaceVertexCountsAttr([4])
    floor.CreateFaceVertexIndicesAttr([0, 1, 2, 3])
    floor.CreateDisplayColorAttr([(0.42, 0.42, 0.40)])

    for i, (usd, xyz, yaw, scale) in enumerate(assets):
        # Our pose lives on a parent Xform: referenced assets author their own xform ops
        # in whatever precision they like, and adding ops beside them clashes.
        holder = UsdGeom.Xform.Define(stage, f"/World/Asset_{i}")
        holder.AddTranslateOp().Set(Gf.Vec3d(*xyz))
        holder.AddRotateZOp().Set(yaw)
        holder.AddScaleOp().Set(Gf.Vec3f(scale, scale, scale))
        stage.DefinePrim(f"/World/Asset_{i}/ref", "Xform").GetReferences().AddReference(usd)

    products, annotators = [], []
    for i, (eye, target, focal) in enumerate(views):
        cam = UsdGeom.Camera.Define(stage, f"/World/Cam_{i}")
        cam.CreateFocalLengthAttr(focal)
        cam.CreateHorizontalApertureAttr(20.955)
        cam.CreateClippingRangeAttr(Gf.Vec2f(0.01, 100.0))
        view = Gf.Matrix4d().SetLookAt(Gf.Vec3d(*eye), Gf.Vec3d(*target), Gf.Vec3d(0, 0, 1))
        xf = UsdGeom.Xformable(cam)
        xf.ClearXformOpOrder()
        xf.AddTransformOp().Set(view.GetInverse())
        product = rep.create.render_product(str(cam.GetPath()), (w, h))
        rgb = rep.AnnotatorRegistry.get_annotator("rgb")
        rgb.attach([product])
        products.append(product)
        annotators.append(rgb)

    for _ in range(60):  # let MDL compile and textures stream in
        app.update()
    rep.orchestrator.step(rt_subframes=args.subframes)
    for i, rgb in enumerate(annotators):
        img = Image.fromarray(np.asarray(rgb.get_data())[..., :3].astype(np.uint8))
        path = out / f"view_{i}.jpg"
        img.save(path, quality=92)
        print(f"wrote {path}")
    app.close()


if __name__ == "__main__":
    main()
