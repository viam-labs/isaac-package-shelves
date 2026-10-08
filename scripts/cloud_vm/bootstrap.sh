#!/usr/bin/env bash
# VM startup script (runs as root on every boot; idempotent). Installs, in order:
#   1. the NVIDIA 580-branch driver (the branch erh:isaac-sim validates) - reboots once
#   2. Isaac Sim 6.1.0.0 into /opt/pkgshelf/isaac-venv (the version this cell was built
#      and measured on; erh:isaac-sim's own first_run would install 5.0 on 24.04, and is
#      skipped because the module config sets ISAAC_PYTHON)
#   3. the cell repo's venv (viam-sdk, pillow, zxing-cpp, numpy, usd-core)
#   4. viam-agent, once deploy.sh has put the machine's cloud config at /etc/viam.json
#      (never on a dataset-generator VM: datagen/vm.sh does not install one)
# Progress: /var/log/pkgshelf-bootstrap.log and /opt/pkgshelf/state/*
set -uo pipefail
exec >>/var/log/pkgshelf-bootstrap.log 2>&1
echo "=== bootstrap $(date -Is)"
ROOT=/opt/pkgshelf
STATE=$ROOT/state
mkdir -p "$STATE"
export DEBIAN_FRONTEND=noninteractive

if [ ! -f "$STATE/driver" ]; then
    apt-get update -qq
    apt-get install -y -qq build-essential libvulkan1 vulkan-tools libglu1-mesa libegl1 \
        libgomp1 libxt6 libxrandr2 python3.12-venv python3.12-dev rsync curl ca-certificates
    apt-get install -y -qq nvidia-driver-580-server || apt-get install -y -qq nvidia-driver-580
    touch "$STATE/driver"
    echo "driver installed; rebooting"
    reboot
    exit 0
fi
nvidia-smi --query-gpu=name,driver_version,memory.total --format=csv,noheader \
    | tee "$STATE/gpu.txt"

if [ ! -f "$STATE/isaac" ]; then
    python3.12 -m venv "$ROOT/isaac-venv"
    "$ROOT/isaac-venv/bin/pip" install -q --upgrade pip
    "$ROOT/isaac-venv/bin/pip" install -q "isaacsim[all,extscache]==6.1.0.0" \
        --extra-index-url https://pypi.nvidia.com \
        && "$ROOT/isaac-venv/bin/pip" install -q viam-sdk pillow zxing-cpp \
        && touch "$STATE/isaac"
fi

if [ -d "$ROOT/isaac-package-shelf" ] && [ ! -f "$STATE/repo-venv" ]; then
    python3.12 -m venv "$ROOT/isaac-package-shelf/.venv"
    "$ROOT/isaac-package-shelf/.venv/bin/pip" install -q viam-sdk pillow zxing-cpp numpy usd-core pytest \
        && touch "$STATE/repo-venv"
fi

if [ -f /etc/viam.json ] && ! systemctl is-enabled viam-agent >/dev/null 2>&1; then
    curl -fsSL https://storage.googleapis.com/packages.viam.com/apps/viam-agent/install.sh -o /tmp/viam-agent-install.sh
    sh /tmp/viam-agent-install.sh </dev/null && touch "$STATE/agent"
fi
echo "=== bootstrap done $(date -Is): $(ls $STATE | tr '\n' ' ')"
