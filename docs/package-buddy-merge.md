# Plan: the mailroom behavior tree into package-buddy

**Status (2026-10-10):** implemented on package-buddy branch `feature/shelf-sweep` (local,
not pushed), one commit per step 0-4b; working notes, file map and deviations in that
branch's `docs/sweep-port.md` (in the package-buddy repository). Step 5 (this repo, branch `package-buddy-sweep`):
`gen_machine_config.py --sweep package-buddy` is the default, the cell VM runs package-buddy
from a checkout (`module/package_buddy_run.sh`).

Draft 2, 2026-10-09: draft 1 reviewed in docs/reviews/fable-merge1.md (two blockers, eight
should-fixes); the changes it asked for are in "After review" below and override the draft-1
text above them where they differ.

## What exists

**package-buddy** (`viamrobotics/package-buddy`, `main` @ 1d53c53; every feature branch is
merged; 85 commits Jordan Smith, 33 Claude). Python Viam module `viam:package-buddy`, private,
pyinstaller onedir, linux amd64/arm64, released by tag. Models: `package-buddy-main` (generic
service), `display` (camera), `retry-button` (button). It reads a label with a camera (zxing-cpp
all formats incl. Data Matrix, RapidOCR), fuzzy-matches the recipient against the **Slack
directory**, honours `track <code>` DM claims, and posts to a debug channel and a "prod"
notification channel through the **`viam:slack-bot`** service. On the arm machine an `intake`
flow watches a table camera (background subtraction + stillness), and the xArm6 with a vacuum
gripper reads the label from above, grabs the top face, lift-checks, carries it to a taught
pickup pose and posts a photo. Adapter Protocols at the edges (`SlackClient`, `FrameSource`,
`ArmClient`, `GripperClient`, `StateStore`); only `service.py` imports viam. 70 unit tests.
A CRT-style status display on the robot's monitor (framebuffer/KMS) and as a camera.

**The machine** (`package-notifier-xarm`, part e47c0d22): registry modules at `latest`:
package-buddy, slack-bot (tokens in the module's `env`: `SLACK_BOT_TOKEN`, `SLACK_APP_TOKEN`),
obstacle-pack (walls, ceiling, table halves as `viam:obstacle-pack:obstacle` geometry
components), find-webcams, camera-tools (`scanout` camera of the HDMI outputs, `recorder`
switch that records sources and posts the clip to Slack). The arm, the vacuum gripper
(`viam:ufactory:vacuum_gripper`, plugin, 130 mm cup) and the RealSense come from a fragment
with variables. A fake switch arms the watcher; a retry button.

**This repo** (`isaac-package-shelf`): the Isaac cell (stage, package pool, stocker, datagen,
engine branch) and `mailroom/`: the py_trees sweep (survey the shelf, read in place, pick and
turn, registry, escalation), real perception (gen1 detectors, wrist depth, rectified OCR), the
vacuum-aware pick-and-turn handler, the mailroom-view overlay camera, a Viam web app, 150
tests, a no-oracle lint, and a dry-run Slack notifier.

## The split

| Stays here (the simulator and its test harness) | Moves to package-buddy (the robot) |
|---|---|
| stage, shelves, package pool, labels, wear, stocker, datagen | `mailroom/` core: `bt.py`, `tree.py`, `model.py`, `registry.py`, `fingerprint.py`, `ports.py`, `fakes.py` |
| ground-truth mode (`ground_truth.py`, it reads the stocker) | perception: `geometry.py`, the viam_io `Perception`, `Reader` region/rectify/turns |
| trials, scoring, video probes, the engine worktree | the pick-and-turn `Handler`, `Mover`, `Camera` ports |
| the no-oracle lint, pointed at package-buddy's sweep code | the mailroom-view overlay (`annotate.py`) as a display pane |
| cell config generator | tests for all of the above |

package-buddy gains a **`sweep` config block** on `package-buddy-main`, beside `intake`, not
a new model: one service owns the arm, Slack, the directory, claims and the display, and only
one flow may move the arm at a time. The sim machine then runs the registry `package-buddy`
(local build while developing) with a `sweep` block pointed at the Isaac resources.

## Where the two meet (decisions)

1. **Recipient matching: package-buddy's `Directory`** (Slack users, fuzzy, deactivated,
   low-confidence threshold, claims first) replaces `mailroom/recipient.py` and its roster
   JSON. Our layout scorer for SHIP TO blocks stays as a *pre-filter* that hands
   `match_employee` the SHIP TO lines rather than all OCR text (it stopped stickers being
   read as names). In the sim the directory is the real Slack workspace; the six sim
   recipients are real people in it, so labels must keep to them.
