#!/usr/bin/env bash
# Stop the local package-shelf viam-server (and with it Isaac), and wait for the guard's
# summary line. Matches on argv, not pgrep -f, so it never matches its own shell.
cd "$(dirname "$0")/.."
for p in $(pgrep -x viam-server); do
    tr '\0' ' ' < "/proc/$p/cmdline" | grep -q 'local-real.json' && kill "$p"
done
for _ in $(seq 1 45); do
    grep -q 'guard\] done' .scratch/runs/local-real.log 2>/dev/null && break
    sleep 2
done
grep 'guard\] done' .scratch/runs/local-real.log | tail -1
