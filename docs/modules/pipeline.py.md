# pipeline.py — One-Command Post-Run Pipeline

The single command that turns a finished run into debrief, bundle, LLM analysis and
candidate lessons. Each step is idempotent and each is skippable, so a run can be
re-processed after a model swap without redoing the earlier work.

## Key functions
```python
run_pipeline(run_id, *, use_llm=True, auto_promote=True, render=True,
               dry_run=False, model=None, provider=None,
               render_path=None, lessons_file=None) -> dict | None

main(argv=None) -> int
```

## Steps
1. **Debrief** — `debrief.generate_debrief()` regenerates
   `runtime/<run>/debriefs/<run>.md`.
2. **Bundle** — `debrief_bundle.build_bundle()` writes `<run>.bundle.md` and
   `<run>.response.md`.
3. **LLM** — `debrief_llm.analyze_debrief()` writes the analysis
   (`<run>-llm.md`) and candidate lessons
   (`runtime/<run>/candidates/<run>-<timestamp>.jsonl`). Resolves the model with
   `llm.resolve_model(task="debrief")`, overridable by `--model` / `--provider`.
4. **Promote** — `promote.promote_rule_based()` auto-promotes candidates that pass
   the rules as **needs_review** lessons, never `active`; everything else is listed
   with its reason.
5. **Render** — regenerate `memory/lessons-learned.md` when promotions happened.

The run must have snapshots; without them the pipeline prints and returns `None`.
A missing `end.json` (or `manual_close` / `monitor_abort`) prints a warning but
still runs — the data is real, just not a definitive evaluation datapoint.

The pipeline never edits game state and never activates a lesson. Flip
`needs_review` → `active` with a human decision (`python -m smartrim.situation
promote`, or by editing the JSONL) after reading the candidate.

## Data files
- Reads: `runtime/<run>/snapshots/day-*.json`, `runtime/<run>/advice.jsonl`
- Writes: `runtime/<run>/debriefs/*`, `runtime/<run>/candidates/*`,
  `memory/lessons.jsonl` (+ derived `lessons.sqlite`) and
  `memory/lessons-learned.md` on step 5

## Callers
- The `python -m smartrim.pipeline <run-id>` CLI
- `docs/RUN-PROTOCOL.md`'s post-run instructions (it is the step that actually
  builds the debrief and the candidates; `debrief add-lessons` only archives)

## Gotchas
- On a schema-validation failure the pipeline stops after step 3 and returns a
  report carrying `schema_error`: no candidates written, nothing promoted.
- `--skip-llm` reuses the newest existing candidates file and fails loudly if none
  exists yet.
- `--dry-run` reports what would be promoted and writes nothing (the candidates
  file is not annotated either).
- `run_id` is validated: a path separator or a leading dash is refused with exit 2.

## CLI
```bash
python -m smartrim.pipeline run-005
python -m smartrim.pipeline run-005 --skip-llm          # reuse existing candidates
python -m smartrim.pipeline run-005 --no-promote        # stop after the LLM step
python -m smartrim.pipeline run-005 --no-render
python -m smartrim.pipeline run-005 --dry-run --model gemma4-e2b-rimworld
```

## Notes
- 200 lines
- `BUNDLE_SYSTEM` here is the fallback system prompt; the v3 bundle carries its own
  task contract, so it is only used when the bundle is not a v3 one
