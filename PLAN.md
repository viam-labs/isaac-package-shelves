# isaac-package-shelf — plan (rev 4)

Rev 3 folds in the advisor review, the Fable review (`docs/reviews/fable-rev1.md`), and notes
from the session that maintains `viam-isaac-sim`.

A photorealistic Isaac Sim 6.1 cell, driven through Viam, of a mailroom shelf. The goal of the
wider programme: a mobile robot (xArm6 on a mobile base, base camera and wrist camera) finds
packages on a shelf, reads each shipping label, works out who it is for, and sends that person
a Slack message that their package has arrived.

**This round** builds the sim and the Viam machine only:

1. A 3 ft wide × 2 ft deep shelf (914 × 610 mm), photorealistic, built from Isaac assets.
2. Boxes and envelopes with readable shipping labels, staged at random on the shelf from a
   seed.
3. A fixed table in front of the shelf, carrying an xArm6 with a vacuum gripper (the
   "AS1200", see Open question 1) and a RealSense on the wrist.
4. A Viam machine in the `build-on-viam-remote` org whose modules drive the arm and the
   gripper, serve the cameras, and include the shelf (with the table and floor) as collision
   geometry the motion service plans around.

Out of scope this round: the mobile base, label reading (OCR and barcode), recipient lookup,
Slack, and picking packages off the shelf. Decisions that keep those later rounds cheap are
marked **[future]**.

---

**Next round** (label reading, recipient lookup, Slack, picking): the behavior tree plan in
`docs/behavior-tree.md`.

## Status (2026-10-07)

Answers from Brandon: the AS1200 **is** the UFACTORY xArm vacuum gripper (UFACTORY's
manual, not redistributed here: 610 g, -55 kPa, <= 5 kg, 5 cups); shelf levels and height must be
adjustable; several shelves may be in the sim and the arm can be moved to each; machine
in location `build-package-simulations`; repo under viam-labs.

What changed from rev 3 because of that, and because of what was measured:

- Shelves are **parametric**: the steel shelving asset splits cleanly into four posts and a
  per-level pan (`shelf/extract_parts.py`), and `configs/cell.json` assembles any number of
  shelves at any width, depth, height and level spacing. Default: shelf-a 6 ft / 5 levels,
  shelf-b 5 ft / 4 levels. The station (table + arm) faces one shelf by name.
- The source unit is exactly 36 x 18 in; 24 in deep stretches the pans, not the posts.
- Package labels go on carton front faces and on the top of flat mail; flat mail lies flat.
- The wrist camera is Isaac's D455 with its own colour lens (not a guessed FOV).

| Gate | Status |
|---|---|
| G0 | done: local and cloud machine boot Isaac under the guard |
| G0.5 | replaced by measuring in the sim directly (G3 below) |
| G1 | pass: built shelf = spec to 0.1 mm; stills reviewed |
| G2 | pass: <= 0.04 mm over 26 configurations; link6 = Viam EE rotated 180 deg about z |
| G4 | pass: 88/88 rays 0.0 mm; deck-crossing move routes around; post goal refused |
| G5-frames | pass: camera frame measured from the lens prim; image upright at tool OV(1,0,0,0) |
| G5a | pass: 5/5 pick-lift-hold 5 s-release of a 0.5 kg carton on the table (raycast sees its collider first); 30 mm hover grabs nothing |
| G3 | partial: label scans reach levels 3-5 of the faced shelf from the default table; levels 1-2 are below the table top. No full sweep map yet |
| G6 | placement pass (240/240); labels: DataMatrix 10/10 front, 1/3 top-of-envelope (oblique); Code128 not readable at 300 mm by design of the label |
| P7 | README, CLAUDE.md done |

## 1. What already exists and what this reuses

