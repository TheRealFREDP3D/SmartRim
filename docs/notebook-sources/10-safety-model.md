# SmartRim — The Safety Model

## The posture

An agent that can ruin a run is not an agent you can evaluate. So every layer
that can act — reflex, planner, CLI, tool-maker — passes the same four gates, in
the same order, with no bypass for "just a proposal" or "just a dry run".

## The four gates

| Gate | Env | Default | Effect |
|---|---|---|---|
| **Kill switch** | `REFLEX_KILL` | `1` (off) | Nothing executes. Every action is recorded as refused (`skipped_reason: kill_switch`). |
| **Dry-run** | `REFLEX_DRY_RUN` | `1` | Writes become recorded *intents*; no tool call is sent, no recipe step executes. |
| **Human-action window** | — | 60s | A recorded human action (`order_pawn`, `build`, `designate` via CLI) defers all sidecar actions. |
| **Policy overlay** | `memory/capability_policy.yaml` | per tool | `read` always allowed; `allow` may execute; `dry-run` intent only; `forbid` refused. |

The kill switch and the dry-run flag are resolved at startup and logged
verbatim:

```
Reflex resolved from env: REFLEX_KILL=1 REFLEX_DRY_RUN=1 REFLEX_PAUSE=1
```

That log line exists because `python-dotenv` never overrides a variable already
set in the shell — a stale `$env:REFLEX_KILL=1` from an earlier session silently
beats `.env`, and this is how you catch it.

## The audit log

`runtime/<run>/actions.jsonl` is append-only and records **every** attempt,
including refusals:

```json
{"actor": "planner", "task_id": "47c83d5cdaf5", "action": "ensure-beds",
 "kind": "recipe", "policy": "allow", "dry_run": true, "executed": false,
 "skipped_reason": "dry_run",
 "detail": "8 beds for 3 unassigned colonists (assign manually)"}
```

`skipped_reason` is one of `policy_forbidden`, `human_window`, `kill_switch`,
`dry_run`, `policy_dry_run`, or absent when the action actually ran. A run's
`actions.jsonl` is therefore a complete account of what the sidecar did, what it
wanted to do, and what stopped it.

## The LLM boundary

**The LLM never generates executing code.** There is no `eval`, no generated
Python, no dynamic import. What the model can do:

- choose a capability (recipe id) from a vocabulary the registry built;
- fill arguments that are then schema-validated;
- propose a *new* recipe, which is parsed by the same parser as a shipped recipe,
  validated against the live catalog, forced to `policy: dry-run`, parked in
  `pending/`, and inert until a human promotes it.

What the model cannot do:

- name a tool that is not in the catalog (unknown actions are dropped);
- pass an out-of-enum literal (rejected at validation, because the server
  silently ignores it — see the registry document);
- make a capability live (that needs `cli capability promote --allow` **and** a
  policy flip in a committed file);
- write to the board, the advice log or the audit log (the monitor and the
  domain modules are the only writers).

## v0.5.0 learning boundary

Human fact-checks (Yes/No/Not sure/Later) are evidence captured during play. They must **not** directly mutate durable lesson confidence or promote lessons live. Lesson synthesis happens at debrief/bundle analysis; promotion remains human-gated. This prevents noisy real-time attribution from poisoning memory.

## The second layer inside the SmartRim mod

The SmartRim mod applies its own bearer-token authorization, counselor-mode checks,
main-thread dispatch, and full-auto soft limits. The Python safety model reduces
how often those gates are hit; it does not replace them.

## Failure handling

- A background worker's exception is logged and swallowed; the loop continues.
- A planner turn with no LLM degrades to the deterministic gap ranker.
- A registry with no server and no cache degrades to an empty registry, which
  callers treat as "no opinion" rather than failure.
- Five consecutive unreachable polls raise a system alert in the run directory.
- `expire_stale` sweeps undecidable advice and tasks so stale data cannot
  silently inflate the next debrief.

## What is deliberately *not* gated

Display. Saying the plan, the situation or an urgent alert to the player runs in
every mode including observe-only, because watching what the sidecar is thinking
is the point of the observation arm.
