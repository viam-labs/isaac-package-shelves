#!/usr/bin/env bash
# Run a GPU/sim command without taking the workstation down with it.
#
#   scripts/run_guarded.sh <command> [args...]
#
# - Refuses to start if RAM or GPU headroom is low, or another Isaac is running.
# - Runs the command in a systemd user scope with a hard RAM + swap cap.
# - Points TMPDIR at .scratch/tmp (never /tmp).
# - Samples RAM, swap, scope memory and GPU memory every SAMPLE_S to
#   .scratch/runs/<stamp>.resources.csv and kills the scope if GPU memory or
#   system RAM crosses its kill threshold.
#
# - Also watches free disk on the root filesystem (98% full on this machine):
#   refuses below MIN_DISK_FREE_GIB, kills the scope below DISK_KILL_GIB.
#
# Copied from ~/viam/isaac-arcade/scripts/run_guarded.sh; the disk check is the addition.
#
# Tunables (env): MEM_MAX SWAP_MAX MIN_RAM_AVAIL_MIB MIN_GPU_FREE_MIB
#                 GPU_KILL_MIB RAM_KILL_AVAIL_MIB MAX_SECONDS SAMPLE_S
#                 MIN_DISK_FREE_GIB DISK_KILL_GIB
set -uo pipefail