2. **Reading: one `label_reader`.** Theirs decodes every format (Amazon's Data Matrix); ours
   allowlists carrier symbologies (stops a package-id DataMatrix becoming a tracking key),
   finds the label region, straightens it from depth, levels the text and tries quarter
   turns. Merge: `decode_barcodes` stays, with the tracking-key choice moved to a
   `tracking_candidates()` that ranks carrier formats first and uses `is_generic_code`;
   `read_region(frame, box, depth)` is new in `label_reader.py` (pure, numpy + PIL).
3. **Slack: their `SlackClient` over slack-bot.** Our `SlackNotifier`/`DryRunNotifier` go. The
   sweep posts through `slack_out` with its own message kinds (delivered, escalated,
   dropped, sweep summary). Sim: `slack_debug_channel` = our private
   `#build-package-notifier-sim-msgs`, **no `notification_channel`** (so no pings, no DMs);
   their debug posts use non-pinging profile-link mentions. A `dry_run` flag on the sweep
   keeps posts in memory (the web app's Slack tab) when we want zero traffic.
4. **State: their `StateStore`.** The registry (write-through JSON) becomes a `StateStore`
   key (`sweep_registry`); events stay JSONL in the module data dir.
5. **Arm ownership.** A single async lock in the service: the intake watcher and a sweep
   never move the arm together; the watch switch disarms both; RETRY applies to a sweep
   escalation that left a package off its place (put_back_failed).
6. **Gripper.** Their real `vacuum_gripper` has no margin readout. The handler takes the
   margin when the gripper's `vacuum` DoCommand exists (Isaac) and otherwise falls back to
   their pattern: grip pause, lift-and-check `is_holding`, and a conservative size rule for
   "too heavy" (no face picks over a set face area x depth). The physics stays in the
   engine; package-buddy only reads what a gripper reports.
7. **Cameras.** The sweep needs the wrist camera's depth (`wrist_image_name`/depth name, as
   their RealSense config names images) and an optional inspection camera; without one,
   pick-and-turn is disabled (not_visible is escalated, as today).
8. **Display.** Their `Scene` gets a sweep mode: the mailroom-view overlay frame as the main
   pane, the tree's current leaf as the sequence, sweep counts as deliveries. Our
   `mailroom-view` camera model is dropped for their `display` camera. The tree web app
   (`apps/mailroom`) moves too, as package-buddy's `applications` entry, polling the
   service's `sweep_*` DoCommands (poll, tree, packages, start, pause, step, stop, reset).
9. **DoCommands** are namespaced: `sweep_start`, `sweep_poll`, `sweep_tree`,
   `sweep_packages`, `sweep_pause|resume|step|stop|reset`, `sweep_config`. Existing commands
   untouched.
10. **Dependencies.** py_trees (pure Python) added to requirements and the pyinstaller spec
    (check `--collect-all py_trees` is not needed); numpy already there; nothing from Isaac.
    Viam SDK is theirs (0.82); our code was on 0.78: check `ViamImage`/`pil` helpers.

## The sim machine, matched to theirs

| Theirs | Sim (package-shelf) |
|---|---|
| `viam:package-buddy` registry, `latest` | local build during development, then the registry |
| `viam:slack-bot` service `slack`, tokens in module env | same, our bot's tokens from `secrets/` (never in git; `update_config.py` writes them only to the cloud config) |
| obstacle-pack walls/table | obstacle-pack for the table and room; shelves stay engine/frame-system fakes (they carry level names the sweep reads) or move to obstacle-pack if it supports frames with parents |
| camera-tools recorder → Slack | replaces `probes/mailroom_video.py` for demo clips (raw camera feeds, posted to the sim channel) |
| watch switch (fake), retry button | same names (`01-watch-switch`, `02-retry`) |
| fragment for arm/gripper/camera | the engine components generated by `gen_machine_config.py` (Isaac models) |
| `intake` block | optional: the sim table + overview camera can run their intake too, which makes the sim a test bed for their flow as well |

## Order of work (PRs into package-buddy, each green on its own)

1. **Core, no viam:** `package_buddy/sweep/` with bt, tree, model, registry over `StateStore`,
   ports, fakes; tests ported (tree, registry, service-core state machine). Directory and
   slack_out wired through fakes.
2. **Reading:** `label_reader.read_region` (rectify, level, quarter turns, SHIP TO layout),
   `tracking_candidates`; label tests (synthetic oblique labels) ported.
3. **Perception and motion:** geometry, `Perception` (vision services + depth), `Mover`
   (survey views from the frame system), `Handler` (pick-and-turn; margin optional).
4. **Service wiring:** `sweep` block, settings, dependencies, arm lock, `sweep_*` DoCommands,
   display mode, web app as `applications`.
5. **Sim switch-over:** this repo's machine config uses package-buddy + slack-bot +
   obstacle-pack + camera-tools; `mailroom/` here shrinks to the sim-only pieces
   (ground truth, trials, scoring) importing `package_buddy.sweep`; re-run the gen1 trials
   and the pick-and-turn trials to show nothing regressed (same seeds, same scores).

## Open questions for the package-buddy maintainers and Brandon

- Fold the sweep into `package-buddy-main`, or a second model sharing a module-level
  arm lock? (Draft: fold in.)
- May the sim post to Slack through the real bot into the private sim channel (it did not
  before: dry run only)? Separate Slack app for the sim?
- Real-hardware target for the sweep: shelves in the office, or sim only for now? It
  decides how much of the handler's fallback (no margin readout) matters.

## After review (draft 2)

Verified against the code before adopting: package-buddy starts its DM inbox whenever a Slack
client exists (service.py:331-335, 499) and DMs claimants on a match (slack_out.py:214-225);
`Directory.match_employee` has no runner-up margin; the handler requires the Isaac gripper's
`vacuum` readout for its seal, weight, drop and put-back checks.

1. **Slack (blocker).** The sim uses a **separate Slack app** with no `SLACK_APP_TOKEN` (so
   slack-bot's Socket Mode inbox can't consume DMs), confirmed by its bot identity, never by
   token values. package-buddy gains a `dm_inbox: false` attribute; the sim sets no
   `notification_channel` and no `unknown_package_user`; sweep posts are channel-only, with a
   fake-Slack test that fails on any `user=` send.
2. **Gripper (blocker).** A `GripSense` port: `VacuumTelemetry` (the Isaac readout: seal,
   margin, release reason) and `HoldingOnly` (the real gripper's `is_holding_something`,
   their grip pause and lift check). "Too heavy" on real hardware comes from a size rule.
   Handler tests run against both.
3. **Matching.** Keep the "0 wrong person" property: `Directory` gains a runner-up margin and
   the initials/collision handling from `recipient.resolve`, with the collision tests ported.
4. **Registry** keeps its own atomic write-through file (no-double-notice across restarts
   depends on it); the StateStore is not used for it.
5. **Arm ownership** is a protocol, not just a lock: the table watcher, a sweep and
   reconfigure parking all take it, and stopping either flow awaits `arm.stop()`.
6. **Config.** `validate_config` must not require `camera-1` on a sweep-only machine; station
   constants (camera names, reach table, cup size) become attributes, not code.
7. **Depth.** A depth source with the camera's colour/depth extrinsics (a real RealSense's
   are not aligned, and its minimum range blanks close views); the sim's aligned depth is one
   implementation.
