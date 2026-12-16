# isaac-package-shelves

A photorealistic Isaac Sim 6.1 mailroom hallway driven through Viam. Four steel shelf units
stand along one wall of a hallway. People put cartons on them, take them away, and move them.
Four RGB-D cameras on the opposite wall watch the shelves, and an xArm6 sweeps the first unit.
The simulator also logs exactly what each person did, so a shelf monitor can be scored
against it.

## The cell

All dimensions come from `configs/cell.json`:

- **Shelves**: `shelf-a` to `shelf-d`, steel units on one wall facing the hallway (fronts at
  x 450 mm, 1000 mm apart). The opposite wall is at x -1350 mm.
- **Arm**: an xArm6 on a table in front of `shelf-a`. It carries a UFACTORY AS1200 vacuum
  gripper and a RealSense D455 wrist camera, and it sweeps `shelf-a` to find and read labels.
- **Hall cameras**: `hall-cam-a` to `hall-cam-d`, D455-like RGB-D cameras on the opposite
  wall, one per unit (480 x 768 portrait).
- **Sensor noise**: the engine camera adds RealSense-like noise (`extras.noise`): depth
  quantisation, holes, dark-surface dropout, range limits and pose error.
- **Packages**: a pool of labelled cartons and flat mail with fictional recipients
  (`packages/roster.json`).

| Resource | Model | What it is |
|---|---|---|
| `sim-world` | `isaac-sim:world` | Isaac Sim on the generated stage and the package pool |
| `arm`, `gripper`, `wrist-cam` | `isaac-sim:{arm,gripper,camera}` | the xArm6, the AS1200 and the D455 |
| `hall-cam-a..d` | `isaac-sim:camera` | the hall cameras |
| `shelf-*`, `table`, `floor` | `rdk:builtin:fake` | collision boxes for the motion planner |
| `stocker` | `package-shelf:stocker` | restocks, and simulates people (below) |
| `package-buddy-main` | `viam:package-buddy` | the arm's sweep, and `hall_watch`, the shelf monitor |

## The stocker

```python
stocker = Generic.from_robot(robot, "stocker")
await stocker.do_command({"command": "restock", "seed": 7, "count": 12})
await stocker.do_command({"command": "people", "seed": 1, "fill": 10, "actions": 20})
await stocker.do_command({"command": "people_status"})   # running, stopped, error, events, placed
await stocker.do_command({"command": "people_stop"})     # ends after the current action
```

- `restock`, `manifest`, `obstacles`, `clear`: these set up a whole scene.
- `put`, `take`, `move`: one person changes one carton. Each command takes an optional
  `slot`, and `put`/`move` also take `shelves` and `levels`. Unknown shelf names are an error.
- `people`: runs a seeded timeline of these actions in the background.
  - If too many attempts in a row are skipped, the timeline stops and `people_status` reports
    an error.
  - `people_reset` parks everything.

Each action is logged with its wall-clock time, sim time, origin, destination and settled
pose. These logs are ground truth for scoring only and are never an input to the robot.
`module/main.py` documents every command.

## Build

You need:

- a Python 3.12 venv with `viam-sdk pillow zxing-cpp numpy usd-core py-trees pytest`;
- Isaac Sim 6.1 assets, which `scripts/mirror_assets.py` fetches from NVIDIA's public
  bucket.

NVIDIA's shelving mesh and UFACTORY's CAD are not in this repo (see
`THIRD_PARTY_NOTICES.md`).

```bash
python3 -m venv .venv && .venv/bin/pip install viam-sdk pillow zxing-cpp numpy usd-core py-trees pytest
.venv/bin/python scripts/mirror_assets.py --list assets/mirror_list.txt   # Isaac assets
.venv/bin/python shelf/extract_parts.py    # -> assets/authored/shelf_parts.usdc
.venv/bin/python shelf/build_tool.py       # wrist tool assets
.venv/bin/python shelf/build_stage.py      # -> assets/generated/cell.usda
.venv/bin/python packages/pool.py          # the labelled package pool
.venv/bin/python scripts/gen_machine_config.py   # -> configs/machine.json (not committed)
.venv/bin/python -m pytest -q tests
```

`PKGSHELF_DATA` moves the mirrored and generated assets out of `assets/`. After you edit
`configs/cell.json`, rebuild the stage and regenerate the machine config.

Building and the tests need only this repo. Without a pool, the tests that need one are
skipped. The label-reader tests also need `rapidocr-onnxruntime`; `uv sync` installs it
with the rest of `pyproject.toml`.

## Run

Running the cell needs engine features and a module that are not published yet:

- **The engine**: the `viam-isaac-sim` module (`viam-modules/viam-isaac-sim`) with this
  cell's additions.
  - Camera noise is proposed upstream in viam-modules/viam-isaac-sim#101.
  - The rest is not upstream yet: the xArm6 and AS1200 assets, and the world commands
    `place_props`, `set_textures` and `set_masses`, and `render_every`.
  - Set `PKGSHELF_ENGINE` to the checkout.
  - The generated config names the engine's models `build-on-viam-remote:isaac-sim:*`.
    `PKGSHELF_ENGINE_NS` changes that for a build that registers another namespace (for
    example `viam-labs:isaac-sim`).
- **package-buddy** (`viamrobotics/package-buddy`, private) runs the sweep and
  `hall_watch`. Set `PKGSHELF_PACKAGE_BUDDY` to the checkout.
- **Isaac Sim 6.1 Python**: set `PKGSHELF_ISAAC_PYTHON` to its interpreter. 5.1 crashes on
  driver 595.

Run the cell locally, or on your own cloud machine:

```bash
scripts/local_up.sh                  # local-only viam-server on localhost:8097, no cloud
VIAM_MACHINE_ID=<machine-id> VIAM_UPDATE_CONFIG=<path>/update_config.py \
    scripts/push_config.sh           # regenerate and push the config to a cloud machine
scripts/cloud_up.sh                  # run that machine here (secrets/viam-server.json)
```

`scripts/run_guarded.sh` launches Isaac. It caps RAM, stops the run when GPU memory or disk
runs out, and refuses to start a second Isaac. A GCP GPU VM works too: copy
`scripts/cloud_vm/vm.env.example` to `vm.env`, then run `create_vm.sh` and `deploy.sh`.

To score the monitor:

1. Record a people timeline with the hall cameras: `probes/people_record.py`.
2. Replay the recording through package-buddy's shelf_watch core with the camera noise
   added offline: `probes/watch_replay.py`.
3. Or score hall_watch as it ran live: `probes/watch_live_score.py`.

The design and results are in `docs/hallway-monitor-plan.md`.

## More

- `PLAN.md`: decisions, gates and status.
- `docs/`: the behavior tree, the vacuum tool, the web app, registry deployment and reviews.
- `configs/cell-fork-infeed.json`: the earlier fork and infeed variant.
- Traps: Isaac's drive gains, targets and home are undone by `world.reset()` unless they are
  authored in USD. Mirror a material's texture folder along with its `.mdl`. Restocks place
  packages with `upright: true`.
