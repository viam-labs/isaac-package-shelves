#!/usr/bin/env bash
# Entrypoint for viam-labs:package-shelf (local module): the repo's venv has viam-sdk,
# Pillow, zxing-cpp and usd-core, which the stocker needs.
cd "$(dirname "$0")/.."
exec .venv/bin/python module/main.py "$@"
