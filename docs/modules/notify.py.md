# notify.py — Desktop Notifier

Desktop notifier for urgent alerts. Polls the active run's `alerts/current.json`
and pops a small always-on-top window (plus a beep) whenever a **new** urgent
signature appears, so the player is alerted while looking at the game rather than
at the dashboard.

## Key functions
```python
check_once() -> bool
    # Read current.json, compare the urgent signature with the last notified one,
    # beep + popup + persist the signature when it changed. True when it fired.

main(argv=None) -> int      # --once | [--interval N]
```

## Helpers (private)
| Function | Description |
|----------|-------------|
| `_alerts_dir()` | `ALERTS_DIR` or `config.alerts_dir()` |
| `_notified_file()` | `<alerts dir>/last_notified.json` |
| `_load_alerts()` | `current.json`, tolerating a missing/corrupt file |
| `_signature(alerts)` | sorted list of `{"type": "urgent"}` messages |
| `_load_last_notified()` / `_save_last_notified(sig)` | the dedup state |
| `_beep()` | `winsound.MessageBeep` on Windows, `\a` elsewhere |
| `_popup(title, message)` | a small tkinter window that auto-closes after 12s; falls back to console when no GUI |

## Data files
- Reads: `runtime/<run>/alerts/current.json` (written by `monitor.poll_once`)
- Writes: `runtime/<run>/alerts/last_notified.json` (the signature already shown)

## Callers
- `start-notify.ps1` / `start-notify.sh`
- Manual use while the monitor runs; nothing else imports it

## Gotchas
- The signature is the set of urgent **messages**, so a repeated identical alert
  does not re-popup; a changed wording or a new alert does.
- `ALERTS_DIR` is the test/tooling override; `None` means "the active run".
- Every failure path is a `print`, never a raise: a notifier that crashes on a
  transient read is worse than one that misses a popup.

## CLI
```bash
python -m smartrim.notify                # loop (default 5s)
python -m smartrim.notify --once
python -m smartrim.notify --interval 10
```

## Notes
- 151 lines
- Needs nothing beyond the standard library (tkinter for the popup); no Pillow,
  no network