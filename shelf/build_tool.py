"""The wrist tooling: the fork (fork_xarm850.stl), UFACTORY's RealSense bracket (MM0154) and
an Intel D435, as USD assets plus the colliders and planner boxes that go with them.

    .venv/bin/python shelf/build_tool.py [--cell configs/cell.json]

Writes:
  $PKGSHELF_DATA/generated/tool/fork_tool.usda  fork + bracket visuals, in Isaac's link6 frame (m)
  assets/generated/tool/rsd435.usda     a D435 body with its colour camera (laid out like
                                        Isaac's rsd455.usd: looks down +x, up +z, its left
                                        imager toward +y, the front glass at x = 0)
  assets/generated/tool/tool.json       colliders (link6 frame, m) and planner boxes (Viam
                                        end-effector frame, mm), the camera mount, the fork
                                        frame

Frames. Viam's end-effector frame (the xArm flange) has z along the tool; Isaac's link6 is
that frame turned 180 deg about z (measured, CLAUDE.md), so link6 = (-x, -y, z) of it.
Stack on the flange: the bracket plate (3 mm, z 0..3), then the fork plate (18 mm, z 3..21),
its tines on to z 251. The tines lie on the end-effector +x side of the flange axis, the
bracket's tab (and the camera on it) on the -x side: the tines below, the camera above, when
the tool is level with +x down. `cell.json` extras.tool.roll_deg turns the whole stack about
the tool axis.

Measured (docs/fork-infeed-plan.md section 0): the fork plate 186.2 x 80 x 18 with its
flange pattern centred at STL (x 0, z 40); tines 12 wide, 16 thick (STL z 0..16), centres at
STL x +-25.7 and +-77.1, from STL y -18 to -248. The bracket: a 3 mm plate, STEP y 0..3, its
tab along STEP +x, the D435's left imager 67.5 out along the tab, 23.1 along the tool axis,
17.5 across (Brandon's Onshape measurement).
"""
import json
import math
import sys
from pathlib import Path

import numpy as np
from pxr import Gf, Sdf, Usd, UsdGeom, UsdShade, Vt

REPO = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(REPO))
from shelf import spec  # noqa: E402

SRC = spec.AUTHORED / "tool"
OUT = spec.GENERATED / "tool"     # where gen_machine_config reads tool.json (honours PKGSHELF_DATA)

BRACKET_MM = 3.0          # bracket plate thickness (STEP)
FORK_PLATE_MM = 18.0      # fork plate thickness (STL y -18..0)
FORK_AXIS_Z = 40.0        # STL z of the flange axis on the fork plate (hole pattern centre)
TINE_X = (-77.1, -25.7, 25.7, 77.1)
TINE_W, TINE_T, TINE_TIP = 12.0, 16.0, 248.0
D435 = {"body_mm": (25.0, 90.0, 25.0),   # depth (along the view), width, height
        "left_imager_y_mm": 17.5,         # from the body centre, toward the camera's left
        "rgb_y_mm": 32.5,                  # the colour lens: outboard of the left imager
        "depth_origin_behind_glass_mm": 4.2,
        "rgb": {"width": 1920, "height": 1080, "hfov_deg": 69.4}}
CAM_RADIAL_MM = 67.5      # camera centre along the bracket tab from the flange axis


def read_stl(path: Path) -> np.ndarray:
    pts = [[float(v) for v in ln.split()[1:]] for ln in open(path) if ln.strip().startswith("vertex")]
    return np.asarray(pts, dtype=float).reshape(-1, 3, 3)


def ee_to_link6(p):
    """Viam end-effector frame (mm) -> Isaac link6 (m)."""
    p = np.asarray(p, dtype=float)
    return np.stack([-p[..., 0], -p[..., 1], p[..., 2]], axis=-1) / 1000.0


def fork_stl_to_ee(p):
    """Fork STL (mm) -> end-effector (mm): STL +z (plate top) is EE -x, STL x is EE y,
    STL -y (the tines) is EE +z, the plate's back face on the bracket."""
    return np.stack([-(p[..., 2] - FORK_AXIS_Z), p[..., 0], BRACKET_MM - p[..., 1]], axis=-1)


def bracket_step_to_ee(p):
    """Bracket STEP (mm) -> end-effector (mm): the tab (STEP +x) toward EE -x, the plate's
    STEP y 0 face on the flange."""
    return np.stack([-p[..., 0], p[..., 2], p[..., 1]], axis=-1)