if [ $# -eq 0 ]; then
    echo "usage: $0 <command> [args...]" >&2
    exit 2
fi

REPO="$(cd "$(dirname "$0")/.." && pwd)"
MEM_MAX="${MEM_MAX:-14G}"
SWAP_MAX="${SWAP_MAX:-512M}"
MIN_RAM_AVAIL_MIB="${MIN_RAM_AVAIL_MIB:-12000}"
MIN_GPU_FREE_MIB="${MIN_GPU_FREE_MIB:-8000}"
GPU_KILL_MIB="${GPU_KILL_MIB:-11300}"
RAM_KILL_AVAIL_MIB="${RAM_KILL_AVAIL_MIB:-2500}"
MAX_SECONDS="${MAX_SECONDS:-1800}"
SAMPLE_S="${SAMPLE_S:-2}"
MIN_DISK_FREE_GIB="${MIN_DISK_FREE_GIB:-15}"
DISK_KILL_GIB="${DISK_KILL_GIB:-8}"

stamp="$(date +%Y%m%dT%H%M%S)"
unit="pkgshelf-${stamp}-$$"  # pid suffix: two jobs can start in the same second
runs="$REPO/.scratch/runs"
mkdir -p "$runs" "$REPO/.scratch/tmp"
csv="$runs/${stamp}.resources.csv"
export TMPDIR="$REPO/.scratch/tmp" TMP="$REPO/.scratch/tmp" TEMP="$REPO/.scratch/tmp"
export OMNI_KIT_ACCEPT_EULA=YES

ram_avail_mib() { awk '/^MemAvailable:/ {print int($2 / 1024)}' /proc/meminfo; }
swap_used_mib() { awk '/^SwapTotal:/ {t=$2} /^SwapFree:/ {f=$2} END {print int((t - f) / 1024)}' /proc/meminfo; }
disk_free_gib() { df --output=avail -BG / | tail -1 | tr -dc 0-9; }
gpu_query() { nvidia-smi --query-gpu="$1" --format=csv,noheader,nounits | head -1 | tr -d ' '; }

# Isaac processes are identified by their own executable (argv[0]), so shells
# whose command line merely mentions the venv (like the one running this) don't count.
isaac_pids() {
    local p exe
    for p in $(pgrep -f "venv-isaac|isaacsim/kit"); do
        [ "$p" = "$$" ] && continue
        exe="$(tr '\0' '\n' <"/proc/$p/cmdline" 2>/dev/null | head -1)"
        case "$exe" in *venv-isaac/bin/python*|*isaacsim/kit/*|*venv-isaac/lib/*) echo "$p" ;; esac
    done
}

# ---- preflight -------------------------------------------------------------
# SKIP_ISAAC_CHECK=1 lets a non-GPU helper (viam-server, a client) run next to the sim.
running=""
[ "${SKIP_ISAAC_CHECK:-0}" = "1" ] || running="$(isaac_pids)"
if [ -n "$running" ]; then
    echo "refusing to start: another Isaac process is already running:" >&2
    for p in $running; do ps -o pid=,etime=,rss=,args= -p "$p" | cut -c1-160 >&2; done
    exit 3
fi
avail="$(ram_avail_mib)"
gpu_free="$(gpu_query memory.free)"
disk="$(disk_free_gib)"
if [ "$disk" -lt "$MIN_DISK_FREE_GIB" ]; then
    echo "refusing to start: ${disk} GiB free on / (need ${MIN_DISK_FREE_GIB})" >&2
    exit 3
fi
if [ "$avail" -lt "$MIN_RAM_AVAIL_MIB" ] || [ "$gpu_free" -lt "$MIN_GPU_FREE_MIB" ]; then
    echo "refusing to start: RAM available ${avail} MiB (need ${MIN_RAM_AVAIL_MIB}), GPU free ${gpu_free} MiB (need ${MIN_GPU_FREE_MIB})" >&2
    exit 3
fi
echo "[guard] start ${unit}: RAM avail ${avail} MiB, swap used $(swap_used_mib) MiB, GPU free ${gpu_free} MiB, disk free ${disk} GiB; cap ${MEM_MAX} RAM + ${SWAP_MAX} swap; log ${csv}"

# ---- launch ----------------------------------------------------------------
systemd-run --user --scope --quiet --unit="$unit" \
    -p MemoryMax="$MEM_MAX" -p MemorySwapMax="$SWAP_MAX" -- "$@" &
pid=$!

kill_scope() {
    echo "[guard] KILL ${unit}: $1" | tee -a "$runs/${stamp}.guard.log" >&2
    systemctl --user kill --signal=SIGKILL "${unit}.scope" 2>/dev/null
}
trap 'kill_scope "interrupted"; exit 130' INT TERM

echo "t_s,ram_avail_mib,swap_used_mib,scope_mem_mib,gpu_used_mib,gpu_util_pct,disk_free_gib" >"$csv"
min_disk="$disk"
start=$SECONDS
gpu_over=0
peak_gpu=0 peak_scope=0 min_avail="$avail"
cg=""
while kill -0 "$pid" 2>/dev/null; do
    # systemd-run --scope execs the command in place, so the launched pid lives in the scope's cgroup.
    [ -z "$cg" ] && cg="$(sed -n 's/^0:://p' "/proc/${pid}/cgroup" 2>/dev/null)"
    case "$cg" in *"/${unit}.scope"*) ;; *) cg="" ;; esac
    scope_mib=0
    if [ -n "$cg" ] && [ -r "/sys/fs/cgroup${cg}/memory.current" ]; then
        scope_mib=$(( $(cat "/sys/fs/cgroup${cg}/memory.current") / 1048576 ))
    fi
    avail="$(ram_avail_mib)"
    gpu_used="$(gpu_query memory.used)"
    gpu_util="$(gpu_query utilization.gpu)"
    disk="$(disk_free_gib)"
    echo "$((SECONDS - start)),${avail},$(swap_used_mib),${scope_mib},${gpu_used},${gpu_util},${disk}" >>"$csv"
    [ "$disk" -lt "$min_disk" ] && min_disk="$disk"
    [ "$gpu_used" -gt "$peak_gpu" ] && peak_gpu="$gpu_used"
    [ "$scope_mib" -gt "$peak_scope" ] && peak_scope="$scope_mib"
    [ "$avail" -lt "$min_avail" ] && min_avail="$avail"

    if [ "$gpu_used" -ge "$GPU_KILL_MIB" ]; then gpu_over=$((gpu_over + 1)); else gpu_over=0; fi
    if [ "$gpu_over" -ge 3 ]; then kill_scope "GPU memory ${gpu_used} MiB >= ${GPU_KILL_MIB} for 3 samples"; break; fi
    if [ "$avail" -lt "$RAM_KILL_AVAIL_MIB" ]; then kill_scope "system RAM available ${avail} MiB < ${RAM_KILL_AVAIL_MIB}"; break; fi
    if [ "$disk" -lt "$DISK_KILL_GIB" ]; then kill_scope "disk free ${disk} GiB < ${DISK_KILL_GIB}"; break; fi
    if [ $((SECONDS - start)) -ge "$MAX_SECONDS" ]; then kill_scope "exceeded MAX_SECONDS=${MAX_SECONDS}"; break; fi
    sleep "$SAMPLE_S"
done
wait "$pid"
status=$?

# Kit can leave helper processes (telemetry) in the scope; reap them, and clear
# the failed state a killed scope leaves behind so units don't pile up.
if systemctl --user is-active --quiet "${unit}.scope"; then
    systemctl --user stop "${unit}.scope" 2>/dev/null
fi
systemctl --user reset-failed "${unit}.scope" 2>/dev/null

# The scope's cgroup is gone by now, so read OOM kills and GPU driver errors
# from the kernel log for the run window.
start_epoch=$(( $(date +%s) - (SECONDS - start) - 5 ))
klog="$(journalctl -k --since "@${start_epoch}" --no-pager 2>/dev/null)"
ram_oom="$(grep -c "oom_memcg=.*/${unit}\.scope" <<<"$klog")"
gpu_msgs="$(grep -c -E "NVRM|Xid" <<<"$klog")"
echo "[guard] done ${unit}: exit ${status}, peak scope RAM ${peak_scope} MiB, min system RAM avail ${min_avail} MiB, peak GPU ${peak_gpu} MiB, min disk free ${min_disk} GiB, RAM-cap OOM kills ${ram_oom}, kernel GPU driver messages ${gpu_msgs}" \
    | tee -a "$runs/${stamp}.guard.log"
if [ "$ram_oom" -gt 0 ]; then
    echo "[guard] ${unit} hit MEM_MAX=${MEM_MAX}; raise it only if system RAM headroom allows" >&2
fi
if [ "$gpu_msgs" -gt 0 ]; then
    grep -E "NVRM|Xid" <<<"$klog" | tail -5 >&2
fi
exit "$status"
