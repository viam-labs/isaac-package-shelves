# The registry package for build-on-viam-remote:package-shelf: code, authored assets and
# the cell config. Nucleus assets and the built scene are NOT shipped; module/first_run.sh
# fetches and builds them on the machine.
MODULE_FILES = meta.json pyproject.toml uv.lock module/main.py module/run.sh module/first_run.sh \
	configs/cell.json assets/mirror_list.txt $(wildcard assets/authored/*) \
	$(wildcard packages/*.py) packages/roster.json $(wildcard packages/fonts/*) \
	$(wildcard shelf/*.py) scripts/mirror_assets.py \
	$(wildcard mailroom/*.py) scripts/slack_notify.py

module.tar.gz: $(MODULE_FILES)
	tar czf $@ --exclude='__pycache__' $^

uv.lock: pyproject.toml
	uv lock

test:
	.venv/bin/python -m pytest -q tests

clean:
	rm -f module.tar.gz

.PHONY: test clean
