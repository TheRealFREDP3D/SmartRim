# protocol.py — Run Protocol

What a *comparable* run is, and how to enforce it. The evaluation protocol
(`docs/RUN-PROTOCOL.md`) fixes scenario, storyteller, difficulty, run length and the
no-reload rule so runs can be compared; the sidecar cannot see the scenario or the
tile from the current SmartRim mod summary, but it can see what the game reports — storyteller, difficulty and
`daysPassed`. Those are stamped on every `end.json` as a fingerprint, and the
evaluator refuses mismatched protocols by default.

## Constants
```python
PROTOCOL = {
    "scenario": "Crashlanded",
    "storyteller": "Cassandra Classic",
    "difficulty": "Adventure story",
    "run_days": 11,
    "biome": "temperate forest (flat)",  # human-checked; recorded, not enforced
}
ENFORCED_KEYS = ("storyteller", "difficulty", "run_days")
```
Only what the game itself reports is fingerprint-checked. Scenario and tile are
human responsibilities — they are why the protocol forbids reload/scumming.

## Key functions
```python
normalize(value) -> str                      # strip + lowercase, for comparison

protocol_fingerprint(*, storyteller=None, difficulty=None, run_days=None) -> dict

stamp(marker, *, storyteller=None, difficulty=None, run_days=None) -> dict
    # Return a copy of the marker with a `protocol` block attached.

protocol_matches(marker) -> bool
    # True when a definitive marker conforms to the protocol.
```

## Data files
- Writes nothing directly: the `protocol` block lands on `runtime/<run>/end.json`
  through `monitor.write_run_end` (definitive) or `runmarker.close_run`
  (inconclusive), both of which call `stamp()`.
- Reads the `protocol` key back off that marker.

## Callers
- `monitor.write_run_end` — stamps the definitive marker
- `runmarker.close_run` — stamps the inconclusive marker
- `evaluate.summarize_run` / `protocol_matches` — the `protocol_ok` column and the
  `--include-any-protocol` escape hatch

## Gotchas
- `stamp()` returns a **copy**; it does not mutate the marker it is handed.
- `protocol_matches()` fails closed: a missing, non-dict, or unparseable
  `run_days` fingerprint is a mismatch, and an unknown storyteller/difficulty
  string is a mismatch — never a pass.
- `PROTOCOL["run_days"]` is 11 because `daysPassed` counts 0 on day 1.

## Notes
- 65 lines; pure data + predicates, no I/O beyond the marker it is given
- Definitive endings (monitor-written) are the only valid comparison set;
  inconclusive markers are quarantined separately by `runmarker.is_inconclusive`
