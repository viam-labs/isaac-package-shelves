# Review: the mailroom behavior tree into package-buddy (draft 1)

Reviewed against `docs/package-buddy-merge.md`, `package-buddy` main @ 1d53c53, `mailroom/` @ ec6ae9d, `slack-bot` module.go, and the production config in `.scratch/pb/machine-config.json` (tokens referred to by key name only).

## Verdict

The split is right in outline (oracles stay, tree/perception/handler move) and folding the sweep into `package-buddy-main` is defensible. Not mergeable as planned: two blockers (the sim can DM real people through package-buddy's existing claims/DM paths; the pick-and-turn handler fails every real pick because it requires the Isaac `vacuum` telemetry), and several decisions ("their Directory", "Registry over StateStore", "a single async lock") silently drop properties the sim trials were scored on. Fix the plan's Slack and gripper sections, land safety changes first, and split PR 4.

## Findings

### 1. Blocker: sim DMs and pings real people through code the plan doesn't touch

- `service.py:331-335` builds `DmInbox` whenever a slack client exists; `_start_tasks` (498-499) runs it. `slack_wanted` is true as soon as `slack_debug_channel` is set, so "no `notification_channel`" does not stop DMs.
- `DmInbox.handle` (dm_inbox.py:87-111) replies to every DM and records claims; `pipeline.publish` → `notify_claimants` (slack_out.py:214-225) DMs claimants, and claims match by *substring* of any barcode/OCR text (claims.py:119-126). If the sim shares the prod Slack app, two Socket Mode consumers split the inbox (slack-bot/events.go; module.go:355-369): the sim answers real `track` DMs and prod never sees them.
- `format_debug_summary` (slack_out.py:55) posts a real `cc <@U…>` when `unknown_package_user` resolves; prod sets it to a real person. slack-bot sends with `MsgOptionText(text, false)` (module.go:554), so any `<@U…>` in text pings.

Change: (a) the sim uses its *own* Slack app (the token behind `scripts/slack_notify.py`; confirm via `auth.test` `bot_user` that it is a different app from the prod `SLACK_BOT_TOKEN`, comparing identities, never values), with **no `SLACK_APP_TOKEN`** in the sim module env, so `poll_events` errors and the inbox loop only warns (dm_inbox.py:136-140); the sim bot needs `users:read`, `files:write`, `groups:history` added or the Directory and photo threads fail. (b) sim config: no `notification_channel`, no `unknown_package_user`. (c) sweep posts go through `SlackReporter` channel-only methods, never `pipeline.publish`; add a `FakeSlack` test asserting no `send_message(user=…)` from a sweep. (d) Add `dm_inbox: false` as an attribute anyway (prod benefit: today it cannot be turned off). Answer the open question: separate app is required, not optional.

### 2. Blocker: the handler cannot pick with the real gripper

`Handler.pick` (viam_io.py:909-913) demands `vac["sealed"]` and `phase in (holding, sealing)`; `_vacuum()` returns `{}` without the Isaac `vacuum` DoCommand, so every real pick opens the gripper and retreats as `no_grip`. `show()` (957-959) and `put_back()` (989-991) then report `dropped`. The plan's "margin optional" fallback covers one of four checks. Change: a `GripSense` port with two implementations (`VacuumTelemetry` for Isaac; `HoldingOnly` using `grab()`'s return and `is_holding_something`, `None` = unknown, as `ViamGripper.holding` already does, adapters/arm.py:208-215), chosen by probing the DoCommand once at construction. Gate on the real `viam:ufactory:vacuum_gripper` (not checked out here): does `is_holding_something` report anything? Prod intake uses `grip_seconds: 4`, `lift_mm: 200`; the handler's 0.4 s / 10 mm are sim-tuned and need attributes.

### 3. Should-fix: Decision 1 drops the "0 wrong person" property

