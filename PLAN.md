# isaac-package-shelf — plan (rev 2: advisor + Fable review)

A photorealistic Isaac Sim 6.1 cell, driven through Viam, of a mailroom shelf. The goal of the
wider programme: a mobile robot (xArm6 on a mobile base, base camera and wrist camera) finds
packages on a shelf, reads each shipping label, works out who it is for, and sends that person
a Slack message that their package has arrived.

**This round** builds the sim and the Viam machine only:

1. A 3 ft wide × 2 ft deep shelf (914 × 610 mm), photorealistic, built from Isaac assets.
2. Boxes and envelopes with readable shipping labels, generated at random onto the shelf
   from a seed.
3. A fixed table in front of the shelf, carrying an xArm6 with a vacuum gripper (the
   "AS1200", see Open question 1) and a RealSense on the wrist.
4. A Viam machine in the `build-on-viam-remote` org whose modules drive the arm and the
   gripper, serve the cameras, and include the shelf, the table and the floor as collision
   geometry the motion service plans around.

The mobile base, label reading (OCR and barcode decoding), recipient lookup and Slack messages
come in later rounds. Decisions this round makes so those rounds are cheap are marked
**[future]**.

---

## 1. What already exists and what this reuses

| Need | Existing piece | Status |
|---|---|---|
| Isaac boot, sim loop, Viam module plumbing | `erh:isaac-sim` (`~/viam/viam-isaac-sim`, viam-labs; run as a local module from `run.sh`) | Works: QC cell, 13/13 cycles |
| Arm from any USD + any kinematics | `erh:isaac-sim:arm` with `usd_path` + `kinematics_url` (file://) | Proven on UR5e only |
| Suction gripper | `erh:isaac-sim:gripper` (Isaac surface gripper, `parent_prim`, offset, force limits, capsule geometry) | Works on UR5e |
| Wrist camera | `erh:isaac-sim:camera` with `parent_prim` + `local_position` | RGB only; `get_point_cloud` raises |
| Props from USD with scale, mass, yaw, colliders | world `props` attribute | Works |
| Runtime placement of props | world DoCommand `place_prop(s)`, `prop_poses`, `obstacles`, `raycast`, `prim_bounds` | Works |
| Resource guard (RAM cap, GPU kill, no /tmp) | `~/viam/isaac-arcade/scripts/run_guarded.sh` | Required for every Isaac launch |
| Isaac 6.1 interpreter | `~/viam/isaac-arcade/.venv-isaac` | 5.1 crashes on driver 595 |

Isaac 6.1 nucleus assets this round uses (all confirmed in the 6.1 S3 listing,
`.scratch/catalog/usd_keys.txt`):

| Role | Asset |
|---|---|
| Arm | `Robots/Ufactory/xarm6/xarm6.usd` |
| Wrist camera body | `Robots/NVIDIA/Kaya/props/realsense.usd` (D435-shaped visual) |
| Shelf (candidates) | `IsaacLab/Arena/.../vomp/wireshelving_a01/wireshelving_a01.usd` (chrome wire shelving, the usual 36 × 24 in mailroom unit), fallback `.../heavydutysteelshelving_a01`, `Environments/Simple_Warehouse/Props/SM_RackShelf_01.usd` |
| Boxes | `Environments/Simple_Warehouse/Props/SM_CardBox{A,B,C,D}_0*` (photoreal corrugated cartons with tape) |
| Table | `Environments/Office/Props/SM_TableA..D` / `SM_StandTableWork` (pick by measured top height and footprint) |
| Room | `Environments/Simple_Warehouse` floor and wall pieces, or a dome light (HDRI) plus a floor; whichever renders cleaner at wrist-camera range |
| [future] Mobile base | `Robots/Clearpath/RidgebackUr` (holonomic base already carrying an arm), `Robots/NVIDIA/NovaCarter` |

Arm kinematics: `~/viam/viam-ufactory-xarm/arm/xarm6_kinematics.json` (the file the real
`viam:ufactory:xArm6` serves). Using the same file means a program written against the sim
plans the same way against the real arm.

Isaac has no envelopes. Envelopes and padded mailers are authored here: a thin box with a
rounded-edge mesh, a kraft-paper or white-poly PBR material, and the label decal.

## 2. Repository layout

New repo `~/viam/isaac-package-shelf` (local git now; pushed to GitHub only after you name the
owner, see Open question 4).

```
isaac-package-shelf/
  PLAN.md  README.md  CLAUDE.md
  assets/
    mirror/            # gitignored; pruned local copy of the nucleus assets (scripts/mirror_assets.py)
    authored/          # USDs built here: envelope, mailer, label decal quad, AS1200 visual
  shelf/
    shelf_spec.py      # single source of truth: shelf size, level heights, table pose, arm pose
    gen_obstacles.py   # writes the Viam obstacle frames from the MEASURED USD bounds
  packages/
    roster.json        # fictional recipients: name, desk/mailstop, [future] slack_user_id
    labels.py          # 4x6 in label PNG: carrier block, sender, recipient, Code128 tracking, DataMatrix id
    catalog.py         # package kinds: small/medium/large carton, envelope, padded mailer -> dims, mass, base USD
    stocker.py         # seeded layout: which packages, which level, where, which face out; collision-free
  module/              # Python Viam module `shrews-testing:package-shelf` (no Isaac import)
    models/stocker.py  # generic service: restock{seed,count}, manifest, clear
  configs/
    machine.json       # full machine config (generated, see 5)
  probes/              # one script per gate in section 7
  tests/               # pure-python: label generation, layout non-overlap, obstacle generation
  scripts/             # mirror_assets.py, push_config.py, cell_up.sh / cell_down.sh
```

Engine changes that every Isaac cell would want go into `viam-isaac-sim` on a new branch
(`xarm6-package-shelf`, from `gripper`), not into this repo. The branch lives in its own
**git worktree** (`~/viam/wt-isaac-sim-xarm6`), never in the shared `~/viam/viam-isaac-sim`
checkout, because another live Claude session works in that tree on `gripper`:

- a `xarm6` entry in `KNOWN_ASSETS` (USD + kinematics + the base-frame offset, measured),
- an `as1200` gripper spec beside `EPICK` in `asset_catalog.py`. `surface_gripper.py` derives
  its default shear limit from EPICK's cups (4 × 153 N × 0.5 = 305.6 N), so a second spec
  silently makes that default wrong for one of the two. `gripper_limits(attrs)` must take the
  spec instead of falling back to a module-level constant (from the engine session: a wrong
  50 N literal held every static test and dropped parts under acceleration),
- a DoCommand to set a texture file on a prim's material, so a restock can relabel a pooled
  package (see 4.3). Restock does **not** rescale props at runtime: rescaling a rigid body
  with cooked convex colliders is where PhysX misbehaves,
- [stretch] depth and `get_point_cloud` on the camera model (RealSense parity).

The engine-repo session has been told about the worktree. Its notes: add the new DoCommand
**after `add_usd` at the end** of the `world.py` dispatch chain, and take its version of the
"supported commands" string, so the two branches don't conflict on every rebase.

## 3. The cell

Units: Viam frames in mm, Isaac stage in metres. World origin is on the floor under the xArm6
base; +x points from the arm towards the shelf, +z up.

| Item | Pose / size (initial, confirmed by gate G2) |
|---|---|
| Shelf | 914 W (y) × 610 D (x) × ~1830 H, 4 levels. Front face at x ≈ +450 mm, centred on y = 0. Rendered from the USD scaled to exactly 914 × 610; level heights read from the USD, not assumed. |
| Table | ~750 mm top, ~600 × 600 mm or larger, between arm and shelf, x from ≈ −300 to +300. Fixed, collider. |
| xArm6 | on the table top at (0, 0, table_top). Reach 700 mm. |
| AS1200 gripper | on the xArm6 flange (`link6`), TCP offset from its spec. |
| RealSense | on the wrist, offset to the side of the gripper so the cups never block the view, looking along the tool axis. Viam frame `wrist-cam` parented to the arm. Isaac's `link6` frame is **not assumed** to match Viam's end-effector frame (on the UR they differ: urdf ee_link +x vs SVA +z). G2 measures the fixed `link6 → Viam EE` transform, and `shelf_spec.py` derives both the gripper offset and the camera `local_position` (Isaac side) from the Viam-side offsets through it. |
| Overview camera | fixed, behind and above the table, seeing the whole shelf (for you to watch, and for data capture). |
| [future] Base camera | on the mobile base in a later round. This round puts a stand-in fixed camera at base-camera height (~400 mm) so the label-reading work can start before the base exists. |

**Reach is the binding constraint.** An xArm6 reaches 700 mm. The shelf's back edge is
~1 m from the base, so a fixed arm reaches only the front part of the lower and middle levels.
That is the real geometry: on the mobile robot, the base moves along the shelf. For this
round:

- this round and the next are about **scanning labels**, not picking off the shelf. The
  envelope that matters is wrist-camera poses at 300–400 mm standoff looking at each level's
  front face, plus top-face labels in the front 250 mm. That is a much easier envelope than
  reaching the packages themselves,
- packages are staged within ~250 mm of the shelf front edge, labels mostly facing out,
- shelf picking (under a deck, front-face vs top-down suction, deck clearance) is a separate
  design problem and is out of scope this round. The gripper is proven on the table,
- gate G3 measures which scan poses the planner actually reaches, **with the shelf obstacles
  already in the frame system**. The numbers come from
  a sweep, not from the datasheet: the isaac-arcade cell lost a day to "datasheet reach" ≠
  "planner reach",
- table height and arm x-offset are tuned from that sweep, and the result is written into
  `shelf_spec.py`.

**[future]** The arm's Viam frame parent is `table` now. On the mobile robot it becomes
`base`, and nothing downstream changes.

## 4. Packages and labels

### 4.1 Kinds

| Kind | Size range (mm) | Base asset | Mass |
|---|---|---|---|
| small carton | 150–250 × 100–200 × 80–150 | `SM_CardBoxA/B` scaled | 0.3–1.5 kg |
| medium carton | 250–350 × 200–300 × 150–250 | `SM_CardBoxC/D` scaled | 1–4 kg |
| large carton | 350–450 × 250–350 × 200–300 | `SM_CardBoxD` scaled | 2–4.5 kg |
| envelope | 240 × 320 × 5 (A4/letter flat), 115 × 230 × 3 | authored, paper PBR | 0.05–0.2 kg |
| padded mailer | 250–350 × 180–250 × 20–40 | authored, kraft / white poly PBR with soft normal map | 0.1–0.5 kg |

All masses stay under the xArm6's 5 kg payload minus the gripper. Anisotropic scaling of a
carton stretches its tape and print texture. Each base asset gets a scale cap; anything over
the cap uses a different base asset.

### 4.2 Labels

- Generated PNGs (Pillow + `python-barcode` + `segno`/zxing-cpp writer), 4 × 6 in at 300 dpi for
  cartons, 4 × 3 in for envelopes.
- Content: a **fictional** carrier mark (no real carrier logos or names), sender block,
  recipient name, mailstop/desk, street address, a Code128 tracking number, and a DataMatrix
  encoding the package id. The recipient name in plain text is the thing the robot must
  eventually read. The DataMatrix lets a later round compare "read by barcode" against
  "read by OCR".
- Recipients come from `packages/roster.json`: about 30 made-up names, with first-name and
  surname collisions on purpose (two "Alex"es, a "J. Smith" and a "Jo Smith"), so recipient
  matching has a real failure mode. **[future]** Each entry gains a `slack_user_id`.
- Applied as a decal: a thin textured quad 0.3 mm proud of the chosen face, with a matte paper
  material and slight roughness. Sometimes rotated a few degrees, sometimes on the top face,
  and on 10% of packages on a face pointing away from the shelf front, so the robot has to
  look.

### 4.3 Random staging ("restock")

- `stocker.py` is pure Python and deterministic from a seed. It picks N packages (default
  8–14), assigns each a level, an x/y position and a yaw (0/90/180/270 ± 5°), and which face
  carries the label. It rejects overlaps, using footprints plus a 15 mm gap. Envelopes may
  lie flat or lean against a carton. Cartons may stack two high if both fit under the shelf
  above.
- **Runtime mechanism, pooled props:** the world config declares a pool of package props:
  ~16 cartons, 6 envelopes, 4 mailers, each with its decal prim. Each slot has a **fixed size**
  authored at boot (the pool spans the size ranges in 4.1). A restock picks which slots to
  use; it never rescales them. A restock:
  1. writes fresh label PNGs under a new per-restock filename,
  2. points each decal's texture at its new PNG (the new engine DoCommand; a new filename
     avoids the RTX texture cache),
  3. `place_props` puts each chosen prop on the shelf. Unused props are parked out of view
     under the floor, kinematic,
  4. steps physics until every package is at rest (or reports which one is not).
  This keeps every collider and mass authored at boot. Spawning USDs mid-run is where earlier
  cells broke.
