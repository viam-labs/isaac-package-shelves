"""Generate the Viam machine config for the package-shelf cell from configs/cell.json.

Writes configs/machine.json (modules, components, services). Every pose comes from
shelf/spec.py, so editing a shelf's levels, adding a shelf, or moving the station to
another shelf is: edit cell.json, rebuild the stage, regenerate this, push.

Collision objects for the motion service are frame-system geometry on builtin fake
generic components: one anchor per shelf at its front-centre, with one child box per
post and level (Viam allows one geometry per frame); the table and the floor are boxes
too. The same boxes are the stage's colliders (shelf/build_stage.py).

    .venv/bin/python scripts/gen_machine_config.py [--mock] [--out configs/machine.json]
"""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

REPO = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(REPO / "shelf"))
import spec  # noqa: E402

ENGINE = Path.home() / "viam" / "wt-isaac-sim-xarm6"
ISAAC_PYTHON = Path.home() / "viam" / "isaac-arcade" / ".venv-isaac" / "bin" / "python"
# vendored from viam-modules/viam-ufactory-xarm (Apache-2.0), arm/xarm6_kinematics.json
XARM6_KINEMATICS = REPO / "assets" / "authored" / "xarm6_kinematics.json"

# Where things live on the machine that RUNS the cell. "local" is this workstation; "vm"
# is the GCP GPU VM set up by scripts/cloud_vm/ (everything under /opt/pkgshelf).
TARGETS = {
    "local": {"repo": REPO, "engine": ENGINE, "isaac_python": ISAAC_PYTHON},
    "vm": {"repo": Path("/opt/pkgshelf/isaac-package-shelf"),
           "engine": Path("/opt/pkgshelf/viam-isaac-sim"),
           "isaac_python": Path("/opt/pkgshelf/isaac-venv/bin/python")},
}
ARM_PRIM = "/World/arm"
D455_USD = REPO / "assets" / "mirror" / "Sensors" / "Intel" / "RealSense" / "rsd455.usd"


def ov_yaw(deg: float) -> dict:
    return {"type": "ov_degrees", "value": {"x": 0, "y": 0, "z": 1, "th": round(deg, 6)}}


def vec(v) -> dict:
    return {"x": round(v[0], 3), "y": round(v[1], 3), "z": round(v[2], 3)}


def box_geometry(dims, label) -> dict:
    return {"type": "box", "x": round(dims[0], 3), "y": round(dims[1], 3),
            "z": round(dims[2], 3), "label": label}


def fake(name, parent, translation, geometry=None, orientation=None) -> dict:
    frame = {"parent": parent, "translation": vec(translation)}
    if orientation:
        frame["orientation"] = orientation
    if geometry:
        frame["geometry"] = geometry
    return {"name": name, "api": "rdk:component:generic", "model": "rdk:builtin:fake",
            "attributes": {}, "frame": frame}


def obstacle_components(cell: spec.Cell) -> list:
    comps = []
    for s in cell.shelves:
        anchor = s.name
        fx, fy = s.front_center_mm
        comps.append(fake(anchor, "world", (fx, fy, 0.0), orientation=ov_yaw(s.yaw_deg)))
        for b in s.obstacle_boxes():
            comps.append(fake(f"{s.name}-{b['label']}", anchor, b["center"],
                              box_geometry(b["dims"], f"{s.name}-{b['label']}")))
    t = cell.table_box_mm()
    comps.append(fake("table", "world", t["center"], box_geometry(t["dims"], "table"),
                      ov_yaw(t["yaw_deg"])))
    comps.append(fake("floor", "world", (0.0, 0.0, -50.0),
                      box_geometry((8000.0, 8000.0, 100.0), "floor")))
    return comps


def package_props() -> list:
    pool_json = REPO / "assets" / "generated" / "packages" / "pool.json"
    if not pool_json.exists():
        return []
    sys.path.insert(0, str(REPO / "packages"))
    import stocker  # noqa: PLC0415

    pool = stocker.load_pool(pool_json)
    parks = stocker.park_positions(pool)
    return [{"name": s["name"], "type": "usd", "usd_path": s["usd"],
             "position": [v / 1000.0 for v in parks[s["name"]]]} for s in pool]


