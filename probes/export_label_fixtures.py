"""Rendered shipping labels (fictional roster) as fixtures for package-buddy's sweep reader
tests (tests/fixtures/labels/ there): clean, worn and flat label images with the recipient
each is addressed to. Run: .venv/bin/python probes/export_label_fixtures.py <out_dir>"""

import json
import random
import sys
from pathlib import Path

REPO = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(REPO / "packages"))
import labels  # noqa: E402
import wear  # noqa: E402
from PIL import Image  # noqa: E402

out = Path(sys.argv[1])
out.mkdir(parents=True, exist_ok=True)
roster = labels.load_roster(REPO / "packages" / "roster-fictional.json")
index = []


def save(name, img, d, kind):
    img = img.convert("RGB")
    w = 640
    img = img.resize((w, int(img.height * w / img.width)), Image.LANCZOS)
    img.save(out / f"{name}.jpg", quality=88)
    index.append({"file": f"{name}.jpg", "kind": kind, "recipient_id": d.recipient_id,
                  "package_id": d.package_id})


for seed in range(4):
    d = labels.draw_label_data(random.Random(seed), roster, f"PKG-T-{seed}")
    save(f"clean_{seed}", labels.render_label(d), d, "clean")
for seed in range(4):
    rng = random.Random(100 + seed)
    d = labels.draw_label_data(rng, roster, f"PKG-W-{seed}")
    img, _ = wear.degrade_label(labels.render_label(d), rng, 1.0)
    flat = Image.new("RGBA", img.size, (255, 255, 255, 255))
    flat.alpha_composite(img.convert("RGBA"))
    save(f"worn_{seed}", flat, d, "worn")
(out / "index.json").write_text(json.dumps(index, indent=1) + "\n")
print(len(index), "labels")