- `manifest` returns the ground truth for each placed package: id, kind, dims, recipient,
  tracking, level, pose (from `prop_poses` after settling, not from the layout plan), and
  label face. It is the scoring oracle for the later label-reading rounds. It is never shown
  to a learner or robot program as an input.
- The restock seed and the manifest are logged together, so any scene can be rebuilt.

## 5. The Viam machine

Org `build-on-viam-remote`, new machine `package-shelf` (location to confirm), its own local
viam-server under the resource guard on a free port (the QC cell's server is already on :8096
and the system server on :8080). Created with `/local-viam-server`, config pushed with
`/viam-machine-config`. `configs/machine.json` is generated from `shelf_spec.py`, so poses
live in one place.

| Resource | Model | Notes |
|---|---|---|
| `isaac-sim` module | local, `~/viam/wt-isaac-sim-xarm6/run.sh` (worktree, branch `xarm6-package-shelf`) | `ISAAC_PYTHON` → the 6.1 venv |
| `package-shelf` module | local, this repo `module/run.sh` | stocker service only |
| `sim-world` | `erh:isaac-sim:world` | stage, lighting, the package pool and the static props (shelf, table, room) |
| `table` | `rdk:builtin:fake` generic | frame only: parent world, box geometry = the table's measured bounds |
| `shelf` | `rdk:builtin:fake` generic | frame anchor at the shelf's front-left-floor corner |
| `shelf-post-{fl,fr,bl,br}`, `shelf-level-{1..4}` | `rdk:builtin:fake` generic | frame parent `shelf`, one box geometry each. Viam allows one geometry per frame, so the shelf is several frames under one anchor and moving the shelf means editing one translation. |
| `floor`, `wall` | `rdk:builtin:fake` generic | thin boxes |
| `arm` | `erh:isaac-sim:arm` | `usd_path` xarm6, `kinematics_url` file:// xarm6_kinematics.json, frame parent `table` |
| `gripper` | `erh:isaac-sim:gripper` | AS1200, `parent_prim` = xarm6 `link6`, frame parent `arm`, capsule or box geometry |
| `wrist-cam` | `erh:isaac-sim:camera` | `parent_prim` link6, RealSense visual alongside, 1280 × 720 **RGB only this round** (`get_point_cloud` raises; depth is a stretch item), frame parent `arm` |
| `overview-cam`, `base-height-cam` | `erh:isaac-sim:camera` | fixed |
| `stocker` | `shrews-testing:package-shelf:stocker` (generic service) | depends on `sim-world`; `restock`, `manifest`, `clear` |
| `motion` | builtin | plans for `arm` + `gripper` against the frame system above |

