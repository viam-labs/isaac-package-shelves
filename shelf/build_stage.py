"""Build the cell's static USD stage from configs/cell.json.

Writes assets/generated/cell.usda: floor, room lights, every shelf (assembled from the
steel-shelving parts at its own width, depth, height and level heights), and the station
table. Collision comes from invisible boxes generated from the same spec the Viam
obstacles come from (shelf.spec.Shelf.obstacle_boxes), so the planner and the physics
see one geometry. The visible steel meshes carry no collision.

The arm, gripper, cameras and packages are NOT in this file: the erh:isaac-sim modules
spawn them from the Viam machine config.

    ~/viam/isaac-arcade/.venv-isaac/bin/python shelf/build_stage.py [--cell configs/cell.json]
"""

from __future__ import annotations

import argparse
import json
import math
import sys
from pathlib import Path

from pxr import Gf, Sdf, Usd, UsdGeom, UsdLux, UsdPhysics, UsdShade

sys.path.insert(0, str(Path(__file__).resolve().parent))
import spec  # noqa: E402

REPO = spec.REPO
PARTS = spec.AUTHORED / "shelf_parts.usdc"
PARTS_META = spec.AUTHORED / "shelf_parts.json"
OUT = spec.GENERATED / "cell.usda"
MM = 0.001


def omnipbr(stage, path, color, roughness=0.5, metallic=0.0):
    mat = UsdShade.Material.Define(stage, path)
    sh = UsdShade.Shader.Define(stage, f"{path}/Shader")
    sh.SetSourceAsset(Sdf.AssetPath("OmniPBR.mdl"), "mdl")
    sh.SetSourceAssetSubIdentifier("OmniPBR", "mdl")
    sh.CreateInput("diffuse_color_constant", Sdf.ValueTypeNames.Color3f).Set(Gf.Vec3f(*color))
    sh.CreateInput("reflection_roughness_constant", Sdf.ValueTypeNames.Float).Set(roughness)
    sh.CreateInput("metallic_constant", Sdf.ValueTypeNames.Float).Set(metallic)
    mat.CreateSurfaceOutput("mdl").ConnectToSource(sh.ConnectableAPI(), "out")
    return mat


def bind(prim, mat):
    api = UsdShade.MaterialBindingAPI.Apply(prim)
    api.Bind(mat, UsdShade.Tokens.strongerThanDescendants)


def xform(stage, path, translate_m=(0, 0, 0), yaw_deg=0.0, scale=(1, 1, 1)):
    x = UsdGeom.Xform.Define(stage, path)
    x.AddTranslateOp().Set(Gf.Vec3d(*translate_m))
    x.AddRotateZOp().Set(float(yaw_deg))
    x.AddScaleOp().Set(Gf.Vec3f(*scale))
    return x


def collider_box(stage, path, center_mm, dims_mm, yaw_deg=0.0):
    """An invisible static box collider, centre and dims in mm, in the parent's frame."""
    holder = xform(stage, path, [c * MM for c in center_mm], yaw_deg,
                   [d * MM for d in dims_mm])
    cube = UsdGeom.Cube.Define(stage, f"{path}/Box")
    cube.CreateSizeAttr(1.0)
    cube.CreateExtentAttr([Gf.Vec3f(-0.5, -0.5, -0.5), Gf.Vec3f(0.5, 0.5, 0.5)])
    cube.CreatePurposeAttr(UsdGeom.Tokens.guide)  # never rendered, still collides
    UsdPhysics.CollisionAPI.Apply(cube.GetPrim())
    return holder


def box_mesh(stage, path, center_mm, dims_mm, mat):
    """A visible box (for the table), centre and dims in mm."""
    holder = xform(stage, path, [c * MM for c in center_mm], 0.0, [d * MM for d in dims_mm])
    cube = UsdGeom.Cube.Define(stage, f"{path}/Box")
    cube.CreateSizeAttr(1.0)
    cube.CreateExtentAttr([Gf.Vec3f(-0.5, -0.5, -0.5), Gf.Vec3f(0.5, 0.5, 0.5)])
    bind(cube.GetPrim(), mat)
    return holder


