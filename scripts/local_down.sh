#!/usr/bin/env bash
# Stop the package-shelf viam-server (local or cloud; LOG= picks the log to wait on) (and with it Isaac), and wait for the guard's
# summary line. Matches on argv, not pgrep -f, so it never matches its own shell.
cd "$(dirname "$0")/.."
for p in $(pgrep -x viam-server); do
    tr '\0' ' ' < "/proc/$p/cmdline" | grep -qE 'local-real.json|secrets/viam-server.json' && kill "$p"
done
for _ in $(seq 1 45); do
    grep -q 'guard\] done' "${LOG:-.scratch/runs/local-real.log}" 2>/dev/null && break
    sleep 2
done
grep 'guard\] done' "${LOG:-.scratch/runs/local-real.log}" | tail -1
