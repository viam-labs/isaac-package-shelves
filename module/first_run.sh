#!/usr/bin/env bash
# One-time setup when viam-server installs this module (meta.json "first_run"), the same
# pattern as the isaac-sim module: everything the cell needs is fetched and built here, on
# the machine that runs it.
#   - uv and this module's venv (python 3.12: viam-sdk, pillow, zxing-cpp, numpy, usd-core)
#   - the Isaac 6.1 nucleus assets the cell uses (~240 MB, assets/mirror_list.txt)
#   - the shelf parts (shelf/extract_parts.py: cut from the mirrored Isaac shelving, not
#     shipped), then the stage (shelves, table, room) and the package pool, built from configs/cell.json
# into $PKGSHELF_DATA (the module's env; defaults to $VIAM_MODULE_DATA). The machine
# config's world and props point at that directory, so it must match.
set -euo pipefail
cd "$(dirname "$0")/.."
log() { echo "package-shelf first_run: $*"; }

export PKGSHELF_DATA="${PKGSHELF_DATA:-${VIAM_MODULE_DATA:-$PWD/assets}}"
mkdir -p "$PKGSHELF_DATA"
log "data directory $PKGSHELF_DATA"

export PATH="$PATH:$HOME/.local/bin"
if ! command -v uv >/dev/null 2>&1; then
    curl -LsSf https://astral.sh/uv/install.sh | sh
fi
uv sync --no-dev

log "mirroring Isaac assets"
uv run --no-dev python scripts/mirror_assets.py --list assets/mirror_list.txt
cp assets/authored/xarm6_kinematics.json "$PKGSHELF_DATA/xarm6_kinematics.json"
cp packages/roster.json "$PKGSHELF_DATA/roster.json"
if [ ! -f assets/authored/shelf_parts.usdc ]; then
    log "extracting the shelf parts from the Isaac shelving asset"
    uv run --no-dev python shelf/extract_parts.py
fi
log "building the stage and the package pool"
uv run --no-dev python shelf/build_stage.py
uv run --no-dev python packages/pool.py
log "done"
