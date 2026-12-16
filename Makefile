# The registry package for build-on-viam-remote:package-shelf: code, authored assets and
# the cell config. Nucleus assets and the built scene are NOT shipped; module/first_run.sh
# fetches and builds them on the machine.
# Third-party files that must not ship (THIRD_PARTY_NOTICES.md) are excluded even when present.
MODULE_FILES = meta.json THIRD_PARTY_NOTICES.md pyproject.toml uv.lock module/main.py module/run.sh module/first_run.sh \
	configs/cell.json assets/mirror_list.txt $(wildcard assets/authored/*) \
	$(wildcard packages/*.py) packages/roster.json $(wildcard packages/fonts/*) \
	$(wildcard shelf/*.py) scripts/mirror_assets.py \
	$(wildcard mailroom/*.py) scripts/slack_notify.py apps/mailroom/index.html

module.tar.gz: $(MODULE_FILES)
	tar czf $@ --exclude='__pycache__' --exclude='shelf_parts.usdc' \
		--exclude='ufactory_camera_stand_MM0154.*' $^

uv.lock: pyproject.toml
	uv lock

test:
	.venv/bin/python -m pytest -q tests

clean:
	rm -f module.tar.gz

apps/mailroom/index.html: $(wildcard webapp/src/*) webapp/index.html webapp/vite.config.ts
	cd webapp && npm ci --no-audit --no-fund && npx vite build

.PHONY: test clean
