#!/usr/bin/env bash
# Create the GPU VM with bootstrap.sh as its startup script. Needs `gcloud auth login`,
# vm.env (copy vm.env.example) and VM_OWNER (the VM's owner label, e.g. your name).
set -euo pipefail
: "${VM_OWNER:?set VM_OWNER to the owner label for the VM (lowercase letters, digits, dashes)}"
cd "$(dirname "$0")"
[ -f vm.env ] || { echo "scripts/cloud_vm/vm.env missing: copy vm.env.example and fill it in" >&2; exit 1; }
. ./vm.env
gcloud compute instances create "$VM" --project "$PROJECT" --zone "$ZONE" \
    --machine-type "$MACHINE_TYPE" --maintenance-policy TERMINATE \
    --image-family "$IMAGE_FAMILY" --image-project "$IMAGE_PROJECT" \
    --boot-disk-size "${DISK_GB}GB" --boot-disk-type pd-balanced \
    --metadata-from-file startup-script=bootstrap.sh \
    --labels purpose=isaac-package-shelf,owner="$VM_OWNER"