def material(stage, path, colour, roughness, metallic):
    mat = UsdShade.Material.Define(stage, path)
    sh = UsdShade.Shader.Define(stage, f"{path}/Shader")
    sh.CreateIdAttr("UsdPreviewSurface")
    sh.CreateInput("diffuseColor", Sdf.ValueTypeNames.Color3f).Set(Gf.Vec3f(*colour))
    sh.CreateInput("roughness", Sdf.ValueTypeNames.Float).Set(roughness)
    sh.CreateInput("metallic", Sdf.ValueTypeNames.Float).Set(metallic)
    mat.CreateSurfaceOutput().ConnectToSource(sh.ConnectableAPI(), "surface")
    return mat


def mesh(stage, path, tris_m: np.ndarray, mat):
    """A triangle soup as a USD mesh, vertices welded (to 1 um) so normals smooth per face."""
    flat = tris_m.reshape(-1, 3)
    key = np.round(flat * 1e6).astype(np.int64)
    uniq, idx = np.unique(key, axis=0, return_inverse=True)
    verts = uniq.astype(float) / 1e6
    m = UsdGeom.Mesh.Define(stage, path)
    m.CreatePointsAttr(Vt.Vec3fArray([Gf.Vec3f(*v) for v in verts]))
    m.CreateFaceVertexCountsAttr(Vt.IntArray([3] * len(tris_m)))
    m.CreateFaceVertexIndicesAttr(Vt.IntArray([int(i) for i in idx.ravel()]))
    m.CreateSubdivisionSchemeAttr("none")
    lo, hi = verts.min(0), verts.max(0)
    m.CreateExtentAttr([Gf.Vec3f(*lo), Gf.Vec3f(*hi)])
    UsdShade.MaterialBindingAPI.Apply(m.GetPrim()).Bind(mat)
    return m


def box_prim(stage, path, center, dims, mat):
    c = UsdGeom.Cube.Define(stage, path)
    c.CreateSizeAttr(1.0)
    c.CreateExtentAttr([Gf.Vec3f(-0.5, -0.5, -0.5), Gf.Vec3f(0.5, 0.5, 0.5)])
    x = UsdGeom.Xformable(c.GetPrim())
    x.AddTranslateOp().Set(Gf.Vec3d(*center))
    x.AddScaleOp().Set(Gf.Vec3f(*dims))
    UsdShade.MaterialBindingAPI.Apply(c.GetPrim()).Bind(mat)


def roll(p_ee, deg):
    """Turn EE points about the tool axis."""
    a = math.radians(deg)
    c, s = math.cos(a), math.sin(a)
    p = np.asarray(p_ee, dtype=float)
    return np.stack([c * p[..., 0] - s * p[..., 1], s * p[..., 0] + c * p[..., 1], p[..., 2]], axis=-1)


