"""Generate the Viam machine config for the package-shelf cell from configs/cell.json.

Writes configs/machine.json (modules, components, services; gitignored: it holds this
host's paths; --target vm / registry write the committed machine-vm / machine-registry
configs). Every pose comes from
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
import math
import os
import json
import sys
from pathlib import Path

REPO = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(REPO / "shelf"))
import spec  # noqa: E402
import slats as slat_geom  # noqa: E402

# a viam-isaac-sim checkout with camera noise (viam-modules/viam-isaac-sim#101); PKGSHELF_ENGINE overrides
ENGINE = Path(os.environ.get("PKGSHELF_ENGINE") or Path.home() / "viam" / "wt-isaac-sim-xarm6")
# viamrobotics/package-buddy: the shelf sweep (behavior tree) and hall_watch run there;
# PKGSHELF_PACKAGE_BUDDY overrides
PKG_BUDDY = Path(os.environ.get("PKGSHELF_PACKAGE_BUDDY") or Path.home() / "viam" / "package-buddy")
# The local Isaac 6.1 interpreter. PKGSHELF_ISAAC_PYTHON overrides it: the arcade venv's
# viam-sdk is 0.80 and the engine needs 0.82, so locally an overlay venv
# (.scratch/venv-isaac: viam-sdk 0.82 over the arcade's site-packages) stands in.
ISAAC_PYTHON = Path(os.environ.get("PKGSHELF_ISAAC_PYTHON")
                    or Path.home() / "viam" / "isaac-arcade" / ".venv-isaac" / "bin" / "python")
# vendored from viam-modules/viam-ufactory-xarm (Apache-2.0), arm/xarm6_kinematics.json
XARM6_KINEMATICS = REPO / "assets" / "authored" / "xarm6_kinematics.json"

# Where things live on the machine that RUNS the cell. "local" is this workstation; "vm"
# is the GCP GPU VM set up by scripts/cloud_vm/ (everything under /opt/pkgshelf).
TARGETS = {
    "local": {"repo": REPO, "data": spec.DATA, "engine": ENGINE, "isaac_python": ISAAC_PYTHON,
              "package_buddy": PKG_BUDDY},
    # deploy.sh builds the assets in the repo copy's default data dir (no PKGSHELF_DATA)
    "vm": {"repo": Path("/opt/pkgshelf/isaac-package-shelf"),
           "data": Path("/opt/pkgshelf/isaac-package-shelf/assets"),
           "engine": Path("/opt/pkgshelf/viam-isaac-sim"),
           "package_buddy": Path("/opt/pkgshelf/package-buddy"),
           "isaac_python": Path("/opt/pkgshelf/isaac-venv/bin/python")},
}
ARM_PRIM = "/World/arm"
D455_USD = spec.MIRROR / "Sensors" / "Intel" / "RealSense" / "rsd455.usd"
# the engine module's model namespace: PKGSHELF_ENGINE_NS for an engine build that registers
# its models under another one (viam-modules/viam-isaac-sim branches use viam-labs:isaac-sim)
ENGINE_NS = os.environ.get("PKGSHELF_ENGINE_NS") or "build-on-viam-remote:isaac-sim"
CELL_NS = "build-on-viam-remote:package-shelf"
# mailroom ground-truth mode (opt-in, --mailroom-ground-truth perception[,reader]); empty = off.
# Only the simulator's own mailroom service has it (--sweep mailroom).
MAILROOM_GROUND_TRUTH = []
# Which service runs the sweep: "package-buddy" (viam:package-buddy, the robot's module) or
# "mailroom" (this repo's mailroom/service_viam.py, with ground-truth mode)
SWEEP = "package-buddy"
PB_NS = "viam:package-buddy"
# the gen1 detectors (docs/training-runs.md), served by tflite_cpu + mlmodel vision; None = off
VISION_VERSION = "gen1"
ORG_ID = "cc9e8c93-0789-4621-97f2-956b3a448621"
WRIST_LAMP_INTENSITY = 15000.0   # the wrist's own light: a shelf bay under the deck above is dark
# Registry versions the "registry" target pins (unlisted prereleases under build-on-viam-remote)
REGISTRY_VERSIONS = {"isaac-sim": "0.1.0-rc3", "package-shelf": "0.1.0-rc3"}
VM_DATA = Path("/opt/pkgshelf/data")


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
        # the slats: one box each on the decks the fork works (the tines are planned into
        # the gaps between them), one bed box per deck elsewhere
        if cell.extras.get("slats"):
            fine = set(cell.extras["slats"].get("fine_levels", [])) if s.name == cell.station.shelf else set()
            sl = slat_geom.shelf_slats(cell, s)
            for lv in range(1, len(s.levels_mm) + 1):
                deck = [b for b in sl if b["level"] == lv]
                if lv in fine:
                    for b in deck:
                        comps.append(fake(f"{s.name}-{b['label']}", anchor, b["center"],
                                          box_geometry(b["dims"], f"{s.name}-{b['label']}")))
                else:
                    xs = [b["center"][0] for b in deck]
                    w = max(xs) - min(xs) + deck[0]["dims"][0]
                    c = [(max(xs) + min(xs)) / 2, deck[0]["center"][1], deck[0]["center"][2]]
                    comps.append(fake(f"{s.name}-slatbed-{lv}", anchor, c,
                                      box_geometry([w, deck[0]["dims"][1], deck[0]["dims"][2]],
                                                   f"{s.name}-slatbed-{lv}")))
    st = slat_geom.staging(cell)
    if st:
        for b in st["slats"] + [st["rail"], st["stand"]]:
            comps.append(fake(b["label"], "world", b["center"], box_geometry(b["dims"], b["label"])))
    fd = slat_geom.infeed(cell)
    if fd:
        for b in (fd["belt"], fd["frame"]):
            comps.append(fake(b["label"], "world", b["center"], box_geometry(b["dims"], b["label"])))
    t = cell.table_box_mm()
    comps.append(fake("table", "world", t["center"], box_geometry(t["dims"], "table"),
                      ov_yaw(t["yaw_deg"])))
    comps.append(fake("floor", "world", (0.0, 0.0, -50.0),
                      box_geometry((8000.0, 8000.0, 100.0), "floor")))
    return comps


def package_props() -> list:
    pool_json = spec.GENERATED / "packages" / "pool.json"
    if not pool_json.exists():
        return []
    sys.path.insert(0, str(REPO / "packages"))
    import stocker  # noqa: PLC0415

    pool = stocker.load_pool(pool_json)
    parks = stocker.park_positions(pool)
    return [{"name": s["name"], "type": "usd", "usd_path": s["usd"],
             "position": [v / 1000.0 for v in parks[s["name"]]]} for s in pool]


def person_props(cell: spec.Cell) -> list:
    """The `person` who stands in the hallway while putting or taking a package
    (packages/people.py): a kinematic dark box, parked out of view."""
    if not cell.extras.get("hallway"):
        return []
    sys.path.insert(0, str(REPO / "packages"))
    import people  # noqa: PLC0415

    return [people.person_prop()]


def inspect_props(cell: spec.Cell) -> list:
    """The inspection camera's post and its clamp on the table, as fixed dark parts (the
    frame system has them as one keep-out box)."""
    ins = cell.extras.get("inspect")
    if not ins:
        return []
    out = []
    for name, key, colour in (("inspect_post", "post_mm", [0.55, 0.56, 0.58]),
                              ("inspect_clamp", "clamp_mm", [0.12, 0.12, 0.13])):
        b = ins[key]
        out.append({"name": name, "type": "cube", "size": 1.0, "fixed": True,
                    "position": [v / 1000.0 for v in b["center"]],
                    "scale": [v / 1000.0 for v in b["dims"]], "color": colour})
    return out


TOOL_JSON = spec.GENERATED / "tool" / "tool.json"


def fork_tool(cell: spec.Cell):
    """The fork + bracket + D435 (shelf/build_tool.py), or None for the vacuum cell."""
    if cell.extras.get("tool", {}).get("kind") != "fork":
        return None
    if not TOOL_JSON.exists():
        raise SystemExit(f"{TOOL_JSON} missing: run shelf/build_tool.py")
    return json.loads(TOOL_JSON.read_text())


def fork_components(cell: spec.Cell, t: dict) -> list:
    """The fork as a gripper (frame at the tine top, centred, mid-tine) and the D435 on
    UFACTORY's bracket as the wrist camera."""
    f = t["fork_frame_ee_mm"]
    boxes = [{"label": b["label"], "center_mm": [round(c - o, 2) for c, o in zip(b["center_mm"], f)],
              "dims_mm": b["dims_mm"]} for b in t["boxes_ee_mm"]]
    # load rays: 1 mm above each tine's top face, looking up (EE -x is link6 +x), at the
    # root, middle and tip of the tine
    rays = []
    for b in t["boxes_ee_mm"]:
        if not b["label"].startswith("fork-tine"):
            continue
        cx, cy, cz = b["center_mm"]
        # 0.5 mm above the tine top, 2 mm long: a package resting on the tines, not one set
        # down on the slats 4.4 mm above them (the release check after lowering needs that)
        top = cx - b["dims_mm"][0] / 2 - 0.5
        for dz in (-90.0, 0.0, 90.0):
            rays.append({"from_m": [-top / 1000, -cy / 1000, (cz + dz) / 1000],
                         "along": [1.0, 0.0, 0.0], "distance_mm": 2.0})
    cam = cell.extras.get("wrist_cam", {})
    return [
        {
            "name": "gripper", "api": "rdk:component:gripper", "model": f"{ENGINE_NS}:gripper",
            "attributes": {"world": "sim-world", "model": "fork", "parent_prim": f"{ARM_PRIM}/link6",
                           "geometry": {"boxes": boxes}, "load_rays": rays},
            "frame": {"parent": "arm", "translation": vec(f)},
            "depends_on": ["arm"],
        },
        {
            "name": "wrist-cam", "api": "rdk:component:camera", "model": f"{ENGINE_NS}:camera",
            "attributes": {
                "world": "sim-world", "parent_prim": f"{ARM_PRIM}/link6",
                # a D435 (Isaac ships none: shelf/build_tool.py authors one to the
                # datasheet) on UFACTORY's RealSense bracket; its colour stream is the
                # wrist camera, 1920 x 1080 at 69.4 deg
                "body_usd": t["camera_usd"], "body_camera": t["camera_prim"],
                "body_local_position": t["camera_body_local_position_m"],
                # the asset looks down its +x (like rsd455): onto link6's +z, upright
                "body_local_orientation_rpy_deg": [0.0, -90.0, 180.0],
                "width": 1920, "height": 1080, "depth": True,
            },
            # measured from the stage by probes/camera_frame.py once it has run; until then
            # the bracket's nominal lens position
            "frame": {"parent": "arm", **cam.get("viam_frame_fork", {"translation": vec(t["camera_rgb_ee_mm"])})},
            "depends_on": ["arm"],
        },
    ]


