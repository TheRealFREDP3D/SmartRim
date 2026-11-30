# quests.py — Quest Context for Snapshots & Debrief

Tracks quest state across snapshots for debrief bundle v3.

## Functions

| Function | Description |
|----------|-------------|
| `update(client, day_label=None, path=None)` | Fetch quests via the SmartRim mod `state.quests`, merge with registry, return current quests |
| `load_registry(path=None)` | Load quest registry JSON |
| `save_registry(registry, path=None)` | Save quest registry |
| `list_quests(client)` | Ask the game for its quest list; returns `[]` on any problem |
| `summary_lines(records, max_chars=320)` | One-line summaries for debrief |
| `quests_from_snapshots(snapshots)` | Reconstruct quest timeline from snapshot dicts |

## Data Structures

### Quest Registry (`runtime/<run>/quests.json`)
Resolved through `config.quests_file()` (`{run_id}/quests.json`), overridable with
`DEFAULT_REGISTRY` or the `path` argument.
```json
{
  "quests": {
    "quest_id": {
      "name": "Quest Name",
      "state": "Ongoing|Completed|Failed",
      "start_day": 5,
      "end_day": 12,
      "rewards": [...],
      "description": "..."
    }
  }
}
```

### Snapshot Quest Entry
```json
{
  "quest_id": "Quest_123",
  "name": "Bandit Camp",
  "state": "Ongoing",
  "ticks_remaining": 120000
}
```

## Helpers
- `clean_text(text)` — strip RimWorld rich text tags
- `_detail(quest)` — extract structured fields from a SmartRim mod response

## Integration
- Called by `monitor.write_snapshot()` if `_quests` module available
- Used by `debrief_bundle` for quest context (snapshot quests, or `end.json`'s
  recorded-after-the-run list)
- Optional: mod builds without `state.quests` don't break snapshots

## Notes
- 187 lines
- One registry per run (a separate file per run, resolved through `config`)
- Enables quest-aware lessons in future