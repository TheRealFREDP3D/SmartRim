# promote.py — Candidate → Lesson Promotion Logic

Shared candidate-to-lesson promotion rules, used by both the interactive CLI
(`python -m smartrim.situation promote`) and the automated `pipeline`. Deterministic
and side-effect-light: the rules decide, and a human decides the rest.

## Key functions
```python
load_candidates(path) -> list[dict]
    # Parse a candidates JSONL file; `#` comment lines are skipped, never promoted.

similarity(a, b) -> float
    # Token Jaccard similarity between two texts.

find_duplicate(candidate, existing_lessons, threshold=DUPLICATE_THRESHOLD)
    # -> (lesson_id, score) of the best match, or None.

auto_promote_rules(candidate, existing_lessons, batch_signatures=()) -> list[str]
    # Empty list = promote; otherwise the skip reasons.

next_lesson_number(existing_lessons) -> int
    # Next L-NNNN id from the existing store.

load_existing_lessons(lessons_file=None) -> list[dict]

append_lessons_to_store(promoted, lessons_file=None) -> bool
    # Append via SqliteLessonStore (keeps the FTS index in sync); raw JSONL append
    # on failure. Returns True when the SQLite path was used.

annotate_candidates_file(path, promoted_map)
    # Rewrite a candidates file, tagging promoted lines with `promoted_as` and
    # `status: "promoted"`.

promote_rule_based(candidates, existing_lessons, *, lessons_file=None,
                   dry_run=False, today=None) -> (promoted, skipped, mapping)
```

## Auto-promotion rules
A candidate is promoted only when all five hold:
1. `title`, `recommendation` and `rationale` are non-empty;
2. `source` is non-empty (a cited observation);
3. at least one trigger scoping field (`phases`, `threats` or `resources`) is
   non-empty — too-broad lessons are never retrieved anyway;
4. no duplicate of an existing lesson (token similarity >= 0.8 on
   title + recommendation) and no duplicate within the batch;
5. `status` is forced to **needs_review** — automatic promotion never activates a
   lesson.

Anything already carrying `promoted_as` is skipped as "already promoted".
A lesson that fails `situation.validate_lesson` (ignoring the "bad id" error, which
candidates always trip because they have no id yet) is skipped with the reasons.

## Data files
- Reads: the candidates JSONL, `memory/lessons.jsonl`
- Writes: `memory/lessons.jsonl` (+ derived `lessons.sqlite`), and the candidates
  file's `promoted_as` annotation

## Callers
- `pipeline.run_pipeline()` step 4
- `situation.main()`'s `promote` command (interactive selection over
  `load_candidates`)
- `evaluate.cmd_lessons()`'s `--dupes` report (uses `similarity`)

## Gotchas
- `DUPLICATE_THRESHOLD = 0.8` is a module constant; `evaluate --dupes` reports at
  `>= 0.6` with its own threshold, so the two numbers intentionally differ.
- `append_lessons_to_store()` picks the SQLite path next to a non-default JSONL
  file by deriving `<jsonl>.sqlite`, so tests never touch the real index.
- `annotate_candidates_file()` is only called when `mapping` is non-empty and the
  run is not a dry run.

## Notes
- 220 lines
