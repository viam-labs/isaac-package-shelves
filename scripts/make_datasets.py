"""Turn a dataset_capture.py directory into the two Viam detection datasets' JSONL.

  packages.jsonl  classes: box, envelope, mailer
  labels.jsonl    classes: shipping_label, other_label

Each line: {"image_path": "images/<id>.jpg", "bounding_box_annotations": [...normalized...]},
the shape scripts/upload_dataset.py reads. Images with no objects of a set are kept for
that set only if --keep-empty (hard negatives).

    .venv/bin/python scripts/make_datasets.py .scratch/dataset/v1
"""

import argparse
import json
from collections import Counter
from pathlib import Path

SETS = {"packages": ("box", "envelope", "mailer"), "labels": ("shipping_label", "other_label")}


MIN_NORM = 0.011


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("capture_dir")
    ap.add_argument("--keep-empty", action="store_true")
    a = ap.parse_args()
    root = Path(a.capture_dir)
    out = {k: [] for k in SETS}
    counts = {k: Counter() for k in SETS}
    # one capture dir, or a parent of many (the generator writes one per cell variant)
    for ann in sorted(root.glob("**/annotations/*.json")):
        rec = json.loads(ann.read_text())
        W, H = rec["width"], rec["height"]
        for set_name, classes in SETS.items():
            boxes = []
            for o in rec["objects"]:
                if o["label"] not in classes:
                    continue
                x0, y0, x1, y1 = o["bbox"]
                if (x1 - x0) / W < MIN_NORM or (y1 - y0) / H < MIN_NORM:
                    continue  # the data API rejects boxes under 0.01 of the image on a side
                boxes.append({"annotation_label": o["label"],
                              "x_min_normalized": round(x0 / W, 5), "y_min_normalized": round(y0 / H, 5),
                              "x_max_normalized": round(x1 / W, 5), "y_max_normalized": round(y1 / H, 5)})
                counts[set_name][o["label"]] += 1
            if boxes or a.keep_empty:
                rel = ann.parent.parent.relative_to(root)
                out[set_name].append({"image_path": str(rel / "images" / f"{rec['id']}.jpg"),
                                      "bounding_box_annotations": boxes})
    for set_name, rows in out.items():
        path = root / f"{set_name}.jsonl"
        path.write_text("".join(json.dumps(r) + "\n" for r in rows))
        print(f"{path}: {len(rows)} images, {dict(counts[set_name])}")


if __name__ == "__main__":
    main()