def build(cell: spec.Cell, mock: bool) -> dict:
    (ax, ay, az), arm_yaw = cell.arm_base_mm()
    stage = spec.GENERATED / "cell.usda"
    tool = cell.extras.get("tool", {})
    cup_mm = float(tool.get("vacuum_length_mm", 48.0))
    tool_len_mm = 117.0 + cup_mm
    # The D455 hangs on the AS1200's case. Mount numbers are in Viam's end-effector frame
    # (gripper_mount); Isaac's link6 is that frame turned 180 deg about the tool axis
    # (measured, probes/frames_check.py: 26 configurations, <= 0.04 mm, OV (0,0,1,180)
    # throughout), so on the Isaac side x and y change sign.
    cam = cell.extras.get("wrist_cam", {})
    fork = fork_tool(cell)
    mount_mm = cam.get("mount_mm", [61.0, 0.0, 120.0])   # lens plane centre, Viam EE frame
    if fork:   # the wrist lamp rides 10 mm in front of the D435's glass (lamp z is mount - 30)
        mount_mm = [*fork["camera_front_ee_mm"][:2], fork["camera_front_ee_mm"][2] + 40.0]
    isaac_mount_m = [-mount_mm[0] / 1000, -mount_mm[1] / 1000, mount_mm[2] / 1000]
    # body box: 29 thick (across the case), 124 long, 26 deep along the tool, behind the lens
    # in the GRIPPER frame, which (like viam:ufactory:vacuum_gripper's) sits at the cup face
    cam_body = {"label": "wrist-cam-body",
                "center_mm": [mount_mm[0], mount_mm[1], mount_mm[2] - 13 - tool_len_mm],
                "dims_mm": [29.0, 124.0, 26.0]}

    components = [
        {
            "name": "sim-world", "api": "rdk:component:generic", "model": f"{ENGINE_NS}:world",
            "attributes": {
                "mock": mock, "headless": True, "livestream": False,
                "usd_stage": str(stage),
                "ground": {"kind": "none"},  # the stage authors its own floor + collider
                "boot_timeout_sec": 600,
                "render_every": int(cell.extras.get("render_every", 1)),
                # The package pool, all parked on the floor behind the station at boot; the
                # stocker relabels and places them (packages/stocker.py).
                "props": package_props() + inspect_props(cell) + person_props(cell),
                # an inspection light beside the wrist camera, riding link6 with it
                **({"lighting": {"lamps": [{
                    "name": "wrist-lamp", "kind": "sphere", "intensity": WRIST_LAMP_INTENSITY,
                    "radius_m": 0.015, "parent_prim": f"{ARM_PRIM}/link6",
                    "local_position": [isaac_mount_m[0], isaac_mount_m[1], isaac_mount_m[2] - 0.03]}]
                    + ([{"name": "inspect-lamp", "kind": "sphere", "radius_m": 0.05,
                         "intensity": cell.extras["inspect"]["lamp"]["intensity"],
                         "local_position": cell.extras["inspect"]["lamp"]["position"]}]
                       if cell.extras.get("inspect", {}).get("lamp") else [])}}
                   if WRIST_LAMP_INTENSITY else {}),
            },
        },
        {
            "name": "arm", "api": "rdk:component:arm", "model": f"{ENGINE_NS}:arm",
            "attributes": {
                "world": "sim-world",
                "asset": "xarm6",
                # the asset table still supplies variants/kinematics; the USD itself is the
                # local mirror, so nothing streams from S3 while physics boots
                "usd_path": str(spec.MIRROR / "Robots" / "Ufactory" / "xarm6" / "xarm6.usd"),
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
                # the fork and the camera bracket: visuals and box colliders on link6,
                # authored before the articulation (engine sim_manager._author_tool)
                **({"tool": {"parent_prim": f"{ARM_PRIM}/link6", "usd_path": fork["usd"],
                             "colliders": fork["colliders"], "mass_kg": fork["mass_kg"],
                             "friction": cell.extras["tool"].get("friction", 0.6)}} if fork else {}),
            },
            "frame": {"parent": "world", "translation": vec((ax, ay, az)),
                      "orientation": ov_yaw(arm_yaw)},
        },
        {
            "name": "gripper", "api": "rdk:component:gripper", "model": f"{ENGINE_NS}:gripper",
            "attributes": {
                "world": "sim-world",
                "model": "as1200",
                "parent_prim": f"{ARM_PRIM}/link6",
                # link6's +z is the tool axis on Isaac's xArm6 (measured: at zero joints
                # link6 is rotated 180 deg about x and the tool points down)
                "offset": [0.0, 0.0, tool_len_mm / 1000.0],
                "vacuum_length_mm": cup_mm,
                "extra_geometries": [cam_body],
                # cups that seal and let go like cups (engine vacuum.py): the share of the
                # rated -55 kPa each surface keeps is an assumption - corrugated board is
                # porous, kraft paper less so, a poly mailer barely leaks
                "vacuum_model": {"retained": {"carton": 0.6, "envelope": 0.85, "mailer": 0.95},
                                 "friction": 0.5, "max_angle_deg": 20, "conform_mm": 6,
                                 "reach_mm": 12, "window_s": 0.1},
                # the vacuum model judges slip too (averaged); the plugin's own shear check
                # reads one physics step and dropped a 1.8 kg carton at a stop between two
                # straight segments (live), so it is set out of the way
                "shear_force_limit": 5000.0,
            },
            # the cup face, as viam:ufactory:vacuum_gripper puts it
            "frame": {"parent": "arm", "translation": vec((0, 0, tool_len_mm))},
            # hangs off link6, which exists only once the arm has spawned
            "depends_on": ["arm"],
        },
        {
            "name": "wrist-cam", "api": "rdk:component:camera", "model": f"{ENGINE_NS}:camera",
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
                "depth": True,       # the D455 is a depth camera: labels are placed from it
                **noise_attrs(cell, "wrist"),
            },
            # Measured from the stage, not assumed: probes/camera_frame.py writes it.
            "frame": {"parent": "arm", **cam.get("viam_frame", {"translation": vec(mount_mm)})},
            "depends_on": ["arm"],
        },
    ]
    if fork:
        components = [c for c in components if c["name"] not in ("gripper", "wrist-cam")] \
            + fork_components(cell, fork)
    components += hall_cams(cell)
    active = cell.extras.get("photo_cams_active")
    for name, pc in cell.extras.get("photo_cams", {}).items():
        if active is not None and name not in active:
            continue
        components.append({
            "name": name, "api": "rdk:component:camera", "model": f"{ENGINE_NS}:camera",
            "attributes": {"world": "sim-world", "position": pc["position"], "target": pc["target"],
                           "width": pc.get("width", 1920), "height": pc.get("height", 1080),
                           "fov_deg": pc.get("fov_deg", 60.0)},
        })
    # the inspection station (mailroom pick-and-turn): a fixed camera on a stand beside the
    # table, looking at where the arm holds a package cups-down to turn it
    ins = cell.extras.get("inspect")
    if ins:
        ic = ins["camera"]
        components.append({
            "name": "inspect-cam", "api": "rdk:component:camera", "model": f"{ENGINE_NS}:camera",
            "attributes": {"world": "sim-world", "parent_prim": "/World",
                           # a real D455 body on the post (it looks down its own +x)
                           "body_usd": str(D455_USD),
                           "body_camera": "RSD455/Camera_OmniVision_OV9782_Color",
                           "body_local_position": ic["mount_m"],
                           "body_local_orientation_rpy_deg": ic["rpy_deg"],
                           "width": ic.get("width", 1920), "height": ic.get("height", 1080),
                           "fov_deg": ic.get("fov_deg", 50.0), "depth": bool(ic.get("depth", True))},
        })
        ko = ins["keepout_mm"]
        components.append(fake("inspect-post", "world", ko["center"], box_geometry(ko["dims"], "inspect-post")))
    components += obstacle_components(cell)
    if SWEEP == "mailroom":
        # the mailroom's annotated view (mailroom/service_viam.py): what it found and read, live
        components.append({"name": "mailroom-view", "api": "rdk:component:camera",
                           "model": f"{CELL_NS}:mailroom-view", "attributes": {"mailroom": "mailroom"}})
    else:
        # package-buddy's display camera, its "sweep" source: what the sweep found and read
        components.append({"name": "sweep-view", "api": "rdk:component:camera", "model": f"{PB_NS}:display",
                           "attributes": {"service": "package-buddy-main", "stream": "sweep"}})
        # the package ledger (package-buddy docs/package-ledger.md): one reading per change to
        # a package; the sensor raises NoCaptureToStoreError when idle, so 1 Hz stores nothing
        components.append({"name": "package-ledger", "api": "rdk:component:sensor", "model": f"{PB_NS}:ledger",
                           "attributes": {"service": "package-buddy-main"},
                           "service_configs": [{"type": "data_manager", "attributes": {"capture_methods": [
                               {"method": "Readings", "capture_frequency_hz": 1, "additional_params": {}}]}}]})
    return {
        "modules": [
            {"type": "local", "name": "isaac-sim", "executable_path": str(ENGINE / "run.sh"),
             "env": {"VIAM_ISAAC_PYTHON": str(ISAAC_PYTHON)}},
            # run.sh falls back to $VIAM_MODULE_DATA, where nothing is built for a local module:
            # point it at the repo's assets (the stage and pool are built there)
            {"type": "local", "name": "package-shelf", "executable_path": str(REPO / "module" / "run.sh"),
             "env": {"PKGSHELF_DATA": str(spec.DATA)}},
        ] + ([{"type": "local", "name": "package-buddy",
               "executable_path": str(REPO / "module" / "package_buddy_run.sh"),
               "env": {"PKG_BUDDY_DIR": str(PKG_BUDDY)}}] if SWEEP == "package-buddy" else []) + ([{"type": "registry", "name": "tflite_cpu", "module_id": "viam:tflite_cpu", "version": "latest"}]
             if VISION_VERSION else []),
        "components": components,
        "services": [
            {"name": "motion", "api": "rdk:service:motion", "model": "rdk:builtin:builtin"},
            {"name": "stocker", "api": "rdk:service:generic", "model": f"{CELL_NS}:stocker",
             "attributes": {"world": "sim-world", "restock_on_start": cell.extras.get("restock_on_start", 1),
                            "count": 12}},
            sweep_service(cell),
        ] + ([{"name": "data_manager", "api": "rdk:service:data_manager", "model": "rdk:builtin:builtin",
               "attributes": {"sync_interval_mins": 0.1, "capture_disabled": False, "sync_disabled": False,
                              "tags": []}}] if SWEEP == "package-buddy" else []) + vision_services(),
        **({"packages": [{"name": f"package-shelf-{m}", "package": f"{ORG_ID}/package-shelf-{m}",
                          "type": "ml_model", "version": VISION_VERSION} for m in ("labels", "packages")]}
           if VISION_VERSION else {}),
    }


