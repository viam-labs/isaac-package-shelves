#!/usr/bin/env bash
# Run the dataset generator on the GCP GPU VM (scripts/cloud_vm/vm.env, from vm.env.example). Needs `gcloud auth login`.
#
#   datagen/vm.sh create            create the VM; its startup script installs the driver
#                                   (one reboot) and Isaac 6.1 - ~20 min, see `status`
#   datagen/vm.sh status            bootstrap progress and GPU
#   datagen/vm.sh push              copy the code + mirrored assets, build the package pool
#   datagen/vm.sh sync              re-copy only the code (after an edit)
#   datagen/vm.sh smoke             1 scene, 2 views, overlays -> fetched to .scratch/datagen/smoke
#   datagen/vm.sh run RUN V0 V1 [SCENES] [VIEWS]
#                                   variants V0..V1 into /opt/pkgshelf/data/datagen/RUN, in the
#                                   background (one Isaac process per variant; resumable)
#   datagen/vm.sh tail RUN          progress
#   datagen/vm.sh fetch RUN         rsync the run to .scratch/datagen/RUN
#   datagen/vm.sh stop              stop the VM (a stopped VM bills only its disk)
set -euo pipefail
HERE="$(cd "$(dirname "$0")" && pwd)"
REPO="$(cd "$HERE/.." && pwd)"
[ -f "$REPO/scripts/cloud_vm/vm.env" ] || { echo "scripts/cloud_vm/vm.env missing: copy vm.env.example and fill it in" >&2; exit 1; }
. "$REPO/scripts/cloud_vm/vm.env"
G=(--project "$PROJECT" --zone "$ZONE")
ssh_vm() { gcloud compute ssh "$VM" "${G[@]}" --command "$*"; }
ROOT=/opt/pkgshelf
ENV="PKGSHELF_DATA=$ROOT/data OMNI_KIT_ACCEPT_EULA=YES"
PY="$ROOT/isaac-venv/bin/python"

case "${1:-}" in
create)
    "$REPO/scripts/cloud_vm/create_vm.sh" ;;
status)
    ssh_vm "tail -5 /var/log/pkgshelf-bootstrap.log; ls $ROOT/state; nvidia-smi --query-gpu=name,memory.used,memory.total,utilization.gpu --format=csv,noheader; df -h $ROOT | tail -1" ;;
push)
    ssh_vm "sudo mkdir -p $ROOT/data && sudo chown -R \$USER $ROOT"
    tar -C "$REPO/.." -czf - --exclude='.venv' --exclude='.scratch' --exclude='secrets' \
        --exclude='assets/generated' --exclude='assets/mirror' --exclude='.git' "$(basename "$REPO")" \
        | ssh_vm "tar -C $ROOT -xzf -"
    # the mirrored Isaac assets: copied, not re-fetched (238 MB, already resolved here)
    tar -C "$REPO/assets" -czf - mirror | ssh_vm "tar -C $ROOT/data -xzf -"
    ssh_vm "sudo google_metadata_script_runner startup; cd $ROOT/isaac-package-shelf && \
        $ENV .venv/bin/python packages/pool.py >/dev/null && echo pool built" ;;
sync)
    tar -C "$REPO" -czf - datagen shelf packages scripts configs \
        | ssh_vm "tar -C $ROOT/isaac-package-shelf -xzf -" ;;
smoke)
    ssh_vm "cd $ROOT/isaac-package-shelf && rm -rf $ROOT/data/datagen/smoke && \
        $ENV timeout 1800 $PY datagen/generate.py --smoke --variant 1 --out $ROOT/data/datagen/smoke \
        2>&1 | grep -E 'scene|DONE|Error|Traceback|error' | tail -20"
    mkdir -p "$REPO/.scratch/datagen"
    gcloud compute scp --recurse "${G[@]}" "$VM:$ROOT/data/datagen/smoke" "$REPO/.scratch/datagen/" ;;
run)
    RUN=$2 V0=$3 V1=$4 SCENES=${5:-40} VIEWS=${6:-6}
    ssh_vm "cd $ROOT/isaac-package-shelf && mkdir -p $ROOT/data/datagen/$RUN && \
        setsid nohup bash -c 'for v in \$(seq $V0 $V1); do d=$ROOT/data/datagen/$RUN/v\$(printf %03d \$v); \
          [ -f \$d/stats.json ] && continue; \
          $ENV $PY datagen/generate.py --variant \$v --scenes $SCENES --views $VIEWS --out \$d \
            > \$d.log 2>&1 || echo variant \$v failed >> $ROOT/data/datagen/$RUN/failed.txt; \
        done; echo ALL DONE >> $ROOT/data/datagen/$RUN/done.txt' </dev/null >/dev/null 2>&1 &
        echo started" ;;
tail)
    ssh_vm "cd $ROOT/data/datagen/$2 && ls -d v*/ 2>/dev/null | wc -l | sed 's/^/variants started: /'; \
        find . -name '*.jpg' -path '*images*' | wc -l | sed 's/^/images: /'; \
        cat failed.txt done.txt 2>/dev/null; tail -2 \$(ls -t *.log | head -1)" ;;
fetch)
    mkdir -p "$REPO/.scratch/datagen/$2"
    gcloud compute scp --recurse "${G[@]}" "$VM:$ROOT/data/datagen/$2" "$REPO/.scratch/datagen/" ;;
stop)
    "$REPO/scripts/cloud_vm/stop_vm.sh" ;;
*)
    sed -n 2,18p "$0"; exit 1 ;;
esac
