# Plan: an unlisted registry deployment under build-on-viam-remote

Goal: the package-shelf machine runs from **registry modules**, the way erh/viam-isaac-sim
intends, instead of local modules and hand-installed Isaac. A GPU machine needs only
viam-agent and the machine's cloud config; the modules install Isaac Sim themselves.

Status: plan. Nothing is uploaded yet. The engine side (merge of erh main, selectable
Isaac version) is done on branch `xarm6-package-shelf` (`ffe6f29`, `9be1e05`).

## What gets published

| Module | Registry id | Visibility | Models |
|---|---|---|---|
| Isaac engine (erh:isaac-sim; source: upstream `viam-modules/viam-isaac-sim`, camera noise in viam-modules/viam-isaac-sim#101) | `build-on-viam-remote:isaac-sim` | `public_unlisted` | `build-on-viam-remote:isaac-sim:{world,arm,camera,base,gripper}` |
| Stocker + cell assets | `build-on-viam-remote:package-shelf` | `public_unlisted` | `build-on-viam-remote:package-shelf:stocker` |

Org: `build-on-viam-remote` (id `cc9e8c93-0789-4621-97f2-956b3a448621`, namespace
`build-on-viam-remote`). Unlisted: installable by anyone who has the id, not shown in
registry search. **Visibility is effectively one-way**: once a machine in another org
uses a version, the registry refuses to make the module private (and that then breaks
`viam module upload`), so decide on unlisted vs private before the first upload.

Versions start as prereleases (`0.1.0-rc0`, `-rc1`, ...), as the pallet modules do,
until a full cycle has run on the cloud machine.

## Changes needed before the first upload

### Engine (`build-on-viam-remote:isaac-sim`)

1. **Model namespace.** Today `src/isaac_module/__init__.py` hard-codes `NAMESPACE =
   "erh"`; the registry requires model names under the module's own namespace. Derive it
   from `meta.json`'s `module_id` (fallback `erh`), so one source tree builds either
   module, and the fork's `meta.json` carries `build-on-viam-remote:isaac-sim`.
2. **meta.json** for the fork: module_id, `"visibility": "public_unlisted"`, url (wherever
   the source ends up; see Decisions), the five models.
3. **Package.** `make module.tar.gz` (upstream's Makefile: run.sh, first_run.sh,
   pyproject.toml, uv.lock, meta.json, src). Uploaded with
   `viam module upload --version 0.1.0-rc0 --platform linux/amd64 --upload module.tar.gz`
   - no cloud build needed, so the source does not have to be on GitHub first.
4. **Isaac version in the machine config**: `"env": {"ISAAC_SIM_VERSION": "6.1.0.0"}` (or
   leave it unset for 5.0.0 once the cell is verified there), and
   `"first_run_timeout": "2h0m0s"` - the first install downloads 10 GB+.

### Cell (`build-on-viam-remote:package-shelf`)

Today the stocker module and the scene are files on this workstation, and the machine
config holds absolute paths into the repo. For a registry module:

1. **Ship the assets in the module**: mirrored nucleus subset (~240 MB), shelf parts,
   fonts, roster, `configs/cell.json`. The tarball limit is fine; upload time is the cost.
2. **Build on the machine, not here.** The module's `first_run.sh` (or its first start)
   builds the stage and the package pool into `$VIAM_MODULE_DATA`, because their USDs hold
   absolute paths. Its venv (viam-sdk, pillow, zxing-cpp, numpy, usd-core) is a uv project
   like the engine's.
3. **Tell the world where the stage is.** Two options:
   - the stocker writes the stage to a fixed path under `/opt/pkgshelf` and the world's
     `usd_stage` names it (simple; needs root, which viam-agent has), or
   - a world DoCommand to open a stage after boot (engine change; avoids fixed paths).
   Prefer the first for rc0.
4. **Config generation** keeps working: `gen_machine_config.py --target registry` emits
   `{"type": "registry", "module_id": ..., "version": ...}` entries and the
   `build-on-viam-remote:*` model names, and drops local executable paths.

## Deployment steps (once the above is done)

1. `viam module create --name isaac-sim --org-id cc9e8c93-...` and the same for
   `package-shelf` (creates the registry entries).
2. Upload both at `0.1.0-rc0`.
3. Create the GPU machine (GCP g2-standard-8, one L4, Ubuntu 24.04 - `scripts/cloud_vm/`
   trimmed to: create VM, install viam-agent with `/etc/viam.json`). Let `first_run.sh`
   install the 580 driver; reboot once.
4. Push the registry-flavoured config to `package-shelf`. viam-agent pulls both modules;
   first_run installs Isaac (`ISAAC_SIM_VERSION`) and builds the scene.
5. Verify with the existing probes against the cloud machine: frames_check (G2),
   obstacle_check (G4), grip_check (G5a), restock_sweep + label_read (G6), demo_video.
   Same gates, same numbers expected.

## Isaac 5.0 vs 6.1

The cell was built and measured on 6.1.0.0. erh's default is 5.0.0. The engine code
already tolerates both (version-dependent imports are guarded), but the mirrored assets
are Isaac 6.1's - robot-schema layers on the xArm6 and D455 may not read on 5.0. That is
the 5.0 trial: same machine, `ISAAC_SIM_VERSION=5.0.0`, gates G2/G4/G5a/G6.

It cannot run on the development workstation: its driver (595) crashes Isaac 5.x's RTX
renderer, and a second Isaac install does not fit the disk (24 GB free). It runs on the
GCP VM (driver 580).

## Decisions (Brandon, 2026-10-07)

1. Visibility: **`public_unlisted`** for both modules.
2. Engine source: the upstream module **`viam-modules/viam-isaac-sim`**; this cell's
   engine additions go there as pull requests (camera noise: viam-modules/viam-isaac-sim#101).
   Uploads are tarballs built locally (`make module.tar.gz`).
3. Default Isaac version for this cell: 6.1 (measured) unless the 5.0 trial passes.