**Collision objects come from the USD, not from my numbers.** `gen_obstacles.py` reads the
shelf's per-part world bounds from the running sim (`prim_bounds` on posts and shelf decks),
writes the frames, and the generated config is what gets pushed. Gate G4 checks the result
both ways.

Packages are dynamic, so they are not in the frame system. A motion call passes them as
`WorldState` obstacles (from the `manifest` for now, from perception later), the same way the
QC cell passes props through the world `obstacles` DoCommand.

## 6. Photorealism

- RTX real-time path tracing for captures, RTX real-time for the live loop. Measure the frame
  cost of each at 1280 × 720 before choosing the default.
- Lighting: a dome light with an interior HDRI plus one or two rect lights as ceiling panels.
  This follows the isaac-arcade lighting lessons (emissive tone-mapping, specular on black).
- Materials: the chrome wire shelving keeps its authored MDL, the cartons keep their scanned
  textures, the labels are matte paper, and the envelopes get a soft normal map.
- Camera: near clip set to 0.01 m. USD's default 1.0 m renders everything in reach black (a
  known trap). A realistic FOV per RealSense colour (69° × 42°). Slight noise and exposure
  later if a model needs it.
- Visual gate (G5): a still from `overview-cam` and from `wrist-cam` at 350 mm from a label,
  reviewed by you.

