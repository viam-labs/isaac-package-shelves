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

## Run 2: clutter (next, after run 1's capture)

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
