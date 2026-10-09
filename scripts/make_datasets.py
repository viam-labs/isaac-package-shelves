"""Turn a dataset_capture.py directory into the two Viam detection datasets' JSONL.

  packages.jsonl  classes: box, envelope, mailer
  labels.jsonl    classes: shipping_label, other_label

Each line: {"image_path": "images/<id>.jpg", "bounding_box_annotations": [...normalized...]},
the shape scripts/upload_dataset.py reads. Images with no objects of a set are kept for
that set only if --keep-empty (hard negatives), or as a seeded sample with --empty-frac F
(negatives up to F x the set's positive images; the generator's arm views are ~40% empty).

    .venv/bin/python scripts/make_datasets.py .scratch/dataset/v1
"""

import argparse
import json
import random
from collections import Counter
from pathlib import Path

SETS = {"packages": ("box", "envelope", "mailer"), "labels": ("shipping_label", "other_label")}


MIN_NORM = 0.011


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("capture_dir")
    ap.add_argument("--keep-empty", action="store_true")
    ap.add_argument("--empty-frac", type=float, default=0.0)
    a = ap.parse_args()
    root = Path(a.capture_dir)
    out = {k: [] for k in SETS}
    empty = {k: [] for k in SETS}
    counts = {k: Counter() for k in SETS}
    # one capture dir, or a parent of many (the generator writes one per cell variant)
    for ann in sorted(root.glob("**/annotations/*.json")):
        rec = json.loads(ann.read_text())
        W, H = rec["width"], rec["height"]
        for set_name, classes in SETS.items():
            boxes, seen = [], set()
            for o in rec["objects"]:
                if o["label"] not in classes:
                    continue
                x0, y0, x1, y1 = o["bbox"]
                if (x1 - x0) / W < MIN_NORM or (y1 - y0) / H < MIN_NORM:
                    continue  # the data API rejects boxes under 0.01 of the image on a side
                key = (o["label"], round(x0), round(y0), round(x1), round(y1))
                if key in seen:
                    continue  # the generator can report one object twice; the API rejects repeats
                seen.add(key)
                boxes.append({"annotation_label": o["label"],
                              "x_min_normalized": round(x0 / W, 5), "y_min_normalized": round(y0 / H, 5),
                              "x_max_normalized": round(x1 / W, 5), "y_max_normalized": round(y1 / H, 5)})
                counts[set_name][o["label"]] += 1
            rel = ann.parent.parent.relative_to(root)
            row = {"image_path": str(rel / "images" / f"{rec['id']}.jpg"),
                   "bounding_box_annotations": boxes}
            if boxes or a.keep_empty:
                out[set_name].append(row)
            else:
                empty[set_name].append(row)
    if a.empty_frac > 0:
        rng = random.Random(0)
        for set_name, rows in out.items():
            n = min(len(empty[set_name]), int(a.empty_frac * len(rows)))
            rows.extend(rng.sample(empty[set_name], n))
            print(f"{set_name}: + {n} empty images (hard negatives)")
    for set_name, rows in out.items():
        path = root / f"{set_name}.jsonl"
        path.write_text("".join(json.dumps(r) + "\n" for r in rows))
        print(f"{path}: {len(rows)} images, {dict(counts[set_name])}")


if __name__ == "__main__":
    main()
