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
import math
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
    # added for cluttered piles (training run 2): more sizes, more of the small ones
    ("carton_17", "small", "SM_CardBoxD_04", 0.5, 0.3),
    ("carton_18", "small", "SM_CardBoxB_01", 0.25, 0.3),
    ("carton_19", "small", "SM_CardBoxC_01", 0.38, 0.5),
    ("carton_20", "small", "SM_CardBoxA_01", 0.25, 0.4),
    ("carton_21", "small", "SM_CardBoxD_04", 0.68, 0.6),
    ("carton_22", "medium", "SM_CardBoxB_01", 0.36, 1.0),
    ("carton_23", "medium", "SM_CardBoxC_01", 0.52, 1.2),
    ("carton_24", "medium", "SM_CardBoxA_01", 0.34, 1.1),
    ("carton_25", "medium", "SM_CardBoxD_04", 0.85, 0.9),
    ("carton_26", "large", "SM_CardBoxC_01", 0.78, 2.6),
    ("carton_27", "large", "SM_CardBoxB_01", 0.5, 2.9),
    ("carton_28", "medium", "SM_CardBoxD_04", 1.05, 1.5),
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
    ("envelope_07", "envelope", 241.0, 318.0, 4.0, 15.0, 0.07, (0.96, 0.95, 0.92)),
    ("envelope_08", "envelope", 229.0, 324.0, 6.0, 15.0, 0.12, (0.82, 0.70, 0.50)),
    ("envelope_09", "envelope", 165.0, 241.0, 3.0, 15.0, 0.05, (0.92, 0.88, 0.80)),
    ("envelope_10", "envelope", 254.0, 356.0, 9.0, 15.0, 0.25, (0.78, 0.66, 0.46)),
    ("envelope_11", "envelope", 190.0, 260.0, 4.0, 15.0, 0.06, (0.97, 0.97, 0.97)),
    ("envelope_12", "envelope", 241.0, 318.0, 5.0, 15.0, 0.10, (0.70, 0.78, 0.86)),
    ("mailer_05", "mailer", 250.0, 340.0, 30.0, 30.0, 0.30, (0.93, 0.93, 0.93)),
    ("mailer_06", "mailer", 200.0, 280.0, 25.0, 25.0, 0.20, (0.74, 0.58, 0.38)),
    ("mailer_07", "mailer", 320.0, 420.0, 40.0, 40.0, 0.50, (0.85, 0.20, 0.25)),
    ("mailer_08", "mailer", 240.0, 320.0, 30.0, 30.0, 0.25, (0.20, 0.20, 0.22)),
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


def build_slot(slot: Slot, blank_png: Path, tint=None, desat: float = 0.0) -> Path:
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

    def pbr_opacity(path_, texture, roughness):
        """A decal material: colour and coverage both from the texture's RGBA, so a torn
        label shows the carton through the tear and clear tape shows what is under it."""
        mat = UsdShade.Material.Define(st, path_)
        sh = UsdShade.Shader.Define(st, f"{path_}/Shader")
        sh.SetSourceAsset(Sdf.AssetPath("OmniPBR.mdl"), "mdl")
        sh.SetSourceAssetSubIdentifier("OmniPBR", "mdl")
        tex = Sdf.AssetPath(str(texture))
        sh.CreateInput("diffuse_texture", Sdf.ValueTypeNames.Asset).Set(tex)
        sh.CreateInput("enable_opacity", Sdf.ValueTypeNames.Bool).Set(True)
        sh.CreateInput("enable_opacity_texture", Sdf.ValueTypeNames.Bool).Set(True)
        sh.CreateInput("opacity_texture", Sdf.ValueTypeNames.Asset).Set(tex)
        sh.CreateInput("opacity_mode", Sdf.ValueTypeNames.Int).Set(0)   # mono_alpha
        sh.CreateInput("opacity_threshold", Sdf.ValueTypeNames.Float).Set(0.0)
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

    # decal slots: labels, stickers, tape, grime (see decal_layout)
    UsdGeom.Scope.Define(st, "/Package/Decals")
    for d in decal_layout(slot):
        _author_decal(st, d, blank_png, pbr_opacity)
    # carton shade: the scanned cartons are all one colour; a per-slot tint and
    # desaturation spreads them from pale to dark kraft
    if slot.base in CARTONS and tint is not None:
        for prim in Usd.PrimRange(st.GetPrimAtPath("/Package/Visual/Carton")):
            if prim.GetTypeName() == "Shader":
                sh = UsdShade.Shader(prim)
                if sh.GetInput("BaseColor_Tint"):
                    sh.GetInput("BaseColor_Tint").Set(Gf.Vec4f(*tint, 1.0))  # an RGBA input
                if sh.GetInput("Desaturation"):
                    sh.GetInput("Desaturation").Set(float(desat))
    st.GetRootLayer().Save()
    return path


