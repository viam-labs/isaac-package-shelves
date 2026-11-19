#!/usr/bin/env bash
# Put the cell on the VM and hand the Viam machine to it.
#   1. stop any local viam-server for this machine (one server per part secret)
#   2. copy the cell repo (code + authored and mirrored assets) and the engine branch
#   3. install the machine's cloud config as /etc/viam.json (viam-agent reads it)
#   4. on the VM: build the stage and the package pool (their USDs hold absolute paths)
#   5. push the machine config with the VM's paths
#   6. re-run the bootstrap so it installs the repo venv and viam-agent
set -euo pipefail
HERE="$(cd "$(dirname "$0")" && pwd)"
REPO="$(cd "$HERE/../.." && pwd)"
ENGINE="$HOME/viam/wt-isaac-sim-xarm6"
. "$HERE/vm.env"
G=(--project "$PROJECT" --zone "$ZONE")
ssh_vm() { gcloud compute ssh "$VM" "${G[@]}" --command "$*"; }

LOG="$REPO/.scratch/runs/cloud.log" "$REPO/scripts/local_down.sh" || true

ssh_vm "sudo mkdir -p /opt/pkgshelf && sudo chown \$USER /opt/pkgshelf"
tar -C "$REPO/.." -czf - --exclude='.venv' --exclude='.scratch' --exclude='secrets' \
    --exclude='assets/generated' --exclude='.git' "$(basename "$REPO")" \
    | ssh_vm "tar -C /opt/pkgshelf -xzf - && rm -rf /opt/pkgshelf/isaac-package-shelf.tmp"
tar -C "$ENGINE/.." -czf - --exclude='.git' --exclude='__pycache__' --exclude='.venv' \
    --exclude='.scratch' "$(basename "$ENGINE")" \
    | ssh_vm "rm -rf /opt/pkgshelf/viam-isaac-sim && tar -C /opt/pkgshelf -xzf - && mv /opt/pkgshelf/$(basename "$ENGINE") /opt/pkgshelf/viam-isaac-sim"
gcloud compute scp "${G[@]}" "$REPO/secrets/viam-server.json" "$VM:/tmp/viam.json"
ssh_vm "sudo install -m 600 /tmp/viam.json /etc/viam.json && rm /tmp/viam.json"
ssh_vm "sudo google_metadata_script_runner startup"
# module/run.sh starts the cell module with uv; viam-agent runs modules as root
ssh_vm "sudo test -x /root/.local/bin/uv || curl -LsSf https://astral.sh/uv/install.sh | sudo -H sh"
ssh_vm "cd /opt/pkgshelf/isaac-package-shelf && .venv/bin/python shelf/build_tool.py >/dev/null && .venv/bin/python shelf/build_stage.py && .venv/bin/python packages/pool.py >/dev/null && echo built"
"$REPO/.venv/bin/python" "$REPO/scripts/gen_machine_config.py" --target vm --out "$REPO/configs/machine-vm.json"
"$REPO/.venv/bin/python" ~/.claude/skills/viam-machine-config/update_config.py \
    --machine 5998c5de-829b-4eef-941a-79598e0ccff8 --config "$REPO/configs/machine-vm.json"
echo "deployed; viam-agent on $VM now runs the package-shelf machine"
