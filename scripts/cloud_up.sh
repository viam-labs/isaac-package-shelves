#!/usr/bin/env bash
# Run the CLOUD machine package-shelf (org build-on-viam-remote, location
# build-package-simulations) on this workstation, under the resource guard.
# Bootstrap config (part secret): secrets/viam-server.json, made by the local-viam-server
# skill. The robot config itself lives in the cloud; push it with scripts/push_config.sh.
# Log: .scratch/runs/cloud.log
set -euo pipefail
cd "$(dirname "$0")/.."
export MAX_SECONDS="${MAX_SECONDS:-36000}"
exec scripts/run_guarded.sh /opt/viam/bin/viam-server -config secrets/viam-server.json
