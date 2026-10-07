#!/usr/bin/env bash
# Regenerate configs/machine.json from configs/cell.json and push it to the cloud machine.
# viam-server picks it up on its next config-watch tick; wait ~25 s and verify before
# measuring anything (a pushed change that has not propagated looks like one that failed).
set -euo pipefail
cd "$(dirname "$0")/.."
.venv/bin/python scripts/gen_machine_config.py
.venv/bin/python ~/.claude/skills/viam-machine-config/update_config.py \
    --machine 5998c5de-829b-4eef-941a-79598e0ccff8 --config configs/machine.json
