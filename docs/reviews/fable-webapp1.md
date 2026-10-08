# Fable review of docs/webapp.md draft 1 (2026-10-08)

Reviewer: Fable subagent, read-only against `docs/behavior-tree.md`, `mailroom/*.py`,
`module/main.py`, `tests/test_no_oracle.py`, `configs/machine.json`, `Makefile`, and
`cell-configure-webapp` (meta.json, `apps/configure/index.html`). Isaac and viam-server not run.
Decisions 1-3 taken as given.

## Blocking

1. **Pause and step can't be "stop ticking".** `AsyncAction.initialise` starts the task on the
   first tick; `update` reports completion (and writes the event) only on a later tick; a
   `Sequence(memory=True)` ticks the next child inside the *same* `tick_once` on SUCCESS. So
   halting ticks either leaves the finished leaf unreported or starts leaf L+1 before the pause
   lands. Change: a start gate in `AsyncAction`: `initialise` checks `ctx.gate`; `update`
   returns RUNNING until it opens, then creates the task. `pause` closes it (state `pausing`
   until no task is pending, then `paused`), `resume` opens it, `step` grants one start. `Check`
   and `Do` stay ungated, so a step is exactly one action leaf. Keep a slow tick while paused
   so status still updates. Test: pause during `LookFrom`; `ReadLabel` never starts and the
   `LookFrom` event is written.
2. **The service file location breaks the lint.** `test_no_oracle.py` walks `mailroom/` only and
   bans the literal `stocker`; `module/main.py` imports `stocker`. A service class in `main.py`
   is unlinted and sits one name away from ground truth. Change: `mailroom/service.py` (linted;
   it may import `viam.*` and `mailroom.*` only); `module/main.py` registers both models and
   nothing else; `validate_config` for `mailroom` lists arm, gripper, motion, `wrist-cam` as
   required deps and `labels`/`packages` as optional (second tuple); a test asserts the deps
   never contain `stocker` or `sim-world`. The dependency map then can't hand the tree an
   oracle, and the lint stays meaningful.
3. **Shelf geometry needs the robot client.** `viam_io.decks()` calls
   `robot.get_frame_system_config()`; the dependency map can't provide it. Change: read decks
   once at reconfigure through a `RobotClient` dialled to the module's parent address (verify
   the Python SDK's attribute name on `Module`; retry, since the frame system fills in after the
   module starts), or take decks as service attributes generated from `cell.json`. Everything
   else (`Mover`, `Camera`, `Gripper`, `Perception`) takes the dependency clients.
4. **Stop must be awaited.** `AsyncAction.terminate` fires `create_task(mover.stop())` and
   forgets it; cancelling the coroutine awaiting `motion.move` can't be relied on to halt
   execution in viam-server. Change: service `stop` = cancel the sweep task, await it, `root.stop(INVALID)`,
   then `await arm.stop()` and report `stopped` only after it returns. fable-bt1 §12's check
   ("does the isaac arm's `stop` halt an in-flight `motion.move`?") is now W0's first live test.
5. **Reconfigure and close mid-sweep.** `reconfigure` is sync (see `Stocker.reconfigure`), so
   it can't await an abort, and `Mover` holds dependency clients that reconfigure replaces.
   Change: reconfigure schedules the abort (the `stop` path), records an event, state `idle`,
   `last_error: "reconfigured"`; `close` awaits it with a timeout. A viam-server or module
   restart kills the sweep without cleanup: write `$DATA/mailroom/sweep.lock` at start, remove
   at end; a surviving lock at boot becomes `last_error: "restarted mid-sweep"` (the registry
   is write-through, so nothing double-posts). Loop ownership is otherwise fine: the sweep is
   one `create_task` on the module's loop, `tick_once` is instantaneous (Checks and
   `task.done()` polls), OCR already runs in `to_thread`; no second loop or thread.

## Should fix