# ---------------------------------------------------------------------------
# decal slots
# ---------------------------------------------------------------------------

# depth of each layer above its face (mm): grime on the board, labels on that, tape over all
GRIME_MM, LABEL_BASE_MM, LABEL_STEP_MM, TAPE_MM = 0.2, 0.4, 0.1, 1.2
FACES = {  # normal, u (right as you look at the face), v (up as you look at it)
    "front": ((0, -1, 0), (1, 0, 0), (0, 0, 1)),
    "back": ((0, 1, 0), (-1, 0, 0), (0, 0, 1)),
    "left": ((-1, 0, 0), (0, -1, 0), (0, 0, 1)),
    "right": ((1, 0, 0), (0, 1, 0), (0, 0, 1)),
    "top": ((0, 0, 1), (1, 0, 0), (0, 1, 0)),
}


def _face_box(slot: Slot, face: str):
    """Face width, height (mm) and its centre in the package frame (origin bottom centre)."""
    dx, dy, dz = slot.dims_mm
    top = slot.visual_thickness_mm or dz
    return {"front": (dx, dz, (0, -dy / 2, dz / 2)), "back": (dx, dz, (0, dy / 2, dz / 2)),
            "left": (dy, dz, (-dx / 2, 0, dz / 2)), "right": (dy, dz, (dx / 2, 0, dz / 2)),
            "top": (dx, dy, (0, 0, top))}[face]


def decal_layout(slot: Slot) -> list:
    """Every decal slot of a package: where it sits, how it is turned, what may go in it.
    role: label (shipping label or a sticker), tape, grime. Positions are fractions of the
    face; rot is the in-plane rotation (deg, counter-clockwise as you look at the face)."""
    from labels import STOCK_IN  # noqa: PLC0415

    sw, sh = (v * 25.4 for v in STOCK_IN[slot.label_stock])
    flat = slot.label_face == "+z"
    out = []

    def label_slot(name, face, fx, fy, rot, k, ship_ok=True):
        fw, fh, _ = _face_box(slot, face)
        w, h = (sh, sw) if abs(rot) % 180 == 90 else (sw, sh)   # the face extent it needs
        f = min(1.0, 0.85 * fw / w, 0.85 * fh / h) * k
        out.append({"name": name, "role": "label", "face": face, "fx": fx, "fy": fy, "rot": rot,
                    "w": sw * f, "h": sh * f, "ship_ok": ship_ok})

    def sticker_slot(name, face, fx, fy, rot, frac=0.38):
        fw, fh, _ = _face_box(slot, face)
        e = min(fw, fh) * frac
        out.append({"name": name, "role": "label", "face": face, "fx": fx, "fy": fy, "rot": rot,
                    "w": e * 1.4, "h": e, "ship_ok": False})

    if not flat:
        label_slot("F0", "front", 0.5, 0.5, 0, 1.0)
        label_slot("F1", "front", 0.42, 0.55, 12, 0.85)
        label_slot("F2", "front", 0.55, 0.5, -90, 0.9)
        label_slot("F3", "front", 0.5, 0.48, 180, 0.9)
        sticker_slot("F4", "front", 0.22, 0.75, -6)
        sticker_slot("F5", "front", 0.78, 0.25, 8)
        label_slot("T0", "top", 0.5, 0.45, 0, 0.9)
        sticker_slot("T1", "top", 0.3, 0.7, 25)
        label_slot("L0", "left", 0.5, 0.5, 0, 0.9)
        label_slot("R0", "right", 0.5, 0.5, 0, 0.9)
        fw, fh, _ = _face_box(slot, "top")
        out.append({"name": "TAPE_TOP", "role": "tape", "face": "top", "fx": 0.5, "fy": 0.5,
                    "rot": 90, "w": slot.dims_mm[1], "h": 48.0})
        fw, fh, _ = _face_box(slot, "front")
        out.append({"name": "TAPE_FRONT", "role": "tape", "face": "front", "fx": 0.5, "fy": 0.82,
                    "rot": 90, "w": 0.36 * fh, "h": 48.0})
        for face in ("front", "top", "left", "right"):
            fw, fh, _ = _face_box(slot, face)
            out.append({"name": f"G_{face.upper()}", "role": "grime", "face": face,
                        "fx": 0.5, "fy": 0.5, "rot": 0, "w": fw, "h": fh})
    else:
        label_slot("T0", "top", 0.5, 0.5, 0, 1.0)
        label_slot("T1", "top", 0.45, 0.55, 15, 0.85)
        label_slot("T2", "top", 0.5, 0.5, 180, 0.9)
        label_slot("T3", "top", 0.55, 0.45, -90, 0.8)
        sticker_slot("T4", "top", 0.25, 0.8, -10, 0.3)
        sticker_slot("T5", "top", 0.75, 0.2, 6, 0.3)
        out.append({"name": "TAPE_TOP", "role": "tape", "face": "top", "fx": 0.5, "fy": 0.15,
                    "rot": 0, "w": 0.7 * slot.dims_mm[0], "h": 40.0})
        fw, fh, _ = _face_box(slot, "top")
        out.append({"name": "G_TOP", "role": "grime", "face": "top", "fx": 0.5, "fy": 0.5,
                    "rot": 0, "w": fw, "h": fh})
    # depth order within a face: labels stack in slot order
    seq = {}
    for d in out:
        if d["role"] == "grime":
            d["off"] = GRIME_MM
        elif d["role"] == "tape":
            d["off"] = TAPE_MM
        else:
            n = seq.get(d["face"], 0)
            seq[d["face"]] = n + 1
            d["off"] = LABEL_BASE_MM + LABEL_STEP_MM * n
    # geometry in the package frame (mm): centre, unit u/v after rotation, normal
    for d in out:
        n, u, v = FACES[d["face"]]
        fw, fh, c = _face_box(slot, d["face"])
        a = math.radians(d["rot"])
        ur = [u[i] * math.cos(a) + v[i] * math.sin(a) for i in range(3)]
        vr = [-u[i] * math.sin(a) + v[i] * math.cos(a) for i in range(3)]
        centre = [c[i] + u[i] * (d["fx"] - 0.5) * fw + v[i] * (d["fy"] - 0.5) * fh + n[i] * d["off"]
                  for i in range(3)]
        d.update({"centre_mm": [round(x, 3) for x in centre], "u": [round(x, 6) for x in ur],
                  "v": [round(x, 6) for x in vr], "normal": list(n),
                  "shader": f"Decals/{d['name']}/Looks/Mat/Shader"})
    return out