def add_shelf(stage, shelf: spec.Shelf, steel, parts_meta):
    native_w, native_d = parts_meta["native_outer_m"]
    root = f"/World/Shelves/{shelf.name.replace('-', '_')}"
    fx, fy = shelf.front_center_mm
    xform(stage, root, (fx * MM, fy * MM, 0.0), shelf.yaw_deg)
    w, d, h = shelf.width_mm * MM, shelf.depth_mm * MM, shelf.height_mm * MM
    visual = f"{root}/Visual"
    UsdGeom.Xform.Define(stage, visual)
    # Posts keep their cross-section; only their length changes with the shelf height.
    zscale = h / parts_meta["posts"]["nn"]["max_m"][2]
    for sx, x in (("n", -w / 2), ("p", w / 2)):
        for sy, y in (("n", 0.0), ("p", d)):
            p = xform(stage, f"{visual}/Post_{sx}{sy}", (x, y, 0.0), 0.0, (1.0, 1.0, zscale))
            # The part is a Mesh: reference it from an untyped child, or the holder's
            # Xform type wins and the mesh silently vanishes.
            mesh = stage.DefinePrim(f"{visual}/Post_{sx}{sy}/Mesh")
            mesh.GetReferences().AddReference(str(PARTS), f"/Parts/Post_{sx}{sy}")
            bind(p.GetPrim(), steel)
    # Levels stretch across the width and depth; their pan height stays as cast.
    for i, top in enumerate(shelf.levels_mm, start=1):
        lv = xform(stage, f"{visual}/Level_{i}", (0.0, d / 2, top * MM), 0.0,
                   (w / native_w, d / native_d, 1.0))
        lv.GetPrim().GetReferences().AddReference(str(PARTS), "/Parts/Level")
        bind(lv.GetPrim(), steel)
    UsdGeom.Xform.Define(stage, f"{root}/Colliders")
    for b in shelf.obstacle_boxes():
        collider_box(stage, f"{root}/Colliders/{b['label'].replace('-', '_')}", b["center"], b["dims"])
    prim = stage.GetPrimAtPath(root)
    prim.SetCustomDataByKey("shelf_spec", json.dumps(shelf.__dict__, default=list))


def add_table(stage, cell: spec.Cell, top_mat, leg_mat):
    t = cell.table_box_mm()
    along, across, height = t["dims"]
    cx, cy, _ = t["center"]
    root = "/World/Station/Table"
    xform(stage, root, (cx * MM, cy * MM, 0.0), t["yaw_deg"])
    top_th = 30.0
    box_mesh(stage, f"{root}/Top", (0, 0, height - top_th / 2), (along, across, top_th), top_mat)
    leg, inset = 50.0, 30.0
    for i, (sx, sy) in enumerate(((-1, -1), (-1, 1), (1, -1), (1, 1))):
        box_mesh(stage, f"{root}/Leg_{i}",
                 (sx * (along / 2 - inset - leg / 2), sy * (across / 2 - inset - leg / 2),
                  (height - top_th) / 2), (leg, leg, height - top_th), leg_mat)
    box_mesh(stage, f"{root}/Stretcher", (0, 0, 150.0), (along - 2 * inset, across - 2 * inset, 20.0), leg_mat)
    # Colliders follow what is drawn: top, legs, stretcher. One solid block floor-to-top
    # hid everything seen under the table from the capture's visibility rays. (The motion
    # planner keeps its own solid table obstacle from spec.table_box_mm, which is the
    # conservative choice for an arm.)
    collider_box(stage, f"{root}/Collider", (0, 0, height - top_th / 2), (along, across, top_th))
    for i, (sx, sy) in enumerate(((-1, -1), (-1, 1), (1, -1), (1, 1))):
        collider_box(stage, f"{root}/LegCollider_{i}",
                     (sx * (along / 2 - inset - leg / 2), sy * (across / 2 - inset - leg / 2),
                      (height - top_th) / 2), (leg, leg, height - top_th))
    collider_box(stage, f"{root}/StretcherCollider", (0, 0, 150.0),
                 (along - 2 * inset, across - 2 * inset, 20.0))


