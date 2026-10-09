# Training runs

Two Viam object-detection models, trained on simulator ground truth:

- **packages**: `box`, `envelope`, `mailer`
- **labels**: `shipping_label`, `other_label`

## Run 1: tidy shelves, worn labels (in progress, 2026-10-07)

- Packages: 12 per restock across both shelves, one per spot, upright, yaw ±5°
  (10% turned 90° so the label faces along the shelf), never stacked, 15 mm gaps.
- Labels: full wear range (fading, stains, creases, scribbles, water damage, tears),
  0–3 other labels, tape, grime, handwriting; varied label slots (tilted, sideways,
  upside down, top, sides).
- Views: 5 fixed cameras, wrist close-ups.
- Known gap: the Isaac carton textures have printed labels/barcodes baked in that are not
  annotated, so the label model sees some unlabelled label-like print.
- Not trained. The recapture (seeds 600-606, 85 images, one sandbox hour) found a third
  defect: the table's collider was one solid block from floor to top, so anything seen
  under the table failed its visibility rays (38 images affected; fixed in build_stage.py,
  the collider is now top + legs + stretcher). The 47 clean images
  (`.scratch/dataset/run1/eval_ids.txt`) are the held-out evaluation set from the real
  machine cameras; training data comes from the Replicator generator (Run 2).
  The earlier `-v1` datasets in Viam are superseded: their annotations had the defects below.

### Annotation defects found in the first capture (fixed in 1b428d8)

Found by drawing the boxes over data-camera images and replaying each candidate's rays.

1. Labels seen at a slant were dropped. An envelope collides as a 15 mm box over 4 mm of
   drawn paper, so a ray to the label stops 11 mm / cos(angle) short of it, and the 20 mm
   distance tolerance failed past about 57 deg. A label that passes the 75 deg facing test
   now counts when its own package is the first thing the ray meets.
2. Barely visible packages got full-size boxes. Two hits out of 15 sample points were
   enough, and the box was the whole projected package, so a mailer showing only its edge
   over a deck was boxed as a 540 x 110 px slab. Each facing face is now a 6 x 6 ray grid
   (aimed at the collider), and the box is the drawn extent of the grid cells the rays reach.

Each image's annotation now records its lens and every candidate's ray results, and each
restock's manifest is saved, so a suspicious box can be replayed offline.

## Run 2: Replicator generator on a GCP VM (datagen/)

Replaces Viam-in-the-loop capture for training data (about 4 images/min, 60-min sandboxes,
two identical shelves, one light rig, ray-test ground truth). `datagen/generate.py` renders
in Isaac with Replicator: shelf variants (1-3 shelves, 30-48 in wide, 4-7 ft, 3-6 levels,
sometimes an aisle), lighting moods, room/shelf colours, base- and arm-camera viewpoints,
tidy and clutter layouts, and pixel ground truth (tight 2D boxes, occlusion ratio). Same
package pool, labels and wear as the cell. Run with `datagen/vm.sh`. Evaluated on the run 1
eval set above.

### gen1 (started 2026-10-08)

- VM `pkgshelf-isaac`, project `shared-playground-414521`, `us-east4-c` (one L4; us-central1
  was stocked out). Isaac 6.1, driver 580.178. First launch builds the shader cache (~10 min).
- 60 variants x 40 scenes x 6 views (~14,400 images). Measured ~1.3 s per image plus ~25 s
  startup per variant: ~6 h.
- Reviewed on a 3-variant trial: boxes follow visible pixels in piles, stacks and at slants;
  labels win over the package class they sit on (Isaac 6.1 merges semantic labels down the
  hierarchy, "mailer,shipping_label"). `occlusionRatio` is unset in 6.1, so the visible
  share is tight-box area / loose-box area; under 15 % is dropped, as is anything under
  24 x 16 px.
- Still unannotated: print baked into the Isaac carton textures ("PARCEL POST", barcodes).
- Result (2026-10-09 01:13 UTC): 60 variants, 14,400 images, 0 failures; ~1,950 images/h at
  the end (packed variants run ~18 s per 6-view scene). 33 % of images have no objects (42 %
  of arm views point at bare shelf); `make_datasets --empty-frac 0.1` keeps a seeded 10 % as
  negatives. Nearly every carton was reported twice (two prims per slot, identical boxes;
  the data API rejects the repeat): deduped in `make_datasets` and fixed in the generator.