def fork_block(cell) -> dict | None:
    """package-buddy's sweep.fork (sweep/fork.py): staging and shelf slat geometry, and the
    fork centres the planner reached (probes/fork_reach.py, 2026-11-19), snapped to slats."""
    if cell.extras.get("tool", {}).get("kind") != "fork" or not cell.extras.get("staging"):
        return None
    st = slat_geom.staging(cell)
    s = cell.shelf(cell.station.shelf)
    c = slat_geom.cfg(cell)
    fine = [int(v) for v in c.get("fine_levels", [3, 4])]
    ys = sorted(round(s.to_world((x, 0.0, 0.0))[1], 1) for x in slat_geom.across_offsets(c["count"], c["pitch_mm"]))
    spots = cell.extras["tool"].get("spots") or {"3": [-254.0, -152.4, 152.4, 254.0], "4": [0.0, 152.4, 254.0]}
    return {"staging": {"slat_x_mm": [round(x, 1) for x in st["fork_x_mm"]], "near_y_mm": st["near_y_mm"],
                        "far_y_mm": st["far_y_mm"], "slat_top_mm": round(st["slat_top_mm"], 1),
                        "rail_x_mm": round(st["rail_x_mm"], 1)},
            "shelf": {"name": s.name, "front_x_mm": round(s.to_world((0.0, c["end_inset_mm"], 0.0))[0], 1),
                      # the deck's y_min, where the sweep's bays start (package-buddy perception.py)
                      "y_min_mm": round(min(s.to_world((-s.width_mm / 2, 0.0, 0.0))[1],
                                            s.to_world((s.width_mm / 2, 0.0, 0.0))[1]), 1),
                      "slat_y_mm": ys,
                      "levels": {str(lv): round(s.levels_mm[lv - 1] + c["size_mm"], 1) for lv in fine},
                      "spots": {k: v for k, v in spots.items() if int(k) in fine}},
            "tine": {"length_mm": 230.0, "mid_mm": 115.0, "thickness_mm": 16.0},
            # the AprilTags each place is located by (shelf/slats.py): id -> centre, world mm
            "tags": {"staging": {str(t["id"]): [round(v, 1) for v in t["center_mm"]] for t in st["tags"]},
                     **{str(lv): {str(t["id"]): [round(v, 1) for v in t["center_mm"]]
                                  for t in slat_geom.shelf_tags(cell) if t["shelf"] == s.name and t["level"] == lv}
                        for lv in fine}},
            "tag_mode": cell.extras.get("tool", {}).get("tag_mode", "check")}


