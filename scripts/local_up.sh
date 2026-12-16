#!/usr/bin/env bash
# Run the package-shelf machine on a LOCAL viam-server (no cloud, localhost:8097, no auth),
# under the resource guard, since it boots Isaac. Logs: .scratch/runs/local-real.log
#   scripts/local_up.sh            # foreground (use the harness's background runner)
set -euo pipefail
cd "$(dirname "$0")/.."
mkdir -p .scratch
.venv/bin/python scripts/gen_machine_config.py --out .scratch/machine-local.json >/dev/null
.venv/bin/python - <<'PY'
import json
c = json.load(open(".scratch/machine-local.json"))
c["network"] = {"bind_address": "localhost:8097"}
json.dump(c, open(".scratch/local-real.json", "w"), indent=1)
PY
export MAX_SECONDS="${MAX_SECONDS:-14400}"
exec scripts/run_guarded.sh /opt/viam/bin/viam-server -config .scratch/local-real.json
