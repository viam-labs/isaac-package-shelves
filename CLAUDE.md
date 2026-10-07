# isaac-package-shelf — notes for Claude sessions

- Read PLAN.md (decisions, gates, status) and README.md (how to run, traps) first.
- Never launch Isaac except through scripts/run_guarded.sh (cloud_up.sh / local_up.sh do).
  One Isaac at a time on this machine; another session (viam-isaac-sim QC cell) shares the
  GPU slot. Never write to /tmp; scratch goes in .scratch/.
- Engine changes go in the worktree ~/viam/wt-isaac-sim-xarm6 (branch xarm6-package-shelf),
  never in ~/viam/viam-isaac-sim (another session's checkout). New world DoCommands go after
  add_usd in models/world.py.
- configs/cell.json is the single source of geometry; regenerate the stage
  (shelf/build_stage.py) and the machine config (scripts/push_config.sh) after editing it.
  After a push wait ~25 s and verify before measuring.
- Mount offsets are in Viam's end-effector frame; Isaac link6 = that frame turned 180 deg
  about z (measured). The wrist-cam Viam frame is measured by probes/camera_frame.py.
- secrets/ (part secret, API keys) is gitignored. Never commit it.