def noise_attrs(cell: spec.Cell, which: str) -> dict:
    """The engine camera's `noise` block for the hall cameras or the wrist camera
    (extras.noise; off when absent or disabled)."""
    nz = cell.extras.get("noise") or {}
    if not nz.get("enabled") or which not in nz:
        return {}
    return {"noise": {"enabled": True, "seed": nz.get("seed", 0),
                      **{k: v for k, v in nz[which].items() if not k.startswith("_")}}}


def hall_cam_poses(cell: spec.Cell) -> dict:
    """name -> (unit, eye mm, target mm) for the hall cameras (extras.hall_cams): on the
    opposite wall, centred on each unit, aimed into it."""
    hc = cell.extras.get("hall_cams")
    if not hc:
        return {}
    out = {}
    for unit in hc["units"]:
        y = cell.shelf(unit).to_world((0.0, 0.0, 0.0))[1]
        out[f"hall-cam-{unit.split('-')[-1]}"] = (unit, [hc["x_mm"], y, hc["z_mm"]],
                                                   [hc["target_x_mm"], y, hc["target_z_mm"]])
    return out


def shelf_watch_config(cell: spec.Cell) -> dict:
    """package-buddy's `shelf_watch` block: the hall cameras (configured poses: the monitor
    calibrates them itself), the units' structure, and the depth noise model its thresholds
    come from (the camera's datasheet numbers, as a real install would have them)."""
    hc = cell.extras.get("hall_cams")
    if not hc:
        return {}
    nz = (cell.extras.get("noise") or {}).get("hall", {})
    across = hc["height"] if nz.get("baseline_axis", "y") == "y" else hc["width"]
    f_depth = (across / 2) / math.tan(math.radians(nz.get("depth_hfov_deg", 87.0)) / 2)
    backs = [s.to_world((0.0, s.depth_mm, 0.0))[0] for s in cell.shelves]
    return {
        "cameras": [{"name": n, "unit": unit, "eye_mm": eye, "target_mm": tgt, "width": hc["width"],
                     "height": hc["height"], "hfov_deg": hc["fov_deg"]}
                    for n, (unit, eye, tgt) in hall_cam_poses(cell).items()],
        "units": [{"name": s.name, "front_x_mm": s.to_world((0, 0, 0))[0], "center_y_mm": s.to_world((0, 0, 0))[1],
                   "width_mm": s.width_mm, "depth_mm": s.depth_mm, "levels_mm": list(s.levels_mm), "deck_mm": 75.0}
                  for s in cell.shelves if s.name in hc["units"]],
        "back_wall_x_mm": max(backs) + 300.0,
        "sigma": {"baseline_mm": nz.get("baseline_mm", 95.0), "f_px": round(f_depth, 1), "subpixel": nz.get("subpixel", 0.08)},
        "period_s": 5.0,
    }