8. **Barcodes.** `decode_barcodes(formats=...)` and `tracking_candidates()`, so a package-id
   Data Matrix can't become the registry key.
9. **Sim machine.** Shelf levels stay frame-system fakes with geometry (the sweep reads deck
   heights from `get_frame_system_config`, which obstacle-pack geometries don't appear in);
   obstacle-pack only for the room and table.
10. **Releases.** Production pins `viam:package-buddy` at `latest`: pin it to a version (or
    release as prereleases) before the service-wiring PR merges.
11. **Regression gate.** Not "same seeds, same scores" (trials re-settle by millimetres, and
    the matcher changes): the ported fake-world tree tests, the registry restart test, the
    no-oracle lint on `package_buddy/sweep`, a matcher A/B on saved close-view frames, and one
    live smoke trial ("all tidy front labels notified, 0 wrong").

**Revised PR order**

0. Safety, no behaviour change in production: `dm_inbox` toggle, sweep-aware
   `validate_config`, `decode_barcodes(formats=)` + `tracking_candidates`, the Directory
   runner-up margin with collision tests. A design issue for the maintainers first (85 of 118 commits
   are hers).
1. Core, no viam: bt, tree, model, registry (own atomic file), ports, fakes; tree and restart
   tests; the no-oracle lint.
2. Reading: `read_region`; committed label fixtures; rapidocr in the dev dependencies.
3. Perception, motion, handler: the depth source, `GripSense`, station attributes; handler
   tests on both grip senses.
4a. Service wiring: the `sweep` block, the arm ownership protocol, `sweep_*` DoCommands.
4b. Display and the web app (her design area), separately.
5. Sim switch-over: the separate Slack app, the sim channel only; `mailroom/` here shrinks to
   ground truth, trials and scoring; the smoke trial.