def add_room(stage, floor_mat, wall_mat, cell: spec.Cell):
    size = 12.0
    floor = UsdGeom.Mesh.Define(stage, "/World/Room/Floor")
    floor.CreatePointsAttr([(-size, -size, 0), (size, -size, 0), (size, size, 0), (-size, size, 0)])
    floor.CreateFaceVertexCountsAttr([4])
    floor.CreateFaceVertexIndicesAttr([0, 1, 2, 3])
    floor.CreateNormalsAttr([(0, 0, 1)] * 4)
    floor.CreateExtentAttr([Gf.Vec3f(-size, -size, 0), Gf.Vec3f(size, size, 0)])
    bind(floor.GetPrim(), floor_mat)
    collider_box(stage, "/World/Room/FloorCollider", (0, 0, -50.0), (size * 2000, size * 2000, 100.0))
    # A back wall behind the shelves, so the wrist camera sees a room and not the sky.
    xs = [s.to_world((0, s.depth_mm, 0))[0] for s in cell.shelves]
    wall_x = (max(xs) + 300.0) * MM
    wall = UsdGeom.Mesh.Define(stage, "/World/Room/BackWall")
    wall.CreatePointsAttr([(wall_x, -size, 0), (wall_x, size, 0), (wall_x, size, 3.5), (wall_x, -size, 3.5)])
    wall.CreateFaceVertexCountsAttr([4])
    wall.CreateFaceVertexIndicesAttr([0, 3, 2, 1])
    wall.CreateNormalsAttr([(-1, 0, 0)] * 4)
    wall.CreateExtentAttr([Gf.Vec3f(wall_x, -size, 0), Gf.Vec3f(wall_x, size, 3.5)])
    bind(wall.GetPrim(), wall_mat)


def add_lights(stage, cell: spec.Cell):
    dome = UsdLux.DomeLight.Define(stage, "/World/Lights/Dome")
    dome.CreateIntensityAttr(350.0)
    dome.CreateColorAttr(Gf.Vec3f(0.92, 0.95, 1.0))
    # Ceiling panels over the aisle in front of each shelf.
    for i, s in enumerate(cell.shelves):
        x, y, _ = s.to_world((0.0, -400.0, 0.0))
        rl = UsdLux.RectLight.Define(stage, f"/World/Lights/Panel_{i}")
        rl.CreateWidthAttr(1.2)
        rl.CreateHeightAttr(0.6)
        rl.CreateIntensityAttr(9000.0)
        rl.CreateColorAttr(Gf.Vec3f(1.0, 0.97, 0.92))
        UsdGeom.Xformable(rl).AddTranslateOp().Set(Gf.Vec3d(x * MM, y * MM, 2.9))
        # RectLights emit down their -z, which is already straight down.


def build(cell_path=spec.CELL_JSON, out=OUT):
    cell = spec.load(cell_path)
    parts_meta = json.loads(PARTS_META.read_text())
    out.parent.mkdir(parents=True, exist_ok=True)
    stage = Usd.Stage.CreateNew(str(out))
    UsdGeom.SetStageUpAxis(stage, UsdGeom.Tokens.z)
    UsdGeom.SetStageMetersPerUnit(stage, 1.0)
    world = UsdGeom.Xform.Define(stage, "/World")
    stage.SetDefaultPrim(world.GetPrim())
    UsdPhysics.Scene.Define(stage, "/World/PhysicsScene").CreateGravityMagnitudeAttr(9.81)

    looks = "/World/Looks"
    steel = UsdShade.Material.Define(stage, f"{looks}/ShelfSteel")
    steel.GetPrim().GetReferences().AddReference(str(PARTS), "/Parts/Looks/Steel")
    top_mat = omnipbr(stage, f"{looks}/TableTop", (0.62, 0.50, 0.36), roughness=0.55)
    leg_mat = omnipbr(stage, f"{looks}/TableLeg", (0.18, 0.18, 0.19), roughness=0.35, metallic=0.8)
    floor_mat = omnipbr(stage, f"{looks}/Floor", (0.46, 0.46, 0.44), roughness=0.8)
    wall_mat = omnipbr(stage, f"{looks}/Wall", (0.78, 0.78, 0.75), roughness=0.9)

    for s in cell.shelves:
        add_shelf(stage, s, steel, parts_meta)
    add_table(stage, cell, top_mat, leg_mat)
    add_room(stage, floor_mat, wall_mat, cell)
    add_lights(stage, cell)
    stage.GetRootLayer().Save()
    return out


if __name__ == "__main__":
    ap = argparse.ArgumentParser()
    ap.add_argument("--cell", default=str(spec.CELL_JSON))
    ap.add_argument("--out", default=str(OUT))
    a = ap.parse_args()
    print("wrote", build(Path(a.cell), Path(a.out)))
