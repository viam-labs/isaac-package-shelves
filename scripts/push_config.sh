#!/usr/bin/env bash
# Regenerate configs/machine.json (gitignored) from configs/cell.json and push it to the
# cloud machine. viam-server picks it up on its next config-watch tick; wait ~25 s and
# verify before measuring anything (a pushed change that has not propagated looks like
# one that failed).
# Needs VIAM_MACHINE_ID (the cloud machine's id) and VIAM_UPDATE_CONFIG (path to the
# viam-machine-config skill's update_config.py, which writes the config via the app API).
set -euo pipefail
cd "$(dirname "$0")/.."
: "${VIAM_MACHINE_ID:?set VIAM_MACHINE_ID to the Viam machine id}"
: "${VIAM_UPDATE_CONFIG:?set VIAM_UPDATE_CONFIG to update_config.py from the viam-machine-config skill}"
[ -f "$VIAM_UPDATE_CONFIG" ] || { echo "VIAM_UPDATE_CONFIG=$VIAM_UPDATE_CONFIG: no such file" >&2; exit 1; }
.venv/bin/python scripts/gen_machine_config.py
.venv/bin/python "$VIAM_UPDATE_CONFIG" --machine "$VIAM_MACHINE_ID" --config configs/machine.json