## 7. Phases and gates

Each phase ends on a measured gate. A phase is not done because the code runs.

| # | Phase | Gate (measured) |
|---|---|---|
| P0 | Bootstrap: repo, engine worktree, asset mirror (pruned per the nucleus-mirror recipe, `%20` symlinks), Isaac boots the empty stage under the guard. Machine creation once `viam login` is done. | **G0** Isaac boots under the guard; viam-server for `package-shelf` online in the app |
| P1 | Static scene: shelf (the candidate whose **native** size is closest to 914 × 610; near-uniform scale only, since non-uniform scaling visibly distorts wire gauge), table, room, lights, overview cam | **G1** measured shelf bounds 914 ± 2 × 610 ± 2 mm, scale factors reported; level heights recorded; overview still |
| P4 | Collision objects, from P1's measured bounds | **G4** (a) raycasts against each obstacle box face hit the USD within 3 mm; (b) a motion request whose straight line goes through a shelf deck plans around it; (c) a goal inside a post is rejected |
| P2 | xArm6 in Viam: USD + kinematics; base-frame offset measured | **G2** FK agreement: `GetEndPosition` (`end_effector_prim` = link6) vs Viam FK of the same joints ≤ 1 mm / 0.5° over 25 random configurations; joint order and signs checked one joint at a time. **Outputs the fixed `link6 → Viam EE` transform**, which `shelf_spec.py` uses for the gripper and camera mounts. Camera direction is settled by **photograph, not docstring**: four trial cameras on `link6` at different orientations, rendered together. The engine's `target` and `local_orientation_rpy_deg` go through different axis conventions, and the engine session had wrist cameras looking backwards down their own arm. |
| P3 | Scan-reach sweep and layout tuning, obstacles live | **G3** wrist-cam scan poses (300–400 mm standoff) for each level's front face, plus top-face poses over the front 250 mm: planner success map saved as a PNG. Table height and arm x are chosen so ≥ 2 levels are fully scannable. |
| P5 | AS1200 + RealSense mounted | **G5a** the gripper closes on a 1 kg carton **on the table**, lifts it 200 mm, holds it 5 s and releases it, 5/5. **G5b** wrist-cam still at 350 mm from a label. |
| P6 | Packages, labels, restock (fixed-size pool) | **G6** 20 seeds × 12 packages: 0 overlaps, 0 packages fallen or tipped after settling, manifest pose vs final pose ≤ 5 mm; labels decode (Code128 + DataMatrix via `zxing-cpp`) on ≥ 95% of outward labels from a wrist-cam pose 350 mm in front of each package. That decode rate shows the labels render readably, not that later perception will work. |
| P7 | Docs + handoff | README (run, restock, scene facts, traps), CLAUDE.md, memory note; module and config committed |