| Need | Existing piece | Status |
|---|---|---|
| Isaac boot, sim loop, Viam module plumbing | `erh:isaac-sim` (`viam-isaac-sim`, run as a local module from `run.sh`) | Works: QC cell, 13/13 cycles |
| Arm from any USD + any kinematics | `erh:isaac-sim:arm` with `usd_path`, `kinematics_url` (file://), `end_effector_prim`, joint-limit clamp | Proven on UR5e only |
| Suction gripper | `erh:isaac-sim:gripper` (Isaac surface gripper; `parent_prim`, `offset` in the parent prim's frame, force limits, capsule geometry only) | Works on UR5e |
| Wrist camera | `erh:isaac-sim:camera` with `parent_prim` + `local_position` | RGB only; `get_point_cloud` raises; `get_images` is hard-coded to JPEG q90, so measurements use `get_image` PNG |
| Props from USD with scale, mass, yaw, colliders | world `props` attribute | Scale and mass are honoured **at spawn only** |
| Runtime placement | world DoCommand `place_props` (position + yaw only), `prop_poses`, `prim_poses` (gives axes too), `obstacles`, `raycast`, `prim_bounds` | Works |
| Resource guard (RAM cap, GPU kill, no /tmp) | `scripts/run_guarded.sh` | Required for every Isaac launch |
| Isaac 6.1 interpreter (also has standalone `pxr`) | any Isaac Sim 6.1 Python (`PKGSHELF_ISAAC_PYTHON`) | 5.1 crashes on driver 595 |

Engine changes go into `viam-isaac-sim` on branch `xarm6-package-shelf` in its own **git
worktree** (`~/viam/wt-isaac-sim-xarm6`). The shared `~/viam/viam-isaac-sim` checkout is
never touched, because another live session works in it on `gripper`. Planned changes:

- an `xarm6` entry in `KNOWN_ASSETS`: USD, kinematics, the measured `link6 → gripper_mount`
  transform, joint limits, and the deactivation of the bundled UFACTORY parallel gripper,
- an `as1200` gripper spec beside `EPICK`. `surface_gripper.py` derives its default shear
  limit from EPICK's cups (4 × 153 N × 0.5 = 305.6 N), so a second spec silently makes that
  default wrong for one of the two. `gripper_limits(attrs)` must take the spec instead of a
  module-level constant,
- a DoCommand to set the texture file on one prim's material (for relabelling). It goes
  **after `add_usd` at the end** of the `world.py` dispatch chain, taking the other branch's
  supported-commands string, so the two branches don't conflict on every rebase,
- only if G2's one-joint checks show inverted joints: a per-joint sign/offset map. The engine
  has none today.

Assets (confirmed in the 6.1 S3 listing `.scratch/catalog/usd_keys.txt`, mirrored with
`scripts/mirror_assets.py`, measured offline with `pxr`):

| Role | Asset | Native size (mm) | Use |
|---|---|---|---|
| Shelf | `IsaacLab/Arena/.../vomp/heavydutysteelshelving_a01` | 462 D × 920 W × 1829 H | **Chosen.** Width matches 914. Depth needs 462 → 610: move the back posts and stretch only the decks, rather than scaling the posts. Height = 6 ft. |
| (rejected) | `wireshelving_a01` 464 × 766 × 870; `SM_RackShelf_01` 4000 × 1077 × 370 | | too small / a beam section |
| Arm | `Robots/Ufactory/xarm6/xarm6.usd` | 337 × 205 × 645 | Ships with the UFACTORY parallel gripper fixed to `link6` (`/UF_ROBOT/gripper`), which must be **deactivated**, not hidden. Joint limits match the Viam file. USD joint axes are all local Z; the Viam file uses ±y/±z. |
| Wrist camera | `Sensors/Intel/RealSense/rsd455.usd` (a real D455 sensor asset) | | Replaces the Kaya visual-only prop. Note the D455's colour FOV (~90° × 65°) is wider than a D435's. |
| Cartons | `Simple_Warehouse/Props/SM_CardBoxA/B/C_01`, `D_04` | 700×500×500, 500³, 500×500×250, 380×250×149 | Uniform scale only, fixed per pool slot |
| Table | `Office/Props/SM_StandTableWork` 469 × 401 × 653, or an authored table | | `SM_TableA/B` are 1.75–2.8 m long. Height is a G3 parameter. |
| [future] mobile base | `Robots/Clearpath/RidgebackUr`, `Robots/NVIDIA/NovaCarter` | | |

Arm kinematics: `~/viam/viam-ufactory-xarm/arm/xarm6_kinematics.json`, the file the real
`viam:ufactory:xArm6` serves. A program written against the sim then plans the same way
against the real arm.

## 2. Repository layout

```
isaac-package-shelf/
  PLAN.md  README.md  CLAUDE.md  docs/reviews/
  assets/mirror/       # gitignored; pruned nucleus copy (scripts/mirror_assets.py)
  assets/authored/     # envelope, mailer, deck collider plates, parking tray, AS1200 visual;
                       # shelf_parts.usdc is built by shelf/extract_parts.py, not committed
  shelf/
    shelf_spec.py      # single source of truth: shelf, levels, table, arm pose, mount offsets
    gen_obstacles.py   # Viam obstacle frames + an equivalent WorldState, from MEASURED USD bounds
  packages/
    roster.json        # fictional recipients/senders/carriers   [done]
    labels.py          # 4x6 and 4x3 label PNGs                   [done, decode-verified]
    pool.py            # the fixed-size package pool authored at boot
    stocker.py         # seeded layout: subset, level, x/y, yaw, label face
  module/              # Python Viam module `shrews-testing:package-shelf` (no Isaac import)
    models/stocker.py  # generic service: restock{seed,count}, manifest, clear, obstacles
  configs/machine.json # generated by scripts/gen_machine_config.py; gitignored
  probes/  tests/  scripts/
```

## 3. The cell

Units: Viam frames in mm, Isaac stage in metres. World origin is on the floor under the xArm6
base; +x points from the arm towards the shelf, +z up.

**Approach direction, committed now: horizontal, at the shelf's front faces.** The
reach band settles it. The shoulder sits about 267 mm above the table top. A 700 mm reach
sphere with the shelf front at x ≈ 450 spans roughly z = table + 0 … table + 1000 there, and
collapses to a single height at x ≈ 700. With a ~150 mm tool pointing +x, it is roughly
table − 180 … table + 700 at the front face. Top-down approach is blocked by the deck above
anyway. Consequences:

- labels go on the **front (outward) face** of each package. That is also the face the wrist
  camera looks at, and **[future]** the suction face. No top-face labels this round,
- anything below the table top is out of reach. The **table height and the shelf's x position
  are parameters G3 chooses**, aiming for 2 levels in the band,
- the scanning envelope this round is wrist-camera poses at 250–350 mm standoff facing each
  level's front, which is easier than reaching the packages.

| Item | Pose / size |
|---|---|
| Shelf | 914 W (y) × 610 D (x) × 1829 H. Front face at x = `shelf_x` (G3, initial 450), centred on y = 0. Level heights read from the USD. Each deck gets an authored **flat collider plate** (P1 deliverable): the wire/steel decks are meshes, and thin packages fall through lattices. |
| Table | top at `table_h` (G3, initial 750), footprint ≥ 500 × 500, fixed, collider |
| xArm6 | on the table top. `joint_limits_deg` set (the SVA allows ±359° on three joints; the engine's clamp exists for the wind-up the UR cell hit). |
| AS1200 | on `link6`. `shelf_spec.py` stores **flange → cup face** (tool standoff) as its own number, in the Viam `gripper_mount` frame. |
| RealSense D455 | on the wrist, beside the gripper so the cups never block the view, looking along the tool axis. **Flange → lens** is stored separately from the tool standoff; the engine session once put a camera 320 mm down the tool axis by conflating them. Its body has no collision geometry of its own, so it is **folded into the gripper's capsule**, or the planner will clip decks with it. |
| Overview camera | fixed, behind and above the table, sees the whole shelf |
| Base-height camera | fixed stand-in at ~400 mm, so label-reading work can start before the base exists |

**Frame conventions are measured, not assumed.** Mount offsets live in the Viam EE frame
(`gripper_mount`). Isaac-side offsets (the gripper `offset` and camera `local_position`,
expressed in `link6`'s prim frame) are derived through the `link6 → gripper_mount` transform
G2 measures. The camera direction is settled by a photograph: four trial cameras on `link6` at
different orientations, rendered together. The engine's `target` and
`local_orientation_rpy_deg` use different axis conventions.

**[future]** The arm's frame parent is `table`; on the mobile robot it becomes `base`. The
shelf frames are fixed in `world` this round. Once the arm rides a base, the base's pose in
`world` needs a source (odometry or a localisation frame), and the `shelf` anchor stays the
thing that source localises against.

## 4. Packages and labels

### 4.1 A fixed-size pool

`place_props` takes only position and yaw, and PhysX does not reliably re-cook colliders or
recompute mass after a mid-run rescale. So **every package's size, mass and collider is
authored at boot**, and a restock only relabels and repositions.

| Kind | Pool | Sizes (mm, fixed per slot) | Base asset | Mass |
|---|---|---|---|---|
| small carton | 6 | 6 dims across 150–250 × 100–200 × 80–150 | `SM_CardBoxD_04`, `C_01` scaled uniformly | 0.3–1.5 kg |
| medium carton | 6 | 250–350 × 200–300 × 150–250 | `C_01`, `B_01` | 1–3 kg |
| large carton | 4 | 350–450 × 250–350 × 200–300 | `A_01`, `B_01` | 2–4 kg |
| envelope | 6 | 240 × 320 × 5 visual / **15 mm collision proxy**, CCD on | authored, paper PBR | 0.05–0.2 kg |
| padded mailer | 4 | 250–350 × 180–250 × 25 visual / 25 mm proxy, CCD on | authored, kraft or white poly with normal map | 0.1–0.5 kg |

All masses stay inside the xArm6's 5 kg payload minus the gripper. Envelopes lie flat; the
engine places by yaw only, so no leaning. No stacking this round.

### 4.2 Labels (done: `packages/labels.py`)

- 4 × 6 in for cartons, 4 × 3 in for envelopes, at 300 dpi. Fictional carriers ("SWIFTLANE",
  "PARCELWAY", "NORTHBOUND POST"), sender, **recipient name** (the thing to read), mailstop,
  site address, Code128 tracking number, DataMatrix package id. Both codes decode from the PNG.
- Recipients come from `packages/roster.json`: 30 made-up people with deliberate collisions
  (Alex Moreno and Alex Okafor, Jordan Smith and Jo Smith, Wei Zhang and Wei Zheng, Ben and
  Benjamin Carter). **[future]** `slack_user_id`.
- **Resolution, measured.** The D455 colour stream at 1280 px and ~90° HFOV gives about
  1.8 px/mm at 350 mm; a 69° lens would give 2.7. The label's DataMatrix module is 1.35 mm on 4 × 6 and 1.02 mm on 4 × 3 (enlarged for the D455's wide lens),
  its Code128 module 0.61 mm, and the recipient-name cap height about 5.6 mm (4 × 6). Decoders
  need ≥ 2 px per module, so at 350 mm the Code128 is below the line. The gate is set from
  these numbers (G6) and the camera's FOV is read from the D455 asset, not assumed.
- Decals: a thin textured quad 0.3 mm proud of the front face, matte paper, **its own material
  prim per package** (one shared material would relabel everything in one swap), under a
  `Decals` scope so `collision_from` skips it. Yaw jitter ± 5°. On 10% of packages the label
  faces sideways, so the robot has to look.

### 4.3 Restock

- `stocker.py` is pure Python and deterministic from a seed. It picks N slots (default 8–14),
  assigns each a level within the reach band, an x/y and a yaw, and rejects overlaps using
  footprints plus a 15 mm gap.
- A restock:
  1. writes fresh label PNGs under a new per-restock filename (in `VIAM_MODULE_DATA` or the
     repo `.scratch`, never `/tmp`),
  2. points each used decal's material at its new PNG (new filename, so RTX's texture cache
     can't serve the old one),
  3. `place_props` puts the chosen slots on the shelf,
  4. steps until everything is at rest, or reports which package is not.

  Unused slots go to a **hidden fixed parking tray** below the stage, not "under the floor":
  a dynamic body below a PhysX ground plane is a penetration, not a resting place. Parked
  slots are excluded from `obstacles`.
- **Prove the swap first.** One relabel, captured in a frame, before building restock on it.
- `manifest` gives the ground truth for each placed package: id, kind, dims, recipient,
  tracking, level, settled pose, label face. It is the scoring oracle for later rounds and is
  never an input to a robot program. `obstacles` returns the placed packages as WorldState
  boxes for motion requests.

## 5. The Viam machine

Org `build-on-viam-remote`, new machine `package-shelf`, with its own viam-server under the
guard on a free port (the QC cell uses :8096, the system server :8080). Created with
`/local-viam-server`, config pushed with `/viam-machine-config`. After a push: wait ~25 s,
then **verify the change is live** before measuring anything.

| Resource | Model | Notes |
|---|---|---|
| `isaac-sim` module | local, `~/viam/wt-isaac-sim-xarm6/run.sh` | `ISAAC_PYTHON` → the 6.1 venv |
| `package-shelf` module | local, this repo `module/run.sh` | stocker service |
| `sim-world` | `erh:isaac-sim:world` | stage, lights, shelf, table, room, package pool, parking tray |
| `table`, `floor`, `wall` | `rdk:builtin:fake` generic | frame + one box geometry each |
| `shelf` + `shelf-post-{fl,fr,bl,br}`, `shelf-deck-{1..4}` | `rdk:builtin:fake` generic | anchor + children, one box each (one geometry per frame); moving the shelf = one translation |
| `arm` | `erh:isaac-sim:arm` | xarm6 USD, `kinematics_url` file://, `end_effector_prim` = `link6` path **read from the 6.1 stage's robot-schema layers**, `joint_limits_deg`, frame parent `table` |
| `gripper` | `erh:isaac-sim:gripper` | AS1200 spec, `parent_prim` link6, capsule geometry covering cups + D455 body, frame parent `arm` |
| `wrist-cam` | `erh:isaac-sim:camera` | `parent_prim` link6, 1280 × 720, **RGB only this round**, frame parent `arm` |
| `overview-cam`, `base-height-cam` | `erh:isaac-sim:camera` | fixed |
| `stocker` | `shrews-testing:package-shelf:stocker` (generic service) | `restock`, `manifest`, `clear`, `obstacles` |
| `motion` | builtin | |

**Collision objects come from the USD.** `gen_obstacles.py` reads per-part world bounds from
the running sim (`prim_bounds` on the posts and deck plates) and writes **both** the
fake-component frames **and** the same boxes as a WorldState that the stocker serves. The
frame-system route is a documented Viam pattern, but nothing in our cells has exercised it
yet; the WorldState route is proven in the QC cell. G4 decides which one the machine relies on.

## 6. Photorealism

- RTX real-time. Path tracing is cut from this round, because the engine doesn't expose the
  renderer switch.
- A dome light with an interior HDRI plus rect-light ceiling panels. Isaac-arcade lessons
  apply: emissives above ~0.45 tone-map to cream, and specular must be off on black.
- Materials: steel shelving keeps its authored MDL, cartons keep their scanned textures,
  labels are matte paper, envelopes get a soft normal map.
- Every camera's near clip is 0.01 m (USD's default 1.0 m renders everything within reach
  black).
- G5b/G1 stills are for your review.

## 7. Phases and gates

Each phase ends on a measured gate. Running code is not a gate.

| # | Phase | Gate (measured) |
|---|---|---|
| P0 | Bootstrap: repo ✔, engine worktree ✔, asset mirror ✔ (109 MB), labels ✔, `viam login`, machine created, Isaac boots the empty stage under the guard | **G0** viam-server for `package-shelf` online in the app; empty stage boots |
| P0.5 | **Offline reach band** (no Isaac): `rdk:builtin:fake` arm with the xArm6 kinematics + planned obstacle boxes, a sweep of front-face scan poses vs `table_h` and `shelf_x` | **G0.5** a heat map of planner success vs (table_h, shelf_x); initial values chosen |
| P1 | Static scene: shelf at 914 × 610 (back posts moved, decks stretched), deck collider plates, table, room, lights, overview cam | **G1** measured bounds 914 ± 2 × 610 ± 2 mm with post cross-section unchanged; level heights recorded; overview still |
| P1.5 | **Frame-system obstacle smoke test** right after P1: one fake box between two reachable points | **G4-smoke** `Move` routes around it. If it doesn't, the machine uses the WorldState route. |
| P2 | xArm6 in Viam, on the empty stage, bundled gripper deactivated | **G2** "Viam FK" means motion `get_pose(arm, world)`. Measure the constant `link6 → gripper_mount` rotation, record it in `KNOWN_ASSETS`, then require a residual ≤ 1 mm / 0.5° over 25 random configurations. One joint at a time for signs. |
| P5 | AS1200 + D455 mounted (offsets via G2's transform) | **G5-frames** Isaac cup-prim world pose vs motion `get_pose(gripper, world)` ≤ 2 mm / 1°; the 4-camera orientation photo; `prim_poses` of the lens vs the Viam `wrist-cam` frame |
| P4 | Full collision set from measured bounds | **G4** (a) raycasts at each obstacle face hit the USD within 3 mm; (b) a straight-line move through a deck plans around it; (c) a goal inside a post is rejected; all with the gripper + camera capsule on the EE |
| P3 | Scan-reach sweep in the sim, obstacles and tool live | **G3** success map PNG for front-face scan poses at 250–350 mm standoff; final `table_h`, `shelf_x`; ≥ 2 levels fully scannable |
| — | Gripper sanity | **G5a** raycast from the cup first; then close on a 1 kg carton **on the table**, lift 200 mm, hold 5 s, release: 5/5 Closed. Negative test: cup 30 mm off reports Open, which shows it is the surface gripper and not a reparent. |
| P6 | Pool, decals, texture swap, restock | **G6** 20 seeds × 12 packages: 0 overlaps; 0 fallen or tipped; **layout-plan vs settled pose** ≤ 10 mm / 5°; relabel proven in a captured frame; from a wrist-cam pose 300 mm in front of each outward label (PNG via `get_image`), DataMatrix decodes on ≥ 95%. The Code128 decode rate is reported at 250 and 350 mm but not gated. Recipient-name height in px is reported. These numbers show the labels render readably, not that later perception will work. |
| P7 | Docs + handoff | README (run, restock, scene facts, traps), CLAUDE.md, memory note, configs committed |

Order: P0 → P0.5 → P1 → P1.5 → P2 → P5 → P4 → P3 → G5a → P6 → P7.

## 8. Risks

| Risk | Mitigation |
|---|---|
| xArm6 base frame or joint zeros ≠ the Viam kinematics | G2 measures before anything depends on it; any fix lands in `KNOWN_ASSETS` with its provenance |
| xArm6 drive gains (the UR5e was ~4 orders underdamped) | absolute gains; read effort alongside error |
| Surface gripper silently stays Open: PhysX won't joint a cup to a body inside an articulation, and the bundled UFACTORY gripper may be what the raycast hits | deactivate `/UF_ROBOT/gripper`; packages are plain rigid bodies; raycast from the cup before trusting any failed grasp |
| Thin envelopes tunnel at 1/60 s | collision proxies ≥ 15 mm, CCD, deck plates |
| Disk 27 GB free (98%) | mirror only used layers; captures to `.scratch`, pruned |
| RAM 30 GB, guard OOM-kills at 14 GB | one Isaac at a time; the engine session is paused |
| AS1200 unidentified | parameterised spec, UFACTORY xArm vacuum gripper geometry as a placeholder |

## 9. Open questions for you

1. **AS1200**: maker, link, or dimensions (body, cup count, cup size, layout, tool length).
2. **Shelf**: is 6 ft with 4 levels right?
3. **Machine location** in `build-on-viam-remote`.
4. **Repo home**: `viam-labs/isaac-package-shelf` or your personal account (local until you
   say).
5. **`! viam login`**: the CLI is logged out.
6. **OK to launch Isaac**: the other sim is paused, and the guard allows one at a time.
