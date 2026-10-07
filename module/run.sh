#!/usr/bin/env bash
# Entrypoint for build-on-viam-remote:package-shelf. PKGSHELF_DATA must match the
# directory first_run.sh built into (the module's env sets it for both).
set -euo pipefail
cd "$(dirname "$0")/.."
export PKGSHELF_DATA="${PKGSHELF_DATA:-${VIAM_MODULE_DATA:-$PWD/assets}}"
export PATH="$PATH:$HOME/.local/bin"
exec uv run --no-dev module/main.py "$@"