def hall_cams(cell: spec.Cell) -> list:
    hc = cell.extras.get("hall_cams") or {}
    return [{"name": n, "api": "rdk:component:camera", "model": f"{ENGINE_NS}:camera",
             "attributes": {"world": "sim-world", "position": [v / 1000 for v in eye],
                            "target": [v / 1000 for v in tgt], "width": hc["width"], "height": hc["height"],
                            "fov_deg": hc["fov_deg"], "depth": True, **noise_attrs(cell, "hall")}}
            for n, (unit, eye, tgt) in hall_cam_poses(cell).items()]


def sweep_service(cell) -> dict:
    """The service that runs the behavior tree; it depends on hardware only, never the
    stocker. package-buddy's: dry-run Slack, no DM inbox, the simulator's roster (the six
    recipients' names, from this repo) instead of the Slack directory, the Isaac gripper's
    vacuum telemetry as its grip sense."""
    vision = {"labels_vision": "labels-vision", "packages_vision": "packages-vision"} if VISION_VERSION else {}
    ins = cell.extras.get("inspect")
    station = ({"camera": "inspect-cam", "spot_mm": ins["spot_mm"],
                "camera_eye_mm": [v * 1000 for v in ins["camera"]["mount_m"]],
                "camera_target_mm": [v * 1000 for v in ins["camera"]["target"]]} if ins else None)
    if SWEEP == "package-buddy":
        sweep = {"arm": "arm", "gripper": "gripper", "motion": "motion", "camera": "wrist-cam",
                 "camera_frame": "wrist-cam", "camera_theta": -90.0,
                 "hfov_deg": 69.4 if cell.extras.get("tool", {}).get("kind") == "fork" else 90.0,
                 "shelf": cell.station.shelf, "levels": [3, 4, 5], "standoff_mm": 150.0,
                 "roster": str(REPO / "packages" / "roster.json"), "dry_run": True, **vision}
        fb = fork_block(cell)
        if fb:
            # a fork: no pick-and-turn; the infeed picks at staging and shelves on [3, 4]
            sweep.update(fork=fb, turn=False, levels=sorted(int(k) for k in fb["shelf"]["levels"]))
            station = None
        if not station:
            sweep["turn"] = False          # no inspection station: no pick-and-turn, said outright
        if station:
            sweep["inspect"] = {**station, "camera_hfov_deg": ins["camera"].get("fov_deg", 50.0),
                                "gripper_frame": "gripper", "grip_sense": "vacuum_telemetry",
                                "heavy_margin": 2.0}
        return {"name": "package-buddy-main", "api": "rdk:service:generic",
                "model": f"{PB_NS}:package-buddy-main",
                "attributes": {"dm_inbox": False, "ledger": True, "sweep": sweep,
                               **({"hall_watch": hw} if (hw := shelf_watch_config(cell)) else {})}}
    return {"name": "mailroom", "api": "rdk:service:generic", "model": f"{CELL_NS}:mailroom",
            "attributes": {"shelf": cell.station.shelf, "levels": [3, 4, 5], **vision,
                           # pick-and-turn: packages whose label faces away are turned in
                           # front of the inspection camera
                           **({"inspect": station} if station else {}),
                           **({"ground_truth": MAILROOM_GROUND_TRUTH} if MAILROOM_GROUND_TRUTH else {})}}


