# ab_debrief.py — A/B Debrief Harness

Run same debrief bundle against two models for comparison.

## Function

```python
def main():
    # Parse --run <run-id> --models <A B> [--temperature]
    # Locate the bundle with debrief_llm.find_bundle(run)
    # Run debrief_llm.analyze_debrief for both models
    # Write each response to debriefs/<run>.<model>.response.md
```

## Usage

```bash
python -m smartrim.ab_debrief --run run-006-obs-cassandra --models gemma4-e2b-rimworld qwen3-rimworld
python -m smartrim.ab_debrief --run run-006 --models a b --temperature 0.3
```

There is no positional bundle-path form: `--run` and `--models` (exactly two) are
both required.

## Output

- Both model analyses written to `runtime/<run>/debriefs/<run>.<model>.response.md`
- Raw model output is written as-is when the analysis dict carries a `raw` key
- Manual comparison aid

## Notes

- 49 lines (thin wrapper)
- Uses `debrief_llm.analyze_debrief()`
- Quick A/B testing for model selection
