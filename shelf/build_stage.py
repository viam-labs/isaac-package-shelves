"""Build the cell's static USD stage from configs/cell.json.

Writes assets/generated/cell.usda: floor, room lights, every shelf (assembled from the
steel-shelving parts at its own width, depth, height and level heights), and the station
table. Collision comes from invisible boxes generated from the same spec the Viam
obstacles come from (shelf.spec.Shelf.obstacle_boxes), so the planner and the physics
see one geometry. The visible steel meshes carry no collision.

The arm, gripper, cameras and packages are NOT in this file: the erh:isaac-sim modules
spawn them from the Viam machine config.

    .venv/bin/python shelf/build_stage.py [--cell configs/cell.json]

Needs assets/authored/shelf_parts.usdc, which is not in the repo (it is cut from NVIDIA's
Isaac shelving asset): run shelf/extract_parts.py first.
"""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

from pxr import Gf, Sdf, Usd, UsdGeom, UsdLux, UsdPhysics, UsdShade

sys.path.insert(0, str(Path(__file__).resolve().parent))
import spec  # noqa: E402
import slats as slat_geom  # noqa: E402
import tags as tag_tex  # noqa: E402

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


def omnipbr_tex(stage, path, texture, roughness=0.6):
    mat = UsdShade.Material.Define(stage, path)
    sh = UsdShade.Shader.Define(stage, f"{path}/Shader")
    sh.SetSourceAsset(Sdf.AssetPath("OmniPBR.mdl"), "mdl")
    sh.SetSourceAssetSubIdentifier("OmniPBR", "mdl")
    sh.CreateInput("diffuse_texture", Sdf.ValueTypeNames.Asset).Set(Sdf.AssetPath(str(texture)))
    sh.CreateInput("reflection_roughness_constant", Sdf.ValueTypeNames.Float).Set(roughness)
    mat.CreateSurfaceOutput("mdl").ConnectToSource(sh.ConnectableAPI(), "out")
    return mat


def tag_quad(stage, path, tag, mat):
    """A tag's texture on a quad 0.3 mm proud of the slat end face (world mm in, metres out).
    Right is up x normal: the image reads correctly to someone facing the tag."""
    import numpy as np  # noqa: PLC0415
    n, u = np.array(tag["normal"], float), np.array(tag["up"], float)
    r = np.cross(u, n)
    c = np.array(tag["center_mm"], float) + 0.3 * n
    h = tag["size_mm"] / 2
    pts = [c - r * h - u * h, c + r * h - u * h, c + r * h + u * h, c - r * h + u * h]
    m = UsdGeom.Mesh.Define(stage, path)
    m.CreatePointsAttr([Gf.Vec3f(*(p * MM)) for p in pts])
    m.CreateFaceVertexCountsAttr([4])
    m.CreateFaceVertexIndicesAttr([0, 1, 2, 3])
    m.CreateNormalsAttr([Gf.Vec3f(*n)] * 4)
    m.CreateExtentAttr([Gf.Vec3f(*(np.min(pts, 0) * MM)), Gf.Vec3f(*(np.max(pts, 0) * MM))])
    st = UsdGeom.PrimvarsAPI(m).CreatePrimvar("st", Sdf.ValueTypeNames.TexCoord2fArray,
                                              UsdGeom.Tokens.vertex)
    st.Set([Gf.Vec2f(0, 0), Gf.Vec2f(1, 0), Gf.Vec2f(1, 1), Gf.Vec2f(0, 1)])
    bind(m.GetPrim(), mat)


def add_slats(stage, cell: spec.Cell, shelf: spec.Shelf, alu):
    """Each deck's slats: visible aluminium bars with a box collider each (shelf-local)."""
    root = f"/World/Shelves/{shelf.name.replace('-', '_')}"
    for sl in slat_geom.shelf_slats(cell, shelf):
        lab = sl["label"].replace("-", "_")
        box_mesh(stage, f"{root}/Slats/{lab}", sl["center"], sl["dims"], alu)
        collider_box(stage, f"{root}/Colliders/{lab}", sl["center"], sl["dims"])


