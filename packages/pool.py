"""The package pool: every box and envelope the sim can stage, each its own USD.

Sizes, masses and colliders are fixed when the sim boots (PhysX does not reliably re-cook
a collider or recompute mass after a runtime rescale), so variety comes from the pool:
cartons are Isaac's scanned SM_CardBox assets at fixed uniform scales (uniform, so their
print and tape stay believable), envelopes and padded mailers are authored here. A
restock picks which slots go on a shelf, where, which way round, and relabels them.

Each package USD (assets/generated/packages/<slot>.usda), defaultPrim /Package:
  /Package                 rigid body, its mass
  /Package/Collider/Box    the exact box, guide purpose (never rendered), collides
  /Package/Visual          the carton reference (its own mesh colliders stripped) or the
                           authored envelope
  /Package/Label           the label decal: a quad 0.3 mm proud of the label face, its own
                           material (/Package/Looks/LabelMat), never a collider
Local frame: origin at the bottom centre, x across, y depth, z up. The label face is -y
(front) for cartons and +z (top) for envelopes and mailers, which lie flat.

    .venv/bin/python packages/pool.py   (usd-core provides pxr here)
"""

from __future__ import annotations

import json
import random
import sys
from dataclasses import asdict, dataclass
from pathlib import Path

HERE = Path(__file__).resolve().parent
REPO = HERE.parent
sys.path.insert(0, str(REPO / "shelf"))
import spec  # noqa: E402

OUT_DIR = spec.GENERATED / "packages"
POOL_JSON = OUT_DIR / "pool.json"
PROPS = spec.MIRROR / "Environments" / "Simple_Warehouse" / "Props"
MM = 0.001
LABEL_PROUD_MM = 0.3

# Native sizes (mm, x y z) of the carton assets, measured with pxr (PLAN.md).
CARTONS = {
    "SM_CardBoxA_01": (700.0, 500.0, 500.0),
    "SM_CardBoxB_01": (500.0, 500.0, 500.0),
    "SM_CardBoxC_01": (500.0, 500.0, 250.0),
    "SM_CardBoxD_04": (380.0, 250.0, 149.0),
}


@dataclass(frozen=True)
class Slot:
    name: str
    kind: str                 # small | medium | large | envelope | mailer
    dims_mm: tuple            # x, y, z of the collider
    mass_kg: float
    base: str                 # carton asset name, or "envelope"/"mailer"
    scale: float = 1.0        # cartons only, uniform
    visual_thickness_mm: float = 0.0   # flat mail: the visible thickness (collider is thicker)
    color: tuple = (0.0, 0.0, 0.0)     # flat mail colour
    label_stock: str = "4x6"
    label_face: str = "-y"


# The pool. Envelopes keep a 15 mm collision proxy (thin bodies tunnel at 1/60 s);
# mailers are thick enough to collide as drawn.
SPEC = [
    # name, kind, base, scale, mass
    ("carton_01", "small", "SM_CardBoxD_04", 0.60, 0.4),
    ("carton_02", "small", "SM_CardBoxD_04", 0.75, 0.6),
    ("carton_03", "small", "SM_CardBoxB_01", 0.30, 0.5),
    ("carton_04", "small", "SM_CardBoxC_01", 0.45, 0.7),
    ("carton_05", "small", "SM_CardBoxA_01", 0.30, 0.8),
    ("carton_06", "small", "SM_CardBoxD_04", 0.90, 0.9),
    ("carton_07", "medium", "SM_CardBoxD_04", 1.00, 1.2),
    ("carton_08", "medium", "SM_CardBoxB_01", 0.42, 1.5),
    ("carton_09", "medium", "SM_CardBoxC_01", 0.60, 1.4),
    ("carton_10", "medium", "SM_CardBoxA_01", 0.40, 1.8),
    ("carton_11", "medium", "SM_CardBoxC_01", 0.70, 2.0),
    ("carton_12", "medium", "SM_CardBoxD_04", 1.15, 2.2),
    ("carton_13", "large", "SM_CardBoxA_01", 0.50, 2.8),
    ("carton_14", "large", "SM_CardBoxB_01", 0.55, 3.2),
    ("carton_15", "large", "SM_CardBoxC_01", 0.85, 3.5),
    ("carton_16", "large", "SM_CardBoxA_01", 0.58, 4.0),
]
FLAT = [
    # name, kind, x, y, visual t, collider t, mass, colour
    ("envelope_01", "envelope", 241.0, 318.0, 4.0, 15.0, 0.08, (0.95, 0.94, 0.90)),
    ("envelope_02", "envelope", 241.0, 318.0, 6.0, 15.0, 0.15, (0.80, 0.68, 0.48)),
    ("envelope_03", "envelope", 229.0, 324.0, 5.0, 15.0, 0.10, (0.95, 0.94, 0.90)),
    ("envelope_04", "envelope", 165.0, 241.0, 3.0, 15.0, 0.05, (0.97, 0.97, 0.95)),
    ("envelope_05", "envelope", 254.0, 356.0, 8.0, 15.0, 0.20, (0.80, 0.68, 0.48)),
    ("envelope_06", "envelope", 165.0, 241.0, 3.0, 15.0, 0.05, (0.88, 0.80, 0.62)),
    ("mailer_01", "mailer", 250.0, 340.0, 30.0, 30.0, 0.30, (0.74, 0.58, 0.38)),
    ("mailer_02", "mailer", 280.0, 380.0, 40.0, 40.0, 0.45, (0.93, 0.93, 0.93)),
    ("mailer_03", "mailer", 220.0, 300.0, 25.0, 25.0, 0.20, (0.74, 0.58, 0.38)),
    ("mailer_04", "mailer", 300.0, 400.0, 35.0, 35.0, 0.40, (0.20, 0.32, 0.55)),
]


