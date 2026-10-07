#!/usr/bin/env bash
# Block until the local cell has built its resources (or failed), then print the key lines.
cd "$(dirname "$0")/.."
L="${LOG:-.scratch/runs/local-real.log}"
for _ in $(seq 1 150); do
    grep -qE 'refusing|guard\] done' "$L" && break
    grep -q 'gripper gripper: rig' "$L" && grep -q 'resource_construct.*wrist-cam\|wrist-cam.*construct' "$L" && break
    sleep 4
done
sleep 15
grep -E 'guard|resource build error|drive targets authored|home configuration' "$L" | cut -c1-220 | tail -8
