#!/usr/bin/env bash
# Runs package-buddy (viamrobotics/package-buddy, branch feature/shelf-sweep while the port
# is under review) from a source checkout as a local module: the shelf sweep lives there
# now. PKG_BUDDY_DIR is the checkout; its venv is (re)built when requirements.txt changes.
set -euo pipefail
PB="${PKG_BUDDY_DIR:?set PKG_BUDDY_DIR to a package-buddy checkout}"
export PATH="$PATH:$HOME/.local/bin"
export TMPDIR="${VIAM_MODULE_DATA:-$PB/.scratch}/tmp"
mkdir -p "$TMPDIR"
cd "$PB"
if [ ! -x venv/bin/python ] || [ requirements.txt -nt venv/.installed ]; then
    uv venv -q --allow-existing venv -p 3.12
    VIRTUAL_ENV=venv uv pip install -q -r requirements.txt
    touch venv/.installed
fi
exec venv/bin/python src/main.py "$@"