def slots() -> list:
    out = []
    for name, kind, base, scale, mass in SPEC:
        nx, ny, nz = CARTONS[base]
        dims = (round(nx * scale, 1), round(ny * scale, 1), round(nz * scale, 1))
        stock = "4x6" if dims[0] >= 165 and dims[2] >= 115 else "4x3"
        out.append(Slot(name, kind, dims, mass, base, scale, label_stock=stock, label_face="-y"))
    for name, kind, x, y, vt, ct, mass, colour in FLAT:
        out.append(Slot(name, kind, (x, y, ct), mass, kind, visual_thickness_mm=vt, color=colour,
                        label_stock="4x3", label_face="+z"))
    return out


def label_size_mm(slot: Slot):
    """The label's (width, height) on its face: the stock size, shrunk to fit with a margin."""
    from labels import STOCK_IN  # noqa: PLC0415

    w_in, h_in = STOCK_IN[slot.label_stock]
    w, h = w_in * 25.4, h_in * 25.4
    if slot.label_face == "-y":
        face_w, face_h = slot.dims_mm[0], slot.dims_mm[2]
    else:
        face_w, face_h = slot.dims_mm[0], slot.dims_mm[1]
    k = min(1.0, 0.85 * face_w / w, 0.85 * face_h / h)
    return w * k, h * k


