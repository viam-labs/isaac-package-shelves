#!/usr/bin/env bash
# Stop the VM (keeps its disk, ~$0.03/h for 200 GB; start with `gcloud compute instances start`).
set -euo pipefail
cd "$(dirname "$0")"; . ./vm.env
gcloud compute instances stop "$VM" --project "$PROJECT" --zone "$ZONE"
