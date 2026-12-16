#!/usr/bin/env bash
# Put the cell on the VM and hand the Viam machine to it.
#   1. stop any local viam-server for this machine (one server per part secret)
#   2. copy the cell repo (code + authored and mirrored assets) and the engine branch
#   3. install the machine's cloud config as /etc/viam.json (viam-agent reads it)
#   4. on the VM: extract the shelf parts if they weren't copied (shelf_parts.usdc is not
#      in the repo; the repo venv has usd-core and numpy), then build the tool, the stage
#      and the package pool (their USDs hold absolute paths)
#   5. push the machine config with the VM's paths
#   6. re-run the bootstrap so it installs the repo venv and viam-agent
# Needs: vm.env (copy vm.env.example), VIAM_MACHINE_ID (the cloud machine's id) and
# VIAM_UPDATE_CONFIG (path to the viam-machine-config skill's update_config.py).
# PKGSHELF_ENGINE (as for gen_machine_config.py) is the viam-isaac-sim checkout to ship
# (default ~/viam/wt-isaac-sim-xarm6).
set -euo pipefail
HERE="$(cd "$(dirname "$0")" && pwd)"
REPO="$(cd "$HERE/../.." && pwd)"
ENGINE="${PKGSHELF_ENGINE:-$HOME/viam/wt-isaac-sim-xarm6}"
: "${VIAM_MACHINE_ID:?set VIAM_MACHINE_ID to the Viam machine id}"
: "${VIAM_UPDATE_CONFIG:?set VIAM_UPDATE_CONFIG to update_config.py from the viam-machine-config skill}"
[ -f "$VIAM_UPDATE_CONFIG" ] || { echo "VIAM_UPDATE_CONFIG=$VIAM_UPDATE_CONFIG: no such file" >&2; exit 1; }
[ -f "$HERE/vm.env" ] || { echo "$HERE/vm.env missing: copy vm.env.example and fill it in" >&2; exit 1; }
. "$HERE/vm.env"
G=(--project "$PROJECT" --zone "$ZONE")
ssh_vm() { gcloud compute ssh "$VM" "${G[@]}" --command "$*"; }
DEST=/opt/pkgshelf/isaac-package-shelf     # gen_machine_config.py's "vm" target

LOG="$REPO/.scratch/runs/cloud.log" "$REPO/scripts/local_down.sh" || true

ssh_vm "sudo mkdir -p /opt/pkgshelf && sudo chown \$USER /opt/pkgshelf"
# the checkout's directory name may differ (e.g. isaac-package-shelves): unpack it as $DEST
tar -C "$REPO/.." -czf - --exclude='.venv' --exclude='.scratch' --exclude='secrets' \
    --exclude='assets/generated' --exclude='.git' "$(basename "$REPO")" \
    | ssh_vm "rm -rf /opt/pkgshelf/.incoming && mkdir /opt/pkgshelf/.incoming && tar -C /opt/pkgshelf/.incoming -xzf - \
        && mkdir -p $DEST && cp -a /opt/pkgshelf/.incoming/$(basename "$REPO")/. $DEST/ && rm -rf /opt/pkgshelf/.incoming"
tar -C "$ENGINE/.." -czf - --exclude='.git' --exclude='__pycache__' --exclude='.venv' \
    --exclude='.scratch' "$(basename "$ENGINE")" \
    | ssh_vm "rm -rf /opt/pkgshelf/viam-isaac-sim && tar -C /opt/pkgshelf -xzf - \
        && { [ $(basename "$ENGINE") = viam-isaac-sim ] || mv /opt/pkgshelf/$(basename "$ENGINE") /opt/pkgshelf/viam-isaac-sim; }"
gcloud compute scp "${G[@]}" "$REPO/secrets/viam-server.json" "$VM:/tmp/viam.json"
ssh_vm "sudo install -m 600 /tmp/viam.json /etc/viam.json && rm /tmp/viam.json"
ssh_vm "sudo google_metadata_script_runner startup"
# module/run.sh starts the cell module with uv; viam-agent runs modules as root
ssh_vm "sudo test -x /root/.local/bin/uv || curl -LsSf https://astral.sh/uv/install.sh | sudo -H sh"
ssh_vm "cd $DEST && { test -f assets/authored/shelf_parts.usdc || .venv/bin/python shelf/extract_parts.py; } \
    && .venv/bin/python shelf/build_tool.py >/dev/null && .venv/bin/python shelf/build_stage.py \
    && .venv/bin/python packages/pool.py >/dev/null && echo built"
"$REPO/.venv/bin/python" "$REPO/scripts/gen_machine_config.py" --target vm --out "$REPO/configs/machine-vm.json"
"$REPO/.venv/bin/python" "$VIAM_UPDATE_CONFIG" --machine "$VIAM_MACHINE_ID" --config "$REPO/configs/machine-vm.json"
echo "deployed; viam-agent on $VM now runs the package-shelf machine"