def _author_decal(st, d, blank_png, pbr_opacity):
    from pxr import Gf, Sdf, UsdGeom, UsdShade, Vt

    path = f"/Package/Decals/{d['name']}"
    mesh = UsdGeom.Mesh.Define(st, f"{path}/Quad")
    c, u, v = d["centre_mm"], d["u"], d["v"]
    hw, hh = d["w"] / 2, d["h"] / 2
    pts = [[(c[i] + su * hw * u[i] + sv * hh * v[i]) * MM for i in range(3)]
           for su, sv in ((-1, -1), (1, -1), (1, 1), (-1, 1))]
    mesh.CreatePointsAttr([Gf.Vec3f(*p) for p in pts])
    mesh.CreateFaceVertexCountsAttr([4])
    mesh.CreateFaceVertexIndicesAttr([0, 1, 2, 3])
    mesh.CreateNormalsAttr([Gf.Vec3f(*d["normal"])] * 4)
    mesh.CreateExtentAttr([Gf.Vec3f(*[min(p[i] for p in pts) for i in range(3)]),
                           Gf.Vec3f(*[max(p[i] for p in pts) for i in range(3)])])
    pv = UsdGeom.PrimvarsAPI(mesh).CreatePrimvar("st", Sdf.ValueTypeNames.TexCoord2fArray,
                                                 UsdGeom.Tokens.vertex)
    pv.Set(Vt.Vec2fArray([(0, 0), (1, 0), (1, 1), (0, 1)]))
    rough = {"tape": 0.18, "grime": 0.9}.get(d["role"], 0.7)
    UsdShade.MaterialBindingAPI.Apply(mesh.GetPrim()).Bind(
        pbr_opacity(f"{path}/Looks/Mat", blank_png, rough))


def build(seed: int = 0) -> dict:
    sys.path.insert(0, str(HERE))
    from PIL import Image  # noqa: PLC0415

    OUT_DIR.mkdir(parents=True, exist_ok=True)
    rng = random.Random(seed)
    decal_dir = spec.GENERATED / "decals"
    decal_dir.mkdir(parents=True, exist_ok=True)
    blank = decal_dir / "blank.png"
    Image.new("RGBA", (4, 4), (0, 0, 0, 0)).save(blank)
    pool = {"slots": [], "seed": seed, "blank": str(blank)}
    for slot in slots():
        tint = (rng.uniform(0.82, 1.08), rng.uniform(0.78, 1.0), rng.uniform(0.7, 0.98))
        desat = rng.uniform(0.0, 0.35)
        usd = build_slot(slot, blank, tint, desat)
        pool["slots"].append({**asdict(slot), "usd": str(usd), "decals": decal_layout(slot),
                              "tint": [round(t, 3) for t in tint], "desaturation": round(desat, 3)})
    POOL_JSON.write_text(json.dumps(pool, indent=1))
    return pool


if __name__ == "__main__":
    p = build()
    print(f"wrote {len(p['slots'])} package USDs to {OUT_DIR}")
    for s in p["slots"]:
        print(f"  {s['name']:12s} {s['kind']:8s} {s['dims_mm']} {s['mass_kg']} kg, {len(s['decals'])} decal slots")