Order: P0 → P1 → P4 → P2 → (P3 ∥ P5) → P6 → P7. The obstacles exist before any reach is
measured, so the reach map can't be optimistic. P3 must finish before the layout is frozen
for P6.

### Measured so far (offline, pxr on the mirrored USDs)

| Asset | Native size (mm, x × y × z) | Consequence |
|---|---|---|
| `heavydutysteelshelving_a01` | 462 × 920 × 1829 | Width is right (920 ≈ 914). Depth needs ×1.32 to reach 610. Rather than stretching the posts, move the back posts and stretch only the decks; G1 reports which. Height 1829 = 6 ft. **Lead candidate.** |
| `wireshelving_a01` | 464 × 766 × 870 | Too short and narrow. Rejected. |
| `SM_RackShelf_01` | 4000 × 1077 × 370 | A warehouse beam section, not a unit. Rejected. |
| `SM_CardBoxA/B/C_01` | 700×500×500, 500³, 500×500×250 | Uniform downscale ×0.3–0.6 into parcel sizes. Uniform scale keeps the print and tape believable. |
| `SM_CardBoxD_04` | 380 × 250 × 149 | Parcel-sized as is |
| `SM_TableB` / `SM_TableA` | 800 × 2800 × 750 / 1750 × 2459 × 750 | Too long for a single arm. `SM_StandTableWork` is 469 × 401 × 653. A simple authored table or a pedestal may fit better. Decided in P1. |
| `xarm6.usd` | 337 × 205 × 645 | **Ships with the UFACTORY parallel gripper fixed to `link6` (`/UF_ROBOT/gripper`).** Deactivate that subtree before mounting the vacuum gripper. Joint limits match `xarm6_kinematics.json`. USD joint axes are all local Z, while the Viam file uses ±y/±z, so G2 checks signs joint by joint. |
| Kaya `realsense.usd` | 90 × 43 × 54, **Y-up** | Needs a Y→Z-up rotation on the reference |

