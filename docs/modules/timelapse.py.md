# timelapse.py — Timelapse Capture

Takes in-game screenshots at configured hours (default 6am and 6pm) and compiles
them into an animated GIF so a colony's growth can be reviewed as a timelapse.

## Key functions
```python
capture(run_id=None, label=None) -> dict
    # Take one screenshot now; returns {"ok", "path", "run_id", "day", "hour"}
    # or {"error": ...}.

list_captures(run_id=None) -> dict
    # {"run_id", "dir", "index", "files"} — never creates a directory.

build_gif(run_id=None, output=None, duration=800) -> dict
    # Compile the run's PNGs into timelapse.gif. Requires Pillow.

should_capture_now() -> bool
    # True at a configured hour, when a run is known and no capture exists yet
    # for this date+hour.

main(argv=None) -> int    # capture | build | list | status
```

## Config
| Env | Default | Meaning |
|-----|---------|---------|
| `TIMELAPSE_ENABLED` | `1` | `0` disables capture entirely |
| `TIMELAPSE_HOURS` | `6,18` | Comma-separated capture hours |
| `TIMELAPSE_DIR` | `None` | Test/tooling override; `None` means `runtime/<run>/timelapse` |

`_resolve_run()` refuses the `current-run` sentinel, so no timelapse directory is
ever created under that name.

## Capture details
`capture()` finds the region covering all colonists (`list_colonists` →
`get_pawn` per colonist) with a 35-cell margin, falling back to a 120x120 box
around the map centre when no positions are available, then calls
`screenshot(x, z, w, h, include_ui=False)`. Before capture it snapshots pause,
time speed, and open windows. Cleanup runs in `finally`: it closes only newly
opened, identifiable screenshot-save dialogs, leaves unrelated or ambiguous
player windows alone, and restores the prior pause/speed through the gated
`set_speed` tool. Cleanup refusals are returned as `cleanup_error` rather than
bypassing policy. The PNG is downsized to at most 1024px with Pillow (or copied
when Pillow is missing), and day/hour are recorded from game state.

## Data files
- Writes: `runtime/<run>/timelapse/<label|capture-YYYYmmdd-HHMMSS>.png` and
  `runtime/<run>/timelapse/index.json` (`[{file, timestamp, day, hour}]`)
- Reads: `runtime/<run>/timelapse/index.json` and the directory listing
- `_run_dir(..., create=False)` is used by every read path — opening the TUI's
  timelapse tab must not create an empty directory.

## Callers
- `monitor.main` — the polling loop calls `should_capture_now()` after every
  `poll_once()` and `capture()` when it is time (capture is off the loop, and a
  failure is logged at debug and swallowed)
- `dashboard.py`'s Timelapse tab (`timelapse_tab`), which can also capture on
  demand and build the GIF

## Gotchas
- `build_gif()` needs Pillow and fails with a readable message when it is absent.
- `list_captures()` includes PNGs not in the index, so files copied in by hand are
  still listed.
- Every SmartRim mod API failure inside `capture()` is caught and returned as `{"error": ...}`
  rather than raised: a timelapse that fails must not take the monitor with it.
- Capture labels are single safe filename components; traversal, absolute/drive/UNC
  paths, control characters, and Windows device names are rejected. Collisions get
  a numeric suffix instead of overwriting an earlier frame.
- Index updates are atomic and serialized across processes.

## CLI
```bash
python -m smartrim.timelapse capture [--run-id ID] [--label NAME]
python -m smartrim.timelapse build   [--run-id ID] [--output PATH] [--duration 800]
python -m smartrim.timelapse list    [--run-id ID]
python -m smartrim.timelapse status
```

## Notes
- Capture cleanup is best-effort and policy-gated; inspect `cleanup_error` when a
  screenshot succeeds but the game state could not be fully restored.