def vision_services() -> list:
    """labels-vision (shipping_label, other_label) and packages-vision (box, envelope,
    mailer): the trained tflite models on the CPU, as detectors."""
    out = []
    for m in ("labels", "packages") if VISION_VERSION else ():
        pkg = f"${{packages.ml_model.package-shelf-{m}}}"
        out += [{"name": f"{m}-model", "api": "rdk:service:mlmodel", "model": "viam:mlmodel-tflite:tflite_cpu",
                 "attributes": {"model_path": f"{pkg}/package-shelf-{m}.tflite",
                                "label_path": f"{pkg}/labels.txt", "num_threads": 4}},
                {"name": f"{m}-vision", "api": "rdk:service:vision", "model": "rdk:builtin:mlmodel",
                 "attributes": {"mlmodel_name": f"{m}-model"}, "depends_on": [f"{m}-model"]}]
    return out


def registry_modules(isaac_version: str) -> list:
    """The two modules as registry entries (the erh way: the modules install themselves)."""
    return [
        {"type": "registry", "name": "isaac-sim", "module_id": ENGINE_NS,
         "version": REGISTRY_VERSIONS["isaac-sim"],
         "env": {"ISAAC_SIM_VERSION": isaac_version},
         # first install downloads Isaac Sim (10 GB+) and may install the NVIDIA driver
         "first_run_timeout": "2h0m0s"},
        {"type": "registry", "name": "package-shelf", "module_id": CELL_NS,
         "version": REGISTRY_VERSIONS["package-shelf"],
         "env": {"PKGSHELF_DATA": str(VM_DATA)},
         # downloads ~240 MB of Isaac assets and builds the stage and package pool
         "first_run_timeout": "45m0s"},
    ]


