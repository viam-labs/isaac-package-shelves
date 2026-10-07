#!/usr/bin/env bash
# Create the GPU VM with bootstrap.sh as its startup script. Needs `gcloud auth login`.
set -euo pipefail
cd "$(dirname "$0")"
. ./vm.env
gcloud compute instances create "$VM" --project "$PROJECT" --zone "$ZONE" \
    --machine-type "$MACHINE_TYPE" --maintenance-policy TERMINATE \
    --image-family "$IMAGE_FAMILY" --image-project "$IMAGE_PROJECT" \
    --boot-disk-size "${DISK_GB}GB" --boot-disk-type pd-balanced \
    --metadata-from-file startup-script=bootstrap.sh \
    --labels purpose=isaac-package-shelf,owner=brandon-shrewsbury