## 8. Risks

| Risk | Mitigation |
|---|---|
| xArm6 USD base frame or joint zero ≠ Viam kinematics (UR needed a measured offset) | G2 measures it before anything depends on it. Fix in `KNOWN_ASSETS` with a comment saying where the number came from. |
| xArm6 drive gains (the UR5e was ~4 orders underdamped) | Set absolute gains and read effort alongside error, per the measured approach |
| Wire shelf decks are mesh lattices, so surface-gripper and collision behaviour is odd | Add an invisible flat collider plate per deck in the USD. The Viam obstacle uses the same plate. |
| Scaled cartons look stretched | Scale caps per base asset; pick the nearest base asset |
| Disk: 27 GB free (98% full) | Mirror only the used layers (QC cell: 1 GB → 171 MB). Captures go to `.scratch` and get pruned. |
| RAM 30 GB, ~18 GB available, guard OOM-kills at 14 GB | One Isaac at a time. If the QC cell is up, ask before stopping it. |
| Surface gripper silently stays Open: PhysX won't joint a cup to a body inside an articulation, and the shipped UFACTORY gripper on `link6` may be what the cup's raycast hits first | **Deactivate** (not just hide) `/UF_ROBOT/gripper`. Packages are plain rigid bodies, never articulations. Before trusting any failed grasp, `raycast` from the cup to see what PhysX sees. G5a starts with that raycast. |
| Lens offset ≠ tool standoff (the engine session once put a RealSense 320 mm down the tool axis, inside the part) | `shelf_spec.py` keeps flange→cup-face and flange→lens as separate named numbers; G5b checks the camera's world pose with `prim_poses` |
| AS1200 is unidentified | A parameterised spec; use the UFACTORY xArm vacuum gripper's dimensions until you confirm |

## 9. Open questions for you

1. **AS1200.** I can't find a gripper by that name. What is it (maker, link, or dimensions:
   body, cup count, cup diameter, layout, TCP length)? Until you answer I'll use the UFACTORY
   xArm vacuum gripper's geometry as a placeholder spec.
2. **Shelf.** How tall is it, and how many levels? I'm planning 4 levels at ~1.8 m, wire
   shelving.
3. **Machine location** in `build-on-viam-remote`: which existing location should it go in?
4. **Repo home**: `viam-labs/isaac-package-shelf`, or your personal account? I'll keep it
   local until you say.
5. **`viam login`**: the CLI here is logged out. Please run `! viam login`.

Nothing here needs an Isaac skill or the Viam MCP. `/local-viam-server` and
`/viam-machine-config` cover machine creation and config.