`Directory.match_employee` (directory.py:163-193) takes the best score ≥ 0.72 with no runner-up margin and no mailstop tiebreak; `recipient.resolve` (recipient.py:78-95) requires a 0.06 margin and returns `runner_up`, which `Escalate` posts (tree.py:386-387). Against 219 Slack users instead of 6 roster names, collisions multiply, so "same scores" cannot hold by construction. Change: add `min_margin` and runner-up to `Directory.match_employee` (returns `low_confidence` when ambiguous; prod benefits too), and port the fictional-collision cases (two Alexes, Zhang/Zheng) as Directory tests.

### 4. Should-fix: Registry over StateStore weakens no-double-notice

`Registry._save` is a synchronous atomic write-through called from the leaves (tree.py:349, 395); `StateStore.save` is async and "must not raise" (store.py:32-34, 89-97). A swallowed write failure re-posts next sweep. Keep the registry's own atomic file under `VIAM_MODULE_DATA` (or make Notify await and verify the save), and keep the kill-mid-sweep test.

### 5. Should-fix: arm ownership is a protocol, not a lock

- `TableWatcher.poll_once` (intake.py:542-562) calls `intake.run` from its own loop; `_set_armed` (service.py:558-582) waits on `intake.running`, not a sweep. The lock must wrap `on_package` and be *held* by the sweep for its duration, with `_set_armed`'s park and `_start_intake`'s park taking it.
- `reconfigure` cancels tasks synchronously (service.py:307) then `_start_intake` parks (`park_on_reconfigure` default true). `bt.sweep` cancels leaf tasks but nobody calls `arm.stop()`; the mailroom made that the canceller's job (`MailroomCore.stop`, mailroom/service.py:160-176). Reconfigure mid-pick would plan a park while holding a package with no payload geometry. Change: the sweep core survives reconfigure like `self.ocr`; `_start_intake` awaits the arm lock before parking; a sweep ends with `go_home` + `table.rebaseline()` (the baseline logic at service.py:571-580 depends on it).
- RETRY: `RetryButton.push` → `_intake_command("retry")` needs intake configured and armed (service.py:727, 743). A sweep's `put_back_failed` needs `sweep_retry {key}`, not the button.

### 6. Should-fix: validate_config requires `camera-1` on a sweep-only machine

`validate_config` (service.py:277): `required = [settings.camera] if settings.intake is None`. A sim with a `sweep` block and no `intake` fails validation unless a `camera-1` exists. Make `sweep` lift the requirement like `intake` does.

### 7. Should-fix: station constants hardcoded in "product" code

`CAM="wrist-cam"`, `GRIPPER="gripper"`, `CAM_THETA=-90`, `MAX_EYE_Z_MM`, `REACH_X_BY_Z` (arm base 450 mm from the shelf), `CUPS_MM`, `HEAVY_MARGIN` (viam_io.py:55-69, 759-763). Prod's wrist camera is `cam`; prod gripper frame z is 130 vs the sim's 165. All become `sweep` attributes or are derived from the frame system.

### 8. Should-fix: real RealSense depth is not the sim's depth

The module documents color→depth extrinsics (~14.7 mm) and raw BE depth (viam-camera-realsense README 94-97, 122); `geometry.py` maps depth onto color by scale only (`points_in_box`) with one pinhole. Plane fits at 150-300 mm will be offset; real Min-Z (D455 ≈ 0.5 m at 1280×720, check the datasheet) means close-view depth is mostly zeros, so `read_region`'s rectify path never runs and the crop path carries the read. `_depth()` BE parsing matches the default. Change: select color by name and depth by mime, apply extrinsics, and treat depth as optional in every geometry call.

### 9. Should-fix: the sim's DataMatrix becomes the registry key

Sim labels carry the package id in a DataMatrix (packages/labels.py:4-5, 137); `decode_barcodes` reads all formats. If only the DataMatrix decodes, `tracking_candidates()` ranking falls through to it and the registry keys on `trk:<sim id>` (the oracle the allowlist blocked), and scoring becomes trivial. Change: `decode_barcodes(rgb, formats=…)` with a `sweep.symbologies` attribute defaulting to carrier formats; the ported no-oracle lint checks the sweep never calls the unfiltered decode. Keep ranking in `label_reader.py` (the lint bans the literal `"DataMatrix"`).

