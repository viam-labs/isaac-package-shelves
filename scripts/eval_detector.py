"""Score a Viam tflite detector on the run-1 eval set: AP@0.5 and P/R at a threshold, per class.

  python scripts/eval_detector.py <model.tflite> packages.jsonl|labels.jsonl [threshold]

Needs ai-edge-litert (not a module dependency). labels.txt must sit next to the model."""
import json, sys
from pathlib import Path
import numpy as np
from PIL import Image
from ai_edge_litert.interpreter import Interpreter

root = Path(".scratch/dataset/run1")
model, gt_file, thr = sys.argv[1], sys.argv[2], float(sys.argv[3]) if len(sys.argv) > 3 else 0.5
names = Path(model).with_name("labels.txt").read_text().split()
ids = set(root.joinpath("eval_ids.txt").read_text().split())
gts = [json.loads(l) for l in root.joinpath(gt_file).read_text().splitlines()]
gts = [g for g in gts if Path(g["image_path"]).stem in ids]
it = Interpreter(model); it.allocate_tensors()
inp = it.get_input_details()[0]; H, W = inp["shape"][1:3]
outs = {o["name"]: o["index"] for o in it.get_output_details()}

def iou(a, b):
    ix = max(0, min(a[2], b[2]) - max(a[0], b[0])); iy = max(0, min(a[3], b[3]) - max(a[1], b[1]))
    i = ix * iy; return i / ((a[2]-a[0])*(a[3]-a[1]) + (b[2]-b[0])*(b[3]-b[1]) - i + 1e-9)

dets = {c: [] for c in names}; npos = {c: 0 for c in names}; matched_at = {c: [] for c in names}
for g in gts:
    im = Image.open(root / g["image_path"]).convert("RGB").resize((W, H))
    it.set_tensor(inp["index"], np.asarray(im, np.uint8)[None]); it.invoke()
    t = {k: it.get_tensor(v) for k, v in outs.items()}
    boxes = t["StatefulPartitionedCall:3"].reshape(-1, 4); cls = t["StatefulPartitionedCall:0"].ravel()
    sc = t["StatefulPartitionedCall:1"].ravel(); n = len(sc)
    if boxes.ndim == 1: boxes = boxes.reshape(-1, 4)
    for c in names:
        gb = [[a["x_min_normalized"], a["y_min_normalized"], a["x_max_normalized"], a["y_max_normalized"]]
              for a in g["bounding_box_annotations"] if a["annotation_label"] == c]
        npos[c] += len(gb); used = [False] * len(gb)
        ci = names.index(c)
        cand = sorted([(sc[k], boxes[k]) for k in range(n) if int(cls[k]) == ci], key=lambda x: -x[0])
        for s, b in cand:
            bb = [b[1], b[0], b[3], b[2]]  # ymin,xmin,ymax,xmax -> x,y
            best, bj = 0, -1
            for j, q in enumerate(gb):
                v = iou(bb, q)
                if v > best and not used[j]: best, bj = v, j
            ok = best >= 0.5
            if ok: used[bj] = True
            dets[c].append((float(s), ok))

print(f"{Path(model).stem}: {len(gts)} images, threshold {thr}")
for c in names:
    d = sorted(dets[c], key=lambda x: -x[0]); tp = np.cumsum([x[1] for x in d]); fp = np.cumsum([not x[1] for x in d])
    rec = tp / max(npos[c], 1); prec = tp / np.maximum(tp + fp, 1)
    ap = sum(max([p for p, r in zip(prec, rec) if r >= t] or [0]) for t in np.linspace(0, 1, 11)) / 11
    k = [x for x in d if x[0] >= thr]; t_ = sum(x[1] for x in k)
    print(f"  {c:15s} n={npos[c]:4d}  AP50={ap:.2f}  P={t_/max(len(k),1):.2f} R={t_/max(npos[c],1):.2f} @ {thr}")