def ee_boxes(roll_deg: float) -> list:
    """The tool as boxes in the end-effector frame (mm): what the planner and the colliders
    use. A roll other than a multiple of 90 deg would need oriented boxes; refused."""
    if roll_deg % 90:
        raise SystemExit("tool.roll_deg must be a multiple of 90")
    r = lambda v: roll(np.asarray(v, dtype=float), roll_deg)  # noqa: E731
    swap = (roll_deg // 90) % 2 == 1

    def dims(d):
        return [d[1], d[0], d[2]] if swap else list(d)
    plate_c = [0.0, 0.0, BRACKET_MM + FORK_PLATE_MM / 2]
    out = [{"label": "fork-plate", "center_mm": r(plate_c).tolist(),
            "dims_mm": dims([80.0, 186.2, FORK_PLATE_MM])}]
    tine_len = TINE_TIP - FORK_PLATE_MM
    for i, x in enumerate(TINE_X):
        c = [FORK_AXIS_Z - TINE_T / 2, x, BRACKET_MM + FORK_PLATE_MM + tine_len / 2]
        out.append({"label": f"fork-tine-{i}", "center_mm": r(c).tolist(),
                    "dims_mm": dims([TINE_T, TINE_W, tine_len])})
    d, w, h = D435["body_mm"]
    cam_c = [-CAM_RADIAL_MM, 0.0, BRACKET_MM + d / 2]
    out.append({"label": "wrist-cam-body", "center_mm": r(cam_c).tolist(), "dims_mm": dims([h, w, d])})
    return out


def build_d435(path: Path):
    st = Usd.Stage.CreateNew(str(path))
    UsdGeom.SetStageMetersPerUnit(st, 1.0)
    UsdGeom.SetStageUpAxis(st, UsdGeom.Tokens.z)
    root = UsdGeom.Xform.Define(st, "/Root")
    st.SetDefaultPrim(root.GetPrim())
    UsdGeom.Xform.Define(st, "/Root/RSD435")
    alu = material(st, "/Root/RSD435/Looks/Housing", (0.62, 0.63, 0.65), 0.35, 0.8)
    face = material(st, "/Root/RSD435/Looks/Face", (0.02, 0.02, 0.02), 0.15, 0.0)
    glass = material(st, "/Root/RSD435/Looks/Lens", (0.05, 0.06, 0.09), 0.05, 0.3)
    d, w, h = (v / 1000 for v in D435["body_mm"])
    # the body: a box with rounded ends (capsule-ish: a box plus two end cylinders)
    box_prim(st, "/Root/RSD435/Visual/body", (-d / 2, 0, 0), (d, w - h, h), alu)
    for side, y in (("l", (w - h) / 2), ("r", -(w - h) / 2)):
        cyl = UsdGeom.Cylinder.Define(st, f"/Root/RSD435/Visual/end_{side}")
        cyl.CreateAxisAttr("X")
        cyl.CreateRadiusAttr(h / 2)
        cyl.CreateHeightAttr(d)
        cyl.CreateExtentAttr([Gf.Vec3f(-d / 2, -h / 2, -h / 2), Gf.Vec3f(d / 2, h / 2, h / 2)])
        UsdGeom.Xformable(cyl.GetPrim()).AddTranslateOp().Set(Gf.Vec3d(-d / 2, y, 0))
        UsdShade.MaterialBindingAPI.Apply(cyl.GetPrim()).Bind(alu)
    # the front: a black glass faceplate over nearly the whole face (rounded ends kept
    # aluminium), and behind it, seen from the front left to right: right IR imager,
    # IR projector, left IR imager, RGB camera (the colour lens is OUTBOARD of the left
    # imager: the datasheet's depth-to-colour extrinsic is +15 mm along the depth x axis)
    box_prim(st, "/Root/RSD435/Visual/face", (0.0005, 0, 0), (0.001, w - h * 0.5, h * 0.84), face)
    li = D435["left_imager_y_mm"] / 1000
    rim = material(st, "/Root/RSD435/Looks/Rim", (0.25, 0.25, 0.27), 0.3, 0.7)
    proj = material(st, "/Root/RSD435/Looks/Projector", (0.12, 0.05, 0.05), 0.2, 0.2)
    rgbm = material(st, "/Root/RSD435/Looks/RGB", (0.03, 0.04, 0.10), 0.05, 0.4)
    lenses = {"left_ir": (li, 0.0035, glass), "right_ir": (li - 0.050, 0.0035, glass),
              "projector": (li - 0.025, 0.0042, proj), "rgb": (D435["rgb_y_mm"] / 1000, 0.0038, rgbm)}
    for name, (y, r, mat) in lenses.items():
        for part, rr, dx, m in (("rim", r + 0.0012, 0.0011, rim), ("glass", r, 0.0014, mat)):
            cyl = UsdGeom.Cylinder.Define(st, f"/Root/RSD435/Visual/{name}_{part}")
            cyl.CreateAxisAttr("X")
            cyl.CreateRadiusAttr(rr)
            cyl.CreateHeightAttr(0.0004)
            cyl.CreateExtentAttr([Gf.Vec3f(-0.0002, -rr, -rr), Gf.Vec3f(0.0002, rr, rr)])
            UsdGeom.Xformable(cyl.GetPrim()).AddTranslateOp().Set(Gf.Vec3d(dx, y, 0))
            UsdShade.MaterialBindingAPI.Apply(cyl.GetPrim()).Bind(m)
    # the colour camera: USD cameras look down -z with +y up; turn that onto +x, +z up
    cam = UsdGeom.Camera.Define(st, "/Root/RSD435/Camera_Color")
    rgb = D435["rgb"]
    ha = 3.896
    focal = ha / (2 * math.tan(math.radians(rgb["hfov_deg"]) / 2))
    cam.CreateFocalLengthAttr(focal)
    cam.CreateHorizontalApertureAttr(ha)
    cam.CreateVerticalApertureAttr(ha * rgb["height"] / rgb["width"])
    cam.CreateClippingRangeAttr(Gf.Vec2f(0.01, 100.0))
    x = UsdGeom.Xformable(cam.GetPrim())
    x.AddTranslateOp().Set(Gf.Vec3d(0.0, lenses["rgb"][0], 0.0))
    # -z -> +x and +y -> +z: rotate -90 about y then -90 about x (as rsd455's colour camera)
    x.AddOrientOp().Set(Gf.Quatf(0.5, 0.5, -0.5, -0.5))
    st.GetRootLayer().Save()
    return focal


def build(cell_path: Path = spec.CELL_JSON):
    cell = spec.load(cell_path)
    tool_cfg = cell.extras.get("tool", {})
    roll_deg = float(tool_cfg.get("roll_deg", 0.0))
    OUT.mkdir(parents=True, exist_ok=True)

    st = Usd.Stage.CreateNew(str(OUT / "fork_tool.usda"))
    UsdGeom.SetStageMetersPerUnit(st, 1.0)
    UsdGeom.SetStageUpAxis(st, UsdGeom.Tokens.z)
    root = UsdGeom.Xform.Define(st, "/Tool")
    st.SetDefaultPrim(root.GetPrim())
    fork_mat = material(st, "/Tool/Looks/Fork", (0.70, 0.71, 0.73), 0.35, 0.85)
    br_mat = material(st, "/Tool/Looks/Bracket", (0.16, 0.16, 0.17), 0.45, 0.6)
    fork = fork_stl_to_ee(read_stl(SRC / "fork_xarm850.stl"))
    mesh(st, "/Tool/fork", ee_to_link6(roll(fork, roll_deg)), fork_mat)
    # UFACTORY's bracket CAD isn't redistributed here: download MM0154 (the RealSense
    # camera stand) from UFACTORY and save it as assets/authored/tool/ufactory_camera_stand_MM0154.stl
    # (assets/authored/tool/step2stl.py converts the STEP). Without it the tool has no bracket visual; its
    # colliders and planner boxes don't depend on it.
    br_stl = SRC / "ufactory_camera_stand_MM0154.stl"
    if br_stl.exists():
        br = bracket_step_to_ee(read_stl(br_stl))
        mesh(st, "/Tool/bracket", ee_to_link6(roll(br, roll_deg)), br_mat)
    else:
        print(f"{br_stl} missing: building the tool without the bracket visual")
    st.GetRootLayer().Save()

    focal = build_d435(OUT / "rsd435.usda")

    boxes = ee_boxes(roll_deg)
    colliders = []
    for b in boxes:
        c = ee_to_link6(b["center_mm"]).tolist()
        colliders.append({"label": b["label"], "center_m": c,
                          "dims_m": [v / 1000 for v in (b["dims_mm"][0], b["dims_mm"][1], b["dims_mm"][2])]})
    # the camera asset's origin is the centre of its front glass: on the tab, the body's
    # back on the bracket plate
    d = D435["body_mm"][0]
    cam_front_ee = roll(np.array([-CAM_RADIAL_MM, 0.0, BRACKET_MM + d]), roll_deg)
    rgb_ee = roll(np.array([-CAM_RADIAL_MM, D435["rgb_y_mm"], BRACKET_MM + d]), roll_deg)
    # the fork frame: tine top, centred across the tines, mid-tine (115 mm past the plate)
    fork_frame = roll(np.array([FORK_AXIS_Z - TINE_T, 0.0, BRACKET_MM + FORK_PLATE_MM + 115.0]), roll_deg)
    mass = float(tool_cfg.get("mass_kg", 1.17))
    out = {
        "_doc": "generated by shelf/build_tool.py; colliders in Isaac link6 (m), boxes in the Viam end-effector frame (mm)",
        "roll_deg": roll_deg,
        "usd": str(OUT / "fork_tool.usda"),
        "camera_usd": str(OUT / "rsd435.usda"),
        "camera_prim": "RSD435/Camera_Color",
        "camera_focal_mm": focal,
        "camera_front_ee_mm": cam_front_ee.tolist(),
        "camera_rgb_ee_mm": rgb_ee.tolist(),
        "camera_body_local_position_m": ee_to_link6(cam_front_ee).tolist(),
        "colliders": colliders,
        "boxes_ee_mm": boxes,
        "mass_kg": mass,
        "fork_frame_ee_mm": fork_frame.tolist(),
        "tine_pitch_mm": TINE_X[2] - TINE_X[1],
        "tine_top_below_axis_mm": FORK_AXIS_Z - TINE_T,
        "tine_thickness_mm": TINE_T,
        "tine_length_mm": TINE_TIP - FORK_PLATE_MM,
        "plate_face_ee_z_mm": BRACKET_MM + FORK_PLATE_MM,
    }
    (OUT / "tool.json").write_text(json.dumps(out, indent=1))
    print("wrote", OUT, "boxes:", [(b["label"], [round(v, 1) for v in b["center_mm"]]) for b in boxes])


if __name__ == "__main__":
    import argparse
    ap = argparse.ArgumentParser()
    ap.add_argument("--cell", default=str(spec.CELL_JSON))
    build(Path(ap.parse_args().cell))
