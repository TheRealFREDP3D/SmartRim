# eval_models.py — Model Evaluation (A/B Debrief)

Evaluate multiple models on same debrief bundle, score with rubric.

## Function
```python
def eval_one(run_id, bundle_text, provider, model, *, reuse_existing,
             rubric_labels, system) -> tuple[ScoreRow, str]:
    # Sends the bundle to one model, writes the response file, scores it.
```

## Scoring Rubric
| Criterion | Weight | Description |
|-----------|--------|-------------|
| Format | 2 | Both sections present, valid fenced JSON with exactly the required lesson keys, Section B at most 10 bullets |
| Timeline grounding | 2 | Every candidate cites a day string or `wiki:` page |
| Wiki accuracy | 2 | `wiki_pages_used` present on every candidate |
| Unverified claims | 2 | Each candidate hedges what it could not verify |
| Invention | 1-2 | No asserted mechanics/numbers without a hedge |
| Scope fields | 2 | `trigger` carries phases/threats/resources |
| Actionability | 2 | Recommendation begins with an action verb |
| Failure analysis | 2 | `cause_chain` of at least 2 links |
| Restraint | 2 | 3-6 candidate lessons |
| Calibration | 2 | Confidence tracks the amount of evidence |

Totals are 0-20 (`criteria[1]` .. `criteria[10]`).

## ScoreRow
```python
@dataclass
class ScoreRow:
    provider: str
    model: str
    total: int
    criteria: list[int]      # 1-indexed criteria[1..10]
    weakest: str
```

## Helpers
- `_extract_fenced_json()` — extract ```json block
- `_detect_sections()` — find Section A / Section B in a model answer
- `_count_bullets()` — count bullet points in Section B
- `score_debrief_answer()` — apply rubric to model output
- `_load_rubric_labels()` — criterion names from `memory/debrief-rubric.md`

## CLI
```bash
python -m smartrim.eval_models --run run-006 --models ollama:gemma4-e2b-rimworld ollama:qwen3-rimworld
python -m smartrim.eval_models --run run-006 --models ollama:a ollama:b --temperature 0.3 --no-reuse
```
`--models` takes `provider:model` pairs; there is no `--bundle` flag (the bundle is
located with `debrief_llm.find_bundle(run_id)`).

## Notes
- 465 lines
- Responses are cached per run: `runtime/<run>/debriefs/<run>.<provider>.<model>.response.md`
- `--no-reuse` re-runs a model even when its response file exists
- Outputs a markdown comparison table