### 10. Should-fix: the "sim matched to theirs" table

- Shelves: the sim's level frames are `rdk:builtin:fake` generics with `frame.geometry` under a `shelf` parent (gen_machine_config.py:67-91); `decks()` (viam_io.py:107-129) reads `physical_object.box` from `get_frame_system_config`, which obstacle-pack's `attributes.geometries` (prod config) does not populate. Don't move them; document `<shelf>-level-N` + yaw-only as the site contract in the model doc.
- Recorder: prod `03-record` posts to `#build-package-buddy-testing` and reads HDMI scanouts the headless sim lacks; set `slack_channel` to the sim channel and sources to `overview-cam`/`inspect-cam`.
- `slack_name` is `"slack"` on prod (default `slack-bot`); motion is `builtin` vs the sim's `motion`.
- "Run their intake too" needs taught poses, a table camera and `detect_region`: stretch, not matched.
- Prod pins `viam:package-buddy` at `latest`: every tag lands on the robot. Pin prod to a version before PR 4 merges, or release PR 4 as a prerelease.

### 11. Nits

`viam_io.py:27-33` sets `os.environ["TMPDIR"]` process-wide at import (drop in the port). `annotate.FONTS` points at `packages/fonts`; use the bundled fonts. `Frame` name collision (adapters/camera.py bytes+mime vs model.py PIL+pose+depth): name the new depth source. `tree.py:171` and `poll`'s `ground_truth` field are sim concepts in the core; use a generic `perception_mode`. `meta.json` has `applications: null` and `build.sh` tars only `meta.json dist/main`: the Vite app needs a build step or committed static files. py_trees imports `pydot` at top (display.py:27); pure Python, no `--collect-all`. `mailroom/service.py:241` uses `dict | dict` (3.9+); confirm the cloud builder's Python. `test_reader.py` depends on `packages/labels.py` and `importorskip(rapidocr)`: commit rendered label PNGs and add rapidocr to `requirements-dev.txt` or the reading PR ships untested. Package-buddy treats `{}` as `read_label` (service.py:711-723): a webapp bug grabs a frame and posts.

## Ownership and test strategy

85 of 118 commits are from one maintainer, every feature via `feature/*` PR. Open a design issue (this plan, trimmed) before PR 1; `render.py`/`display.py` are the maintainers' design area (`STEPS` hardcoded at display.py:44-52), so keep display changes in their own PR. Regression gate: trials re-settle by millimetres (mailroom-trials.md: trials 1-5 rescored), so "same seeds, same scores" is not a gate. Gate on the ported fake-world tree tests, the registry restart test, the no-oracle lint pointed at `package_buddy/sweep`, and a matcher A/B on the saved close-view frames (`frame_dir`, mailroom/service.py:148); run one live trial as smoke with "≥ 7/7 tidy notified, 0 wrong".

## Revised PR order

0. **Safety, prod-neutral:** `dm_inbox` toggle; `sweep`-aware `validate_config`; `decode_barcodes(formats=)` + `tracking_candidates`; Directory `min_margin`/runner-up with collision tests. Design issue filed.
1. **Core, no viam:** bt, tree, model, registry (own atomic file), ports, fakes in `tests/`; tree + restart tests; no-oracle lint.
2. **Reading:** `read_region`; committed label fixtures; rapidocr in dev deps.
3. **Perception, motion, handler:** depth source with extrinsics; `GripSense` port; station constants as attributes; handler tests on both grip senses.
4a. **Service wiring:** `sweep` block, arm lock protocol, `sweep_*` DoCommands, reconfigure/stop semantics. Prod pinned before merge.
4b. **Display and web app:** Scene sweep mode, `applications` build.
5. **Sim switch-over:** separate Slack app without `app_token`; sim channel only; `mailroom/` shrinks to ground truth, trials, scoring; smoke trial.
