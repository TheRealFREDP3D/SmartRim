# lesson_store.py — Lesson Persistence Abstraction

Provides protocol + two implementations for lesson storage and retrieval.

## Protocol: `LessonStore` (ABC)

| Method | Description |
|--------|-------------|
| `load_all()` | Load all lessons |
| `retrieve(situation, limit=5, query_text=None)` | Semantic search |
| `reindex(verbose=True)` | Rebuild search index |
| `save_all(lessons)` | Persist all lessons |
| `append(lesson)` | Append single lesson |

## Implementations

### `JsonlLessonStore` (Source of Truth)
- File: `memory/lessons.jsonl` (human-editable, tracked in git)
- No semantic search — exact match on trigger fields only
- `query_text` ignored

### `SqliteLessonStore` (Query Index)
- File: `memory/lessons.sqlite` (derived, gitignored)
- FTS5 full-text search on trigger fields + recommendation + rationale
- Rebuilt via `sync_sqlite()` or `python -m smartrim.situation reindex`

## Dataclass: `Lesson`
```python
@dataclass
class Lesson:
    id: str
    title: str
    trigger: dict          # phase, threats, resources, difficulty, storyteller, biome
    recommendation: str
    rationale: str
    source: list[str]
    confidence: float      # 0.0-1.0
    status: str            # "active" | "needs_review" | "retired" (schemas/lesson.schema.json)
    tags: list[str]
    times_applied: int = 0
    times_helped: int = 0
    times_failed: int = 0
    source_runs: list[str] | None = None
    last_updated: str = ""
```

## Factory
```python
def get_store(use_sqlite: bool = True) -> LessonStore:
    # use_sqlite=True -> SqliteLessonStore; False -> JsonlLessonStore
```

## Helpers
- `_normalize_list(val)` - normalize list/singleton to list (shared with situation.py)
- `_ci_contains(allowed, value)` - case-insensitive membership for trigger fields

## Editing (`update_lesson`)
```python
EDITABLE_LESSON_FIELDS = (title, recommendation, rationale, status, tags,
                          confidence, phases, threats, resources,
                          difficulty, storyteller)

update_lesson(lesson_id, changes, path=None, actor="dashboard", note="")
    -> (ok, detail)
```
The single writer path for a **UI edit** of `memory/lessons.jsonl`:

- loads through `JsonlLessonStore`, merges the changed fields (the trigger slices
  merge into `lesson.trigger`, tags/confidence are coerced, `last_updated`
  moves);
- validates the merged record with `situation.validate_lesson` **before**
  writing, so a schema violation leaves the file untouched;
- refuses anything outside `EDITABLE_LESSON_FIELDS` — the id, the outcome
  counters (`times_*`) and `source_runs` belong to the learning loop, so an edit
  cannot rewrite history or reset a track record;
- appends a row to `runtime/control/memory-edits.jsonl` with the actor, the
  changed fields and an optional note, because this file is git-reviewed.

## Sync
```python
def sync_sqlite(db_path=DEFAULT_SQLITE_PATH, jsonl_path=DEFAULT_JSONL_PATH, verbose=False):
    # Rebuild SQLite from JSONL
```

## Notes
- JSONL is source of truth; SQLite is derived index
- Mutable defaults in dataclass use `None` and normalized in `__post_init__`
- 718 lines