- Datasets: `package-shelf-packages-gen1` (`6ac840cca05fae0721ba3fe3`, 10,556 images: box
  19,650, envelope 3,697, mailer 3,437) and `package-shelf-labels-gen1`
  (`6ac8423e369d39c802336862`, 5,516 images: shipping_label 6,232, other_label 3,627).
- Training (managed, object_detection, tflite, version `gen1`): `package-shelf-packages` job
  `6ac84343411a64d3312ab5f3`, `package-shelf-labels` job `6ac84343f321652e0c18a3d3`.
- Both finished 2026-10-09 (labels 03:33 UTC, packages 05:18 UTC). Scored on the 47 run 1 eval
  images (`scripts/eval_detector.py`, IoU 0.5; real machine cameras, never trained on):

  | Class | n | AP50 | P / R @ 0.3 | P / R @ 0.5 |
  |---|---|---|---|---|
  | box | 70 | 0.91 | 0.81 / 0.96 | 0.88 / 0.93 |
  | envelope | 12 | 0.64 | 0.30 / 0.83 | 0.44 / 0.67 |
  | mailer | 17 | 0.37 | 0.47 / 0.47 | 0.80 / 0.24 |
  | shipping_label | 73 | 0.89 | 0.97 / 0.82 | 0.97 / 0.77 |
  | other_label | 71 | 0.47 | 0.88 / 0.31 | 0.95 / 0.28 |

  The mailroom needs shipping_label most, and it holds up. Mailers and envelopes are weak (few
  eval examples, and mailers are confused with boxes); other_label recall is low, which only
  matters for keeping OCR off stickers.

## Clutter (now one axis of the generator)

What run 1 does not cover, and run 2 is for: identifying boxes in a cluttered pile.

| Clutter | How the sim makes it |
|---|---|
| Stacked | Packages placed on top of other packages (2-3 high where the shelf headroom allows), smaller on larger, offset so edges overhang. |
| Not square | Any yaw (0-360), not ±5. |
| Tilted / leaning / tipped | A package is dropped with a random tilt (up to ~35°) from a few cm above its spot and physics settles it: it leans on a neighbour, a post, or lands on its side. Some lie on their side or end deliberately (90° about x or y). |
| Touching and crowded | Gaps down to 0 (touching), more packages per level, deeper on the deck (two rows front-to-back), so packages occlude each other. |
| Flat mail in a heap | Envelopes and mailers stacked several deep, fanned with random yaw, some on top of cartons, some leaning against them. |
| Density | 18-30 packages per restock; the pool grows to ~44 (more cartons at new sizes, more envelopes and mailers). |

What has to change:

1. **Engine** (`isaac-sim` rc3): `place_props` items take a full `orientation_wxyz`
   (not only yaw/upright), so a package can be dropped tilted, on its side, or upside down.
2. **Pool**: grow to ~44 packages (cell module rc2). Same decals and wear.
3. **Stocker**: a `layout: "clutter"` restock mode. It packs a level as a 2D footprint
   map, stacks a smaller package on a larger one when the headroom allows, draws yaw from
   the full circle and some tilts, then drops everything in layers (bottom first, settle,
   then the layer above), so physics resolves contact instead of interpenetration. The
   manifest reports where each package actually came to rest. `ok` is no longer "where it
   was planned": a box that slid off a stack and leans is fine. Only "fell off the shelf"
   or "still moving" is not.
4. **Ground truth** already handles this: package boxes are projected from the *settled*
   pose (any orientation), and visibility is decided by rays from the camera, so a box
   buried under others only counts where it can be seen. Labels on a tipped box face
   whatever way the box landed; the 75° viewing-angle limit and rays decide whether a
   label counts.
5. **Capture**: the same cameras plus the six data cameras, more wrist views aimed at
   piles, and 15% of images taken with `wear` at 1.5 (harsher).
6. **Datasets/training**: `packages-v2` and `labels-v2`, trained on run 1 + run 2 images
   together, so the models keep the tidy cases.

Gate before training run 2: overlays reviewed for stacked and tipped packages (box
corners follow the tilt; buried boxes are not labelled where hidden), and a stability
check: after settling, no package is still moving and none fell to the floor.
