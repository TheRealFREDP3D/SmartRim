# replay.py — Replay Harness for Reflex Actions

Records SmartRim mod calls during a monitor run and replays them offline to test
reflex logic.

## Purpose
- Record: Monitor writes snapshots with full SmartRim mod responses
- Replay: Feed snapshots to `ReflexActor` without a live SmartRim mod
- Compare: Reflex decisions vs actual game outcomes

## Main Class: `MockCounselor`
Mimics the `counselor` module but reads from snapshot files instead of calling the
SmartRim mod.

```python
class MockCounselor:
    def __init__(self, snapshots_dir: str):
        self.snapshots = sorted(glob.glob(f"{snapshots_dir}/day-*.json"))
        self.index = 0
    
    def game_state(self) -> dict:
        # Return current snapshot as game_state format
    
    def call(self, method, params) -> dict:
        # Return recorded response from snapshot
```

## Functions
| Function | Description |
|----------|-------------|
| `run_replay(snapshots_dir, reflex_actions_path)` | Run reflex actor on recorded snapshots |
| `main()` | CLI entry point |

## CLI
```bash
python -m smartrim.replay runtime/<run>/snapshots
python -m smartrim.replay --actions memory/capabilities/reflex.yaml runtime/<run>/snapshots
```

## Output
- Per-snapshot reflex decisions
- Actions that would have fired
- Precondition pass/fail
- Comparison with actual `runtime/<run>/actions.jsonl`

## Notes
- 237 lines
- Used for regression testing reflex logic
- `python -m smartrim.replay` is the only entry point; there is no `sidecar/` copy