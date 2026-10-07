# isaac-package-shelf

A photorealistic Isaac Sim 6.1 mailroom cell driven through Viam: steel shelves stocked
with labelled cartons and envelopes, and an xArm6 with a UFACTORY AS1200 vacuum gripper
and a RealSense D455 on a table in front of them. It is round one of a mobile robot that
finds packages, reads who they are for, and tells that person on Slack (later rounds:
mobile base, reading labels, recipient lookup, Slack).

**Viam machine:** `package-shelf` in org `build-on-viam-remote`, location
`build-package-simulations` (machine `5998c5de-829b-4eef-941a-79598e0ccff8`, part
`3cda2506-bb59-45cd-bb7e-9437d26968df`, `package-shelf-main.1zar8qawgv.viam.cloud`). The
simulator runs on this workstation; the machine's viam-server runs here, under the
resource guard.

## What is on the machine

| Resource | Model | What it is |
|---|---|---|
| `sim-world` | `erh:isaac-sim:world` | Isaac Sim on the generated stage (shelves, table, room, lights) and the 26-package pool |
| `arm` | `erh:isaac-sim:arm` | xArm6 (Isaac's USD with its finger gripper switched off), kinematics from `viam-ufactory-xarm` |
| `gripper` | `erh:isaac-sim:gripper` (`model: as1200`) | AS1200 suction (Isaac surface gripper); collision boxes match `viam:ufactory:vacuum_gripper`, plus the D455 body |
| `wrist-cam` | `erh:isaac-sim:camera` | the D455's own colour lens (OV9782, ~90 deg HFOV), 1280x720, on the gripper case |
| `overview-cam` | `erh:isaac-sim:camera` | fixed view of the station's shelf |
| `shelf-a`, `shelf-b` + `…-post-*`, `…-level-*` | `rdk:builtin:fake` | each shelf as an anchor frame with one collision box per post and level |
| `table`, `floor` | `rdk:builtin:fake` | collision boxes |
| `motion` | builtin | plans around all of the above |
| `stocker` | `viam-labs:package-shelf:stocker` | restocks the shelves; DoCommand `restock`, `manifest`, `obstacles`, `clear` |

`erh:isaac-sim` runs as a local module from the engine branch `xarm6-package-shelf`
(worktree `~/viam/wt-isaac-sim-xarm6`), whose source is the private fork
`btshrewsbury-viam/viam-isaac-sim` (erh's main merged in). It adds: the xArm6 as a known
asset, the AS1200 gripper, drive gains/targets/home that survive `world.reset()`,
sensor-body cameras (the D455), `set_textures`, `place_props` with `upright`, and a
selectable Isaac version (`ISAAC_SIM_VERSION`). Registry deployment plan:
`docs/deploy-registry.md`.

## Changing the cell

Everything with a dimension comes from **`configs/cell.json`**:

- **Shelves**: any number. Each has a pose (`front_center_mm`, `facing_deg`), `width_mm`,
  `depth_mm`, `height_mm`, and `levels_mm` (the top of each deck). Add a level, move one,
  make a shelf taller: the visual shelf, its colliders, the Viam obstacle boxes and the
  stocker's layout all follow.
- **Station**: the table and arm. `station.shelf` names the shelf it faces; change it to
  move the arm to another shelf. `standoff_mm`, `lateral_mm`, `table_top_mm` place it.

Then:

```bash
.venv/bin/python shelf/build_stage.py      # regenerate the USD stage
scripts/push_config.sh                     # regenerate + push the machine config
# restart the cell (below) so Isaac loads the new stage
```

## Running it

```bash
scripts/cloud_up.sh > .scratch/runs/cloud.log 2>&1 &     # cloud machine, guarded
LOG=.scratch/runs/cloud.log scripts/wait_ready.sh
LOG=.scratch/runs/cloud.log scripts/local_down.sh       # stop
```

`scripts/local_up.sh` runs the same config on a local-only viam-server (no cloud, no auth,
`localhost:8097`). Probes reach the cloud machine with
`PKGSHELF_SECRETS=secrets/cloud.json` (an API key; `secrets/` is not committed).

Restock from anywhere through Viam:

```python
stocker = Generic.from_robot(robot, "stocker")
await stocker.do_command({"command": "restock", "seed": 7, "count": 12})
```

The answer is the manifest: for each package its recipient (from its label), shelf,
level, and settled pose. It is ground truth for scoring a label reader, never an input to
one.

## Setup from scratch

```bash
python3 -m venv .venv && .venv/bin/pip install viam-sdk pillow zxing-cpp numpy usd-core pytest
.venv/bin/python scripts/mirror_assets.py <paths…>   # see PLAN.md for the list
~/viam/isaac-arcade/.venv-isaac/bin/python shelf/extract_parts.py
.venv/bin/python shelf/build_stage.py
.venv/bin/python packages/pool.py
.venv/bin/pytest tests
```

Isaac runs from `~/viam/isaac-arcade/.venv-isaac` (Isaac Sim 6.1; 5.1 crashes on driver
595). `scripts/run_guarded.sh` caps RAM, kills on GPU-memory or disk exhaustion, keeps
TMPDIR out of `/tmp`, and refuses a second Isaac.

## What has been measured

| Gate | Result |
|---|---|
| G1 shelf size | built shelves match the spec to 0.1 mm (posts 70 x 70, 914.4 x 609.6 x 1828.8) |
| G2 arm FK | Isaac's link6 vs Viam FK: <= 0.04 mm over 26 configurations; link6 = Viam EE turned 180 deg about the tool axis |
| G4 obstacles | 88 PhysX rays at Viam's boxes hit their own colliders at 0.0 mm; moves plan around decks; goals inside posts are refused |
| G6 placement | 240/240 packages (20 seeds) upright and in place, worst 0.4 mm |
| G5a gripper | 5/5 pick, lift 200 mm, hold 5 s, release; a 30 mm hover holds nothing |
| G6 labels | DataMatrix read on 10/10 front carton labels the arm reached at 300 mm; 1/3 top labels on flat mail (oblique); Code128 0/13 (0.61 mm bars are below 2 px at 300 mm) |
| Reach | from the default table, levels 3-5 of the faced shelf; levels 1-2 are below the table top |
| Station move | station.shelf = shelf-b: table and arm rebuilt in front of shelf-b (arm at y 1250), wrist camera reads labels there |

## Traps (each cost a run)

- Isaac's xArm6 authors soft drives (stiffness ~4e3, damping ~2) and a joint-3 target of
  -84 deg that reaches into a shelf 450 mm away. Gains, targets and the initial joint
  state are now written into USD and home is the articulation default: any
  `world.reset()` (a gripper rig triggers one) otherwise undoes them.
- Isaac's Camera wrapper re-authors the xform of a camera prim it adopts: the D455's own
  lens ended up 1.1 m in front of its housing. The engine copies that lens onto a new
  camera instead.
- Mirror an Isaac base material's texture folder (`Metals/Aluminum_Cast/…`) along with its
  `.mdl`, or textures silently fail to resolve.
- `place_props` keeps a body's tilt by default; restocks pass `upright: true` or a fallen
  package goes back on the shelf upside down.
- A USD `Mesh` referenced onto a prim defined as `Xform` vanishes; reference from an
  untyped child.