def retarget(obj, target: str):
    """Rewrite every local path in the config to where it lives on TARGET."""
    if target == "registry":
        # data the cell module builds on the machine; kinematics and the roster are copied there by its
        # first_run, since the module's own install directory is versioned
        swaps = [(str(spec.MIRROR), str(VM_DATA / "mirror")),
                 (str(spec.GENERATED), str(VM_DATA / "generated")),
                 (str(XARM6_KINEMATICS), str(VM_DATA / "xarm6_kinematics.json")),
                 (str(REPO / "packages" / "roster.json"), str(VM_DATA / "roster.json"))]
    else:
        t = TARGETS[target]
        # data first: PKGSHELF_DATA may sit outside the repo, and inside it is the more specific prefix
        swaps = [(str(spec.MIRROR), str(t["data"] / "mirror")),
                 (str(spec.GENERATED), str(t["data"] / "generated")),
                 (str(spec.DATA), str(t["data"])),
                 (str(ISAAC_PYTHON), str(t["isaac_python"])), (str(ENGINE), str(t["engine"])),
                 (str(PKG_BUDDY), str(t["package_buddy"])), (str(REPO), str(t["repo"]))]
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
    ap.add_argument("--target", choices=sorted(TARGETS) + ["registry"], default="local",
                    help="where the cell runs: paths are rewritten for that host; 'registry' "
                         "uses the published modules and the paths their first_run builds")
    ap.add_argument("--isaac-version", default="6.1.0.0",
                    help="registry target: ISAAC_SIM_VERSION for the engine module")
    ap.add_argument("--mailroom-ground-truth", default="",
                    help="opt-in ground-truth mode for the mailroom service: perception[,reader]")
    ap.add_argument("--sweep", choices=["package-buddy", "mailroom"], default=SWEEP,
                    help="which service runs the behavior tree (ground-truth mode needs mailroom)")
    ap.add_argument("--no-vision", action="store_true",
                    help="leave out the trained detectors (the mailroom falls back to its placeholder)")
    a = ap.parse_args()
    MAILROOM_GROUND_TRUTH = [x for x in a.mailroom_ground_truth.split(",") if x]
    SWEEP = a.sweep
    if MAILROOM_GROUND_TRUTH and SWEEP != "mailroom":
        ap.error("--mailroom-ground-truth needs --sweep mailroom")
    if a.no_vision:
        VISION_VERSION = None
    cfg = retarget(build(spec.load(Path(a.cell)), a.mock), a.target)
    if a.target == "registry":
        cfg["modules"] = registry_modules(a.isaac_version) + [m for m in cfg["modules"] if m["type"] == "registry"]
    Path(a.out).write_text(json.dumps(cfg, indent=2) + "\n")
    print(f"wrote {a.out}: {len(cfg['components'])} components")