def add_staging(stage, cell: spec.Cell, alu, stand_mat, rail_mat, belt_mat, frame_mat):
    st = slat_geom.staging(cell)
    if not st:
        return
    root = "/World/Staging"
    UsdGeom.Xform.Define(stage, root)
    for sl in st["slats"]:
        lab = sl["label"].replace("-", "_")
        box_mesh(stage, f"{root}/{lab}", sl["center"], sl["dims"], alu)
        collider_box(stage, f"{root}/{lab}_collider", sl["center"], sl["dims"])
    for b, mat in ((st["rail"], rail_mat), (st["stand"], stand_mat)):
        lab = b["label"].replace("-", "_")
        box_mesh(stage, f"{root}/{lab}", b["center"], b["dims"], mat)
        collider_box(stage, f"{root}/{lab}_collider", b["center"], b["dims"])
    f = slat_geom.infeed(cell)
    if f:
        for b, mat in ((f["belt"], belt_mat), (f["frame"], frame_mat)):
            lab = b["label"].replace("-", "_")
            box_mesh(stage, f"/World/Infeed/{lab}", b["center"], b["dims"], mat)
            collider_box(stage, f"/World/Infeed/{lab}_collider", b["center"], b["dims"])


def add_tags(stage, cell: spec.Cell):
    for t in tag_tex.build(cell):
        mat = omnipbr_tex(stage, f"/World/Looks/Tags/tag_{t['id']:03d}", t["png"])
        tag_quad(stage, f"/World/Tags/tag_{t['id']:03d}", t, mat)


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
    # the hallway's other side: a wall facing the shelves, where the hall cameras hang
    hw = cell.extras.get("hallway")
    if hw:
        ox, top = float(hw["opposite_wall_x_mm"]) * MM, float(hw.get("wall_height_mm", 3000.0)) * MM
        ow = UsdGeom.Mesh.Define(stage, "/World/Room/OppositeWall")
        ow.CreatePointsAttr([(ox, -size, 0), (ox, size, 0), (ox, size, top), (ox, -size, top)])
        ow.CreateFaceVertexCountsAttr([4])
        ow.CreateFaceVertexIndicesAttr([0, 1, 2, 3])
        ow.CreateNormalsAttr([(1, 0, 0)] * 4)
        ow.CreateExtentAttr([Gf.Vec3f(ox, -size, 0), Gf.Vec3f(ox, size, top)])
        bind(ow.GetPrim(), wall_mat)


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
    if not PARTS.exists():
        raise SystemExit(f"{PARTS} is missing: run shelf/extract_parts.py against your Isaac Sim "
                         "assets first (scripts/mirror_assets.py --list assets/mirror_list.txt fetches them)")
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

    alu = omnipbr(stage, f"{looks}/SlatAluminium", (0.74, 0.75, 0.77), roughness=0.32, metallic=0.85)
    for s in cell.shelves:
        add_shelf(stage, s, steel, parts_meta)
        if cell.extras.get("slats"):
            add_slats(stage, cell, s, alu)
    add_staging(stage, cell, alu,
                omnipbr(stage, f"{looks}/StagingStand", (0.20, 0.21, 0.23), roughness=0.5, metallic=0.4),
                omnipbr(stage, f"{looks}/StagingRail", (0.86, 0.66, 0.12), roughness=0.45),
                omnipbr(stage, f"{looks}/Belt", (0.05, 0.05, 0.05), roughness=0.85),
                omnipbr(stage, f"{looks}/BeltFrame", (0.55, 0.56, 0.58), roughness=0.35, metallic=0.8))
    if cell.extras.get("slats") or cell.extras.get("staging"):
        add_tags(stage, cell)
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