def build_slot(slot: Slot, label_png: Path) -> Path:
    from pxr import Gf, Sdf, Usd, UsdGeom, UsdPhysics, UsdShade, Vt

    path = OUT_DIR / f"{slot.name}.usda"
    if path.exists():
        path.unlink()
    st = Usd.Stage.CreateNew(str(path))
    UsdGeom.SetStageUpAxis(st, UsdGeom.Tokens.z)
    UsdGeom.SetStageMetersPerUnit(st, 1.0)
    root = UsdGeom.Xform.Define(st, "/Package")
    st.SetDefaultPrim(root.GetPrim())
    UsdPhysics.RigidBodyAPI.Apply(root.GetPrim())
    UsdPhysics.MassAPI.Apply(root.GetPrim()).CreateMassAttr(float(slot.mass_kg))
    root.GetPrim().SetCustomDataByKey("package_slot", json.dumps(asdict(slot)))
    x, y, z = (v * MM for v in slot.dims_mm)

    # collider: the exact box
    col = UsdGeom.Xform.Define(st, "/Package/Collider")
    col.AddTranslateOp().Set(Gf.Vec3d(0, 0, z / 2))
    col.AddScaleOp().Set(Gf.Vec3f(x, y, z))
    cube = UsdGeom.Cube.Define(st, "/Package/Collider/Box")
    cube.CreateSizeAttr(1.0)
    cube.CreateExtentAttr([Gf.Vec3f(-0.5, -0.5, -0.5), Gf.Vec3f(0.5, 0.5, 0.5)])
    cube.CreatePurposeAttr(UsdGeom.Tokens.guide)
    UsdPhysics.CollisionAPI.Apply(cube.GetPrim())
    friction = UsdShade.Material.Define(st, "/Package/Looks/Friction")
    pm = UsdPhysics.MaterialAPI.Apply(friction.GetPrim())
    pm.CreateStaticFrictionAttr(0.8)
    pm.CreateDynamicFrictionAttr(0.6)
    pm.CreateRestitutionAttr(0.0)
    UsdShade.MaterialBindingAPI.Apply(cube.GetPrim()).Bind(
        friction, UsdShade.Tokens.weakerThanDescendants, "physics")

    def pbr(path_, colour=None, texture=None, roughness=0.75):
        mat = UsdShade.Material.Define(st, path_)
        sh = UsdShade.Shader.Define(st, f"{path_}/Shader")
        sh.SetSourceAsset(Sdf.AssetPath("OmniPBR.mdl"), "mdl")
        sh.SetSourceAssetSubIdentifier("OmniPBR", "mdl")
        if colour is not None:
            sh.CreateInput("diffuse_color_constant", Sdf.ValueTypeNames.Color3f).Set(Gf.Vec3f(*colour))
        if texture is not None:
            sh.CreateInput("diffuse_texture", Sdf.ValueTypeNames.Asset).Set(Sdf.AssetPath(str(texture)))
        sh.CreateInput("reflection_roughness_constant", Sdf.ValueTypeNames.Float).Set(roughness)
        mat.CreateSurfaceOutput("mdl").ConnectToSource(sh.ConnectableAPI(), "out")
        return mat

    # visual
    if slot.base in CARTONS:
        vis = UsdGeom.Xform.Define(st, "/Package/Visual")
        vis.AddScaleOp().Set(Gf.Vec3f(slot.scale, slot.scale, slot.scale))
        ref = st.DefinePrim("/Package/Visual/Carton")
        ref.GetReferences().AddReference(str(PROPS / f"{slot.base}.usd"))
        for prim in Usd.PrimRange(ref):  # the package's own box is its only collider
            for api in (UsdPhysics.CollisionAPI, UsdPhysics.MeshCollisionAPI,
                        UsdPhysics.RigidBodyAPI, UsdPhysics.MassAPI):
                if prim.HasAPI(api):
                    prim.RemoveAPI(api)
    else:
        vt = slot.visual_thickness_mm * MM
        vis = UsdGeom.Xform.Define(st, "/Package/Visual")
        vis.AddTranslateOp().Set(Gf.Vec3d(0, 0, vt / 2))
        vis.AddScaleOp().Set(Gf.Vec3f(x, y, vt))
        body = UsdGeom.Cube.Define(st, "/Package/Visual/Body")
        body.CreateSizeAttr(1.0)
        body.CreateExtentAttr([Gf.Vec3f(-0.5, -0.5, -0.5), Gf.Vec3f(0.5, 0.5, 0.5)])
        rough = 0.85 if slot.kind == "envelope" else 0.55
        UsdShade.MaterialBindingAPI.Apply(body.GetPrim()).Bind(
            pbr("/Package/Looks/Paper", colour=slot.color, roughness=rough))
        # The collider is thicker than the envelope; the envelope sits at the bottom of it.

    # label decal
    lw, lh = (v * MM for v in label_size_mm(slot))
    proud = LABEL_PROUD_MM * MM
    if slot.label_face == "-y":
        c = (0.0, -y / 2 - proud, z * 0.5)
        pts = [(-lw / 2, 0, -lh / 2), (lw / 2, 0, -lh / 2), (lw / 2, 0, lh / 2), (-lw / 2, 0, lh / 2)]
        normal = (0, -1, 0)
    else:
        top = (slot.visual_thickness_mm or slot.dims_mm[2]) * MM
        c = (0.0, 0.0, top + proud)
        # landscape across x, text reading from the front (-y) edge
        pts = [(-lw / 2, -lh / 2, 0), (lw / 2, -lh / 2, 0), (lw / 2, lh / 2, 0), (-lw / 2, lh / 2, 0)]
        normal = (0, 0, 1)
    lab = UsdGeom.Mesh.Define(st, "/Package/Label")
    lab.AddTranslateOp().Set(Gf.Vec3d(*c))
    lab.CreatePointsAttr([Gf.Vec3f(*p) for p in pts])
    lab.CreateFaceVertexCountsAttr([4])
    lab.CreateFaceVertexIndicesAttr([0, 1, 2, 3])
    lab.CreateNormalsAttr([Gf.Vec3f(*normal)] * 4)
    lab.CreateExtentAttr([Gf.Vec3f(*[min(p[i] for p in pts) for i in range(3)]),
                          Gf.Vec3f(*[max(p[i] for p in pts) for i in range(3)])])
    st_pv = UsdGeom.PrimvarsAPI(lab).CreatePrimvar(
        "st", Sdf.ValueTypeNames.TexCoord2fArray, UsdGeom.Tokens.vertex)
    st_pv.Set(Vt.Vec2fArray([(0, 0), (1, 0), (1, 1), (0, 1)]))
    UsdShade.MaterialBindingAPI.Apply(lab.GetPrim()).Bind(
        pbr("/Package/Looks/LabelMat", texture=label_png, roughness=0.7))
    st.GetRootLayer().Save()
    return path


def build(seed: int = 0) -> dict:
    sys.path.insert(0, str(HERE))
    import labels  # noqa: PLC0415

    OUT_DIR.mkdir(parents=True, exist_ok=True)
    rng = random.Random(seed)
    roster = labels.load_roster()
    boot_labels = spec.GENERATED / "labels" / "boot"
    pool = {"slots": [], "seed": seed}
    for i, slot in enumerate(slots()):
        data = labels.draw_label_data(rng, roster, f"PKG-B{i:03d}", slot.label_stock)
        png = labels.write_label(data, boot_labels)
        usd = build_slot(slot, png)
        pool["slots"].append({**asdict(slot), "usd": str(usd),
                              "label_shader": "Looks/LabelMat/Shader",
                              "label_mm": [round(v, 1) for v in label_size_mm(slot)]})
    POOL_JSON.write_text(json.dumps(pool, indent=1))
    return pool


if __name__ == "__main__":
    p = build()
    print(f"wrote {len(p['slots'])} package USDs to {OUT_DIR}")
    for s in p["slots"]:
        print(f"  {s['name']:12s} {s['kind']:8s} {s['dims_mm']} {s['mass_kg']} kg label {s['label_mm']}")
