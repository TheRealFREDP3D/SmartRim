# SmartRim Memory (v0.5.0 reset)

This directory holds durable knowledge and capability artifacts. The learning/memory loop is being rebuilt around verified evidence.

## Principles

- **Play captures facts.** Advice candidates, player decisions, active tasks, resolution detections, ratings, and snapshot diffs are recorded as evidence.
- **Debrief writes lessons.** Lessons are synthesized from run evidence during debrief/bundle analysis, not from single live guesses.
- **Promotion activates memory.** Candidate lessons remain reviewable until promoted into `lessons.jsonl`.

## Active paths

| Path | Role | Git |
|---|---|---|
| `lessons.jsonl` | Durable lesson store (source of truth). **Currently empty** after v0.5.0 reset. | tracked |
| `wiki/*.md` | Cleaned reference knowledge for the LLM. | tracked |
| `wiki/raw/` | Raw wiki scrapes; derived cache. | ignored |
| `capability_policy.yaml` | Capability policy overlay. | tracked |
| `capabilities/` | Recipes, reflex config, pending/rejected proposals. | tracked |
| `blueprints/` | Blueprint artifacts. | tracked |
| `archive/pre-v0.5.0-2026-11-27/` | Archived pre-reset memory/lessons/docs. | tracked/mixed |

## Derived / ignored

- `lessons.sqlite` — derived FTS5 index; rebuild when needed.
- `lessons.jsonl.lock` — cross-process lock.
- `lessons-learned.md` — rendered view; regenerate from lessons.

## Reset note

Pre-v0.5.0 memory was archived on 2026-11-27 to `memory/archive/pre-v0.5.0-2026-11-27/` (84 lessons: 53 active, 27 needs_review, 4 retired, plus legacy docs/artifacts). The reset is intentional: the new system will learn from verified in-game fact-check evidence captured during play and synthesized at debrief.

See `ROADMAP_TO_v0.5.0.md` for the learning/memory roadmap.