def build(cell: spec.Cell, mock: bool) -> dict:
    (ax, ay, az), arm_yaw = cell.arm_base_mm()
    stage = REPO / "assets" / "generated" / "cell.usda"
    tool = cell.extras.get("tool", {})
    cup_mm = float(tool.get("vacuum_length_mm", 48.0))
    tool_len_mm = 117.0 + cup_mm
    # The D455 hangs on the AS1200's case. Mount numbers are in Viam's end-effector frame
    # (gripper_mount); Isaac's link6 is that frame turned 180 deg about the tool axis
    # (measured, probes/frames_check.py: 26 configurations, <= 0.04 mm, OV (0,0,1,180)
    # throughout), so on the Isaac side x and y change sign.
    cam = cell.extras.get("wrist_cam", {})
    mount_mm = cam.get("mount_mm", [61.0, 0.0, 120.0])   # lens plane centre, Viam EE frame
    isaac_mount_m = [-mount_mm[0] / 1000, -mount_mm[1] / 1000, mount_mm[2] / 1000]
    # body box: 29 thick (across the case), 124 long, 26 deep along the tool, behind the lens
    # in the GRIPPER frame, which (like viam:ufactory:vacuum_gripper's) sits at the cup face
    cam_body = {"label": "wrist-cam-body",
                "center_mm": [mount_mm[0], mount_mm[1], mount_mm[2] - 13 - tool_len_mm],
                "dims_mm": [29.0, 124.0, 26.0]}

    components = [
        {
            "name": "sim-world", "api": "rdk:component:generic", "model": "erh:isaac-sim:world",
            "attributes": {
                "mock": mock, "headless": True, "livestream": False,
                "usd_stage": str(stage),
                "ground": {"kind": "none"},  # the stage authors its own floor + collider
                "boot_timeout_sec": 600,
                # The package pool, all parked on the floor behind the station at boot; the
                # stocker relabels and places them (packages/stocker.py).
                "props": package_props(),
            },
        },
        {
            "name": "arm", "api": "rdk:component:arm", "model": "erh:isaac-sim:arm",
            "attributes": {
                "world": "sim-world",
                "asset": "xarm6",
                # the asset table still supplies variants/kinematics; the USD itself is the
                # local mirror, so nothing streams from S3 while physics boots
                "usd_path": str(REPO / "assets" / "mirror" / "Robots" / "Ufactory" / "xarm6" / "xarm6.usd"),
                "prim_path": ARM_PRIM,
                "kinematics_url": XARM6_KINEMATICS.as_uri(),
                # The asset authors stiffness ~4e3 and damping ~2 (0.0 on joint 6): rings
                # rather than settles. Absolute values, as the UR5e cell learned; tuned by
                # measurement in probes/arm_settle.py.
                "drive_stiffness": 100000.0,
                "drive_damping": 1000.0,
                "drive_max_effort": 200.0,
                "joint_speed_deg_s": 60.0,
                # Tucked: flange ~114 mm in front of the base and ~600 mm above the table,
                # elbow behind the base. The USD's own drive targets hold joint 3 at -84,
                # which reaches 507 mm out - into the shelf.
                "home_joints_deg": cell.extras.get("home_joints_deg", [0, -60, -60, 0, 120, 0]),
                "joint_accel_deg_s2": 180.0,
                # The SVA allows +-359 on these three; unclamped, the planner winds them up.
                "joint_limits_deg": {"waist": [-180, 180], "forearm_rot": [-180, 180],
                                     "gripper_rot": [-180, 180]},
            },
            "frame": {"parent": "world", "translation": vec((ax, ay, az)),
                      "orientation": ov_yaw(arm_yaw)},
        },
        {
            "name": "gripper", "api": "rdk:component:gripper", "model": "erh:isaac-sim:gripper",
            "attributes": {
                "world": "sim-world",
                "model": "as1200",
                "parent_prim": f"{ARM_PRIM}/link6",
                # link6's +z is the tool axis on Isaac's xArm6 (measured: at zero joints
                # link6 is rotated 180 deg about x and the tool points down)
                "offset": [0.0, 0.0, tool_len_mm / 1000.0],
                "vacuum_length_mm": cup_mm,
                "extra_geometries": [cam_body],
            },
            # the cup face, as viam:ufactory:vacuum_gripper puts it
            "frame": {"parent": "arm", "translation": vec((0, 0, tool_len_mm))},
            # hangs off link6, which exists only once the arm has spawned
            "depends_on": ["arm"],
        },
        {
            "name": "wrist-cam", "api": "rdk:component:camera", "model": "erh:isaac-sim:camera",
            "attributes": {
                "world": "sim-world",
                "parent_prim": f"{ARM_PRIM}/link6",
                # Isaac's D455: its own colour camera (OV9782) is the wrist camera, so the
                # lens intrinsics and its offset inside the housing are the asset's.
                "body_usd": str(D455_USD),
                "body_camera": "RSD455/Camera_OmniVision_OV9782_Color",
                "body_local_position": isaac_mount_m,
                # the asset looks down its +x; -90 about y turns that onto link6's +z, and 180 about
                # z rolls it so the image is upright with the tool level at theta 0
                "body_local_orientation_rpy_deg": [0.0, -90.0, 180.0],
                "width": 1280, "height": 720,
            },
            # Measured from the stage, not assumed: probes/camera_frame.py writes it.
            "frame": {"parent": "arm", **cam.get("viam_frame", {"translation": vec(mount_mm)})},
            "depends_on": ["arm"],
        },
    ]
    # Overview camera: behind and above the table, looking at the shelf the station faces.
    s = cell.shelf(cell.station.shelf)
    tx, ty, _ = s.to_world((0.0, s.depth_mm / 2, 0.0))
    ex, ey, _ = s.to_world((-900.0, -1900.0, 0.0))
    components.append({
        "name": "overview-cam", "api": "rdk:component:camera", "model": "erh:isaac-sim:camera",
        "attributes": {"world": "sim-world", "position": [ex / 1000, ey / 1000, 1.9],
                       "target": [tx / 1000, ty / 1000, 0.85], "width": 1280, "height": 720,
                       "fov_deg": 60.0},
    })
    for name, pc in cell.extras.get("photo_cams", {}).items():
        components.append({
            "name": name, "api": "rdk:component:camera", "model": "erh:isaac-sim:camera",
            "attributes": {"world": "sim-world", "position": pc["position"], "target": pc["target"],
                           "width": 1920, "height": 1080, "fov_deg": pc.get("fov_deg", 60.0)},
        })
    components += obstacle_components(cell)
    return {
        "modules": [
            {"type": "local", "name": "isaac-sim", "executable_path": str(ENGINE / "run.sh"),
             "env": {"ISAAC_PYTHON": str(ISAAC_PYTHON)}},
            {"type": "local", "name": "package-shelf", "executable_path": str(REPO / "module" / "run.sh")},
        ],
        "components": components,
        "services": [
            {"name": "motion", "api": "rdk:service:motion", "model": "rdk:builtin:builtin"},
            {"name": "stocker", "api": "rdk:service:generic", "model": "viam-labs:package-shelf:stocker",
             "attributes": {"world": "sim-world", "restock_on_start": cell.extras.get("restock_on_start", 1),
                            "count": 12}},
        ],
    }