6. **Next actions: two lists, defined by a walk.** From the tip up through its ancestors:
   a memory Sequence contributes its remaining children (expand a composite to its first leaf,
   a Selector's children joined with `?`); a Selector stops the success walk, and on failure
   contributes its next sibling; a Cursor contributes its next item on either outcome; the root
   contributes "sweep ends". Output `next_ok` and `next_else`, e.g. at `LookAtLabel`:
   `ok: ReadLabel → Resolve → AlreadyNotified ? Notify; then shelf-a/L4/04` and
   `else: Escalate; then shelf-a/L4/04`. `_next_candidate` mutates `taken` and
   `_next_viewpoint` mutates `vp_i`: add pure `peek_*` functions. Needs the root, which
   `sweep()` builds internally and discards: return or attach it to `ctx`.
7. **Tree transport.** Structure is static per `build()`: send it once per sweep
   (`tree_version` = sweep id, node ids from `behaviour.id`), and a `{id: status}` map plus the
   tip id in every status reply (~25 entries). No change detection needed. Fold `status`,
   tree statuses and `events {since}` into one `poll {since, tree_version, registry_version}`
   so the page gets an atomic snapshot in one round trip; 4 Hz per tab is negligible.
8. **Events durable and addressable.** One `$VIAM_MODULE_DATA/mailroom/events.jsonl`,
   `seq` = line index, so `since` survives restarts; a ring buffer serves reads. `limit` ≤ 200
   with `evidence` already capped keeps a reply under ~100 KB. The app never reads files, and
   the scorer sees atomic renames and append-only lines, so no concurrency work.
9. **Data the drawer needs isn't captured.** `Candidate` holds only a dHash and `Entry` has
   no image. Change: `Perception.locate` and `ReadLabel` keep the crop on the candidate; the
   service writes `$DATA/mailroom/crops/<key>.jpg` with the registry entry; `package {key}`
   returns it base64 (a 400 × 300 JPEG ≈ 60 KB is fine over DoCommand; never full frames).
   Persist dry-run posts per key too.
10. **Control semantics.** `start` returns `{ok, sweep_id, status}`; `start` while running or
    `pause` while idle return `ok:false` with the status, never a gRPC error (raise only for
    malformed commands). Control commands take an optional `client_id` (random per tab) echoed
    in a `control` event so the log shows who did what; last writer wins per decision 1. A
    root FAILURE (Cleanup holding) is a completed sweep with a `result`; `state: error` is
    reserved for the task raising, and `start` clears it. In `error` the header badge shows
    `last_error`, the controls reduce to Start and Stop, and the tree keeps its last statuses.
11. **`mailroom-view`.** Same module, declare the service as a dependency for ordering, but
    take a direct reference through a module-level registry (injection would give a gRPC stub
    and the frame would round-trip through viam-server). RDK's stream server streams modular
    cameras by calling `get_image` repeatedly, so cache the encoded JPEG until the frame
    changes. Burn in leaf name, candidate and frame age so a stale frame reads as stale;
    expose `frame_seq`/`frame_age_s` in status. Fallback `getImage` at 2 Hz is right.
    Overlays belong in the service: the browser can't align boxes to a live stream whose
    frame isn't the one the detections came from.
12. **Module packaging.** `MODULE_FILES` ships neither `mailroom/` nor
    `scripts/slack_notify.py` (which `SlackNotifier` loads by path). `viam_io.py` sets
    `TMPDIR` to `.scratch/tmp` relative to the repo at import; in the module that is the
    unpacked module directory, replaced on upgrade: use `$VIAM_MODULE_DATA`. `Reader.__init__`
    loads RapidOCR synchronously; do it lazily in a thread so reconfigure stays fast.
13. **Namespace.** `meta.json` says `build-on-viam-remote:package-shelf`, `machine.json`
    `viam-labs:package-shelf:stocker`, the plan `viam-labs:package-shelf:mailroom`. One.
14. **Test seam.** W0's "tests through DoCommand with the fakes" needs a constructor that takes
    ports directly (`MailroomService.from_ports(ctx)`), and `FakeMover` needs a cancellable
    slow move so stop-mid-move is testable.

## Nice to have

- Front end: Vite + React + TS is right; `base: './'` since the app serves under
  `/machine/<host>/`. Verify with a throwaway upload that sibling `assets/` files are served
  (`cell-configure-webapp` is single-file with esm.sh imports, so this is unproven); fall back
  to `vite-plugin-singlefile`. Bundle the SDK. d3-hierarchy for layout, React for the SVG:
  correct ownership. Verify `GenericServiceClient` exists and `StreamClient.getStream` yields
  a `MediaStream` for a `<video>` ref.
- Local dev: `vite dev` against the cloud machine through app.viam.com signalling. Keys in
  `.env.local`, not the URL.
- Browser disconnect: say that the service owns the sweep and nothing depends on a client
  being present; a step or sweep runs to its end unattended (`max_s` is the only watchdog).
- Scoring tab: acceptable; the lint protects the robot path, not the operator's eyes. One file
  (`src/scoring.ts`, the only place `stocker` appears), read-only, no control command
  reachable from it, so a manifest can't steer `skip`. Keep `score_mailroom.py` canonical.
- `levels` on `start` must rebuild viewpoints per sweep (today they're fixed in `Context`).

## Phasing

The order is right; W0 is most of the work and its done-criteria are good once §1, §4 and §14
are in them. W1's "every panel updates" should include the restart case (§5, §8). Move the
package drawer (§9) and `mailroom-view` (§11) after controls, as planned; the 3D view and
Scoring are last.

## First version scope

- `mailroom/service.py` with the start gate, awaited stop, abort on reconfigure/close,
  `sweep.lock`, data under `$VIAM_MODULE_DATA/mailroom/`, deps declared, decks via parent
  client; packaging fixed (§12, §13).
- API: `poll` (status + tree statuses + events since), `tree` (structure), `packages`,
  `start {levels?}`, `pause`, `resume`, `step`, `stop`, `config {standoff_mm, summary}`.
  Defer `package {key}`, `sweeps`, `skip`, `retry`/`forget`/`picked_up`, `slack: live`.
- Tests on the fakes through the service: pause at a leaf boundary, step once, stop mid-move
  with `arm.stop` awaited, restart mid-sweep reports it, deps never include the stocker.
- Page: header with state and the four buttons, Now with `next_ok`/`next_else`, the
  status-coloured tree, events, packages table, wrist-cam stream with `getImage` fallback.
- First live check: `arm.stop()` halts an in-flight `motion.move` on the isaac arm.
