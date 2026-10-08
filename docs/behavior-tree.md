# Mailroom behavior tree: plan (draft 2, 2026-10-08)

The round after PLAN.md rev 4: scan the shelves for packages, find each one's label, skip
packages already handled, read the recipient, post to Slack. When the label can't be seen,
take the package to the work area, turn it until the label shows, read it, put it back.

Draft 2 folds in the Fable review (`docs/reviews/fable-bt1.md`). Code: `mailroom/`.
Status: **v1 built and tested offline** (no manipulation); live run pending (below).

## Ground rules

**No oracle in the robot path.** `tests/test_no_oracle.py` lints `mailroom/` for it.

| Robot may use | Scoring only (never an input to the tree) |
|---|---|
| wrist / overview camera images | stocker `manifest` and `obstacles` (manifest-derived) |
| vision services (`packages`, `labels` models) | the label DataMatrix and the printed `PKG` id (the sim's package id) |
| carrier barcodes: Code128, PDF417, MaxiCode (allowlist) | world `raycast`, `prop_poses`, `prim_poses`, `place_props` |
| OCR of the label text | `probes/viam_client.package_world_state()`, `pool.json`, `.scratch/generated/` |
| arm, gripper, motion; shelf/table/floor boxes from the **frame system** | |
| the roster / Slack directory (matching only) | |

The planner gets only frame-system obstacles plus packages the tree perceived. The robot's
runs are scored afterwards against the manifest (`probes/score_mailroom.py`).

**Measured limits:** scan reach is levels 3-5 of the faced shelf (G3; pick reach is lower,
see Gate H). The wrist camera is RGB only. Code128 was 0/13 at 300 mm (G6); 120-150 mm is
unmeasured. Suction picks were tested only top-down on the table (G5a), and Isaac's surface
gripper attaches on any ray hit within 20 mm at any angle (optimistic).

## The tree (v1, as built)

py_trees, async leaves: a leaf starts a task on its first tick and returns RUNNING until it
ends; `terminate` cancels it and stops the arm. Action sequences use `memory=True`. `Cursor`
loops over items fetched one at a time, so the list may change mid-loop.

```
sweep (Sequence)
├── Cleanup                          gripper empty, else post and stop the sweep
├── Survey: Cursor over viewpoints   (frame-system decks: 300 mm out, 150 mm above deck)
│   └── Selector [Sequence [LookFrom, CaptureLocate], ViewpointUnreachable]
├── Handle: Cursor over candidates (next unhandled, not stale)
│   └── Selector
│       ├── IsKnown                  tier 1: same level, ±60 mm, size ±30 mm, label dHash ≤ 10 bits
│       ├── Sequence
│       │   ├── LabelVisible         else reason not_visible
│       │   ├── LookAtLabel          150 mm, square to the label; else unreachable
│       │   ├── ReadLabel            allowlisted barcodes + RapidOCR; else unreadable
│       │   ├── Resolve              roster match with margin + mailstop; else low_confidence
│       │   └── Selector [AlreadyNotified, Notify]     tier 2: tracking number key
│       └── Escalate                 routes on the reason code
└── EndSweep                         age the registry, post a one-line summary
```

Reason codes route the failures: `unreachable` is recorded, never posted (a known limit until
the mobile base); `not_visible`, `unreadable`, `low_confidence`, `notify_failed` are posted
once per package (place + label fingerprint) and kept, never aged out. A Slack failure
leaves the package un-notified, so the next sweep retries it.

**Registry** (`.scratch/mailroom/registry.json`): write-through on every change, so a restart
right after a post can't post again (tested by killing a sweep mid-run). Keyed by tracking
number; without one, by recipient + place + fingerprint. Notified packages not seen for 2
sweeps of their level become `picked_up`.

## The tree with manipulation (v2, after the gates)

Restructured per the review so a read that fails on confidence never sends a package to
the table, and nothing is delivered while a package is off the shelf:

```
sweep
├── Cleanup                                       start and end: holding, or something at SPOT_MM → place back, else Escalate
├── Pass A (perception only): Survey, then every in-place read + Deliver
├── Pass B (manipulation): Cursor over not_visible candidates in reach
│   └── Selector
│       ├── Sequence
│       │   ├── Guard reason == not_visible ∧ Graspable
│       │   ├── EstimateFacePose (Gate D) → PickFromShelf (Gate H) → PlaceOnWorkArea
│       │   ├── Retry ≤ 4 [ Selector [LabelVisibleOnTable, OrbitCamera (Gate V), Tip (Gate T)], LookAtLabel, ReadLabel, Resolve ]
│       │   ├── PickFromWorkArea → PlaceBack (label out) → VerifyPlaced
│       │   ├── Re-survey that bay; neighbours marked stale
│       │   └── Deliver (location from VerifyPlaced)
│       └── Escalate
└── EndSweep
```

The target is removed from its own obstacle set; neighbours are inflated; the final approach
is a short constrained move along the perceived normal; the grab is refused when the cup axis
is more than ~10° off the face normal (so no policy can exploit the optimistic suction).
After PlaceBack the registry entry takes the label-out appearance from VerifyPlaced.

Faces after a shelf pick: the cup holds the front face, which is known not to carry the
label, so the candidates are the four sides and the bottom. An orbiting camera sees the
sides (Gate V); only the bottom needs a tip (Gate T). Flat mail face-down: oblique look in
place, else Escalate.

## Learned leaves (VLA / policy), where model-based may fail

Every leaf calls through a port; a learned skill implements
`Skill.run(obs, goal, deadline) → Outcome{ok, reason, evidence}` (`mailroom/ports.py`):

- `obs`: wrist image, joint positions, end-effector pose, `is_holding`, the perceived target
  box. Robot sensors only.
- action: short end-effector deltas through constrained `motion.move` (or joint targets) plus
  suction on/off.
- success: judged from robot sensors (holding, the label detected, the box detected where
  placed). Sim state (`prop_poses`, `place_props`) is reward and reset in the trainer only,
  never in `obs`; the same lint applies to skill code.
- demonstrations: run the scripted leaf in the cell and log obs/action through data capture;
  rollouts reset with `place_props`.

Candidates, in order of how likely model-based is to fall short:

| Leaf | Why learned might win | Notes |
|---|---|---|
| Grasp point in clutter (stacked, tilted) | many contact cases | supervised from sim trials; motion stays planned |
| Tip a carton to show its bottom (Gate T) | contact-rich | only if the scripted tip fails Gate T |
| Active viewpoint for a hidden label | search over views | heuristic first |
| Envelope flip | — | not learnable here: the envelope collides as a 15 mm box. Escalate |

Model-based always: planning, survey, registry/dedup, recipient matching, Slack, verify,
holding checks.

## Phases and gates

| Phase | Builds | Gate |
|---|---|---|
| P0 ✓ | tree, fakes, tests | every branch, retry bounds, restart without double notice, no-oracle lint (`tests/test_mailroom.py`, `test_no_oracle.py`) |
| P1a | live survey + locate + dedup + post location | every manifest package with a front label on levels 3-5 located or escalated; second sweep posts 0 notices |
| P1b | recipient reading live | ≥ 90 % notified to the right person; **0 wrong**; `probes/score_mailroom.py` |
| G3 map | full scan-reach map | prerequisite for P1a viewpoints (PLAN.md: partial) |
| Code128 | `label_read.py --standoff 120` and `150` | decides whether the tracking number can be the tier-2 key |
| Gate D | face pose: engine depth (D455 asset has it) or monocular + deck plane | ±10 mm, ±5° on 20 packages |
| Gate H | horizontal pick from the shelf front, incl. pull-out, turn to the table, 4 kg torque, cup-angle check | 10/10, neighbours move < 10 mm |
| Gate V | wrist cam sees all 4 sides of the largest carton at SPOT_MM, 120-150 mm (does a 450 mm carton fit the 500 x 600 table?) | all sides |
| Gate T | tip a carton 90° on the table | 8/10 |
| P2 | manipulation branch + cleanup | hidden labels read or escalated; none dropped or held |
| P3 | clutter restocks; picks only from the top of a stack | same metrics |

## v1 as built (`mailroom/`)

| File | What |
|---|---|
| `tree.py` | the tree, leaves, `Context`, `sweep()` |
| `bt.py` | `AsyncAction`, `Check`, `Cursor` |
| `ports.py`, `model.py` | protocols, data, reason codes, `Skill` |
| `registry.py`, `fingerprint.py` | write-through registry, dHash |
| `recipient.py` | roster matching: margin over the runner-up, initials tie, mailstop breaks ties |
| `viam_io.py` | live ports: decks and viewpoints from the frame system, motion to wrist-cam poses, label localisation, RapidOCR reader, Slack |
| `fakes.py` | synthetic shelf |
| `run.py` | `python -m mailroom.run --fake` / `--live [--slack]` |

Placeholder until the `labels` model is trained: label boxes come from barcode symbol
**positions** (contents discarded), and packages without a visible label aren't found.
Pass `--labels-vision` / `--packages-vision` once the models are deployed.

Offline results: 19 tree tests; the reader on rendered labels named the right person on 6/6
clean labels, and never the wrong person on 6/6 heavily worn ones.

## Decisions (defaults taken)

1. Place back at the original spot, label facing out.
2. Script first (`mailroom/run.py`), a `package-shelf:mailroom` service later.
3. py_trees.