def retarget(obj, target: str):
    """Rewrite every local path in the config to where it lives on TARGET."""
    t = TARGETS[target]
    swaps = [(str(ISAAC_PYTHON), str(t["isaac_python"])), (str(ENGINE), str(t["engine"])),
             (str(REPO), str(t["repo"]))]
    if isinstance(obj, dict):
        return {k: retarget(v, target) for k, v in obj.items()}
    if isinstance(obj, list):
        return [retarget(v, target) for v in obj]
    if isinstance(obj, str):
        for a, b in swaps:
            if a in obj:
                return obj.replace(a, b)
    return obj


if __name__ == "__main__":
    ap = argparse.ArgumentParser()
    ap.add_argument("--cell", default=str(spec.CELL_JSON))
    ap.add_argument("--mock", action="store_true")
    ap.add_argument("--out", default=str(REPO / "configs" / "machine.json"))
    ap.add_argument("--target", choices=sorted(TARGETS), default="local",
                    help="where the cell runs: paths are rewritten for that host")
    a = ap.parse_args()
    cfg = retarget(build(spec.load(Path(a.cell)), a.mock), a.target)
    Path(a.out).write_text(json.dumps(cfg, indent=2) + "\n")
    print(f"wrote {a.out}: {len(cfg['components'])} components")
