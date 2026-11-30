# Run protocol

Every comparable run follows this protocol. A run that breaks it is recorded as a different run, not as a member of the comparison set.

## Fixed settings

| Setting | Value | Why |
| --- | --- | --- |
| Scenario | Crashlanded | Same starting team size as Sessions 1–3 |
| Storyteller | Cassandra Classic | Baseline (wiki: AI_Storytellers) |
| Difficulty | Adventure story | Baseline (wiki threat scale 60%, research speed 100%) |
| Reload mode | Reload anytime (required by the game setup), but **no reloading during a run** | Keeps save-scumming out of the comparison |
| Run length | The 1st day is Day 1; 10 full days complete after it. Ends when `daysPassed` reaches 11 (`RUN_DAYS=11`) | Fixed length for comparison |
| Ideoligion | Fluid, generated defaults, no edits | Keeps setup time equal |
| Tile | Flat temperate forest, record the tile id in the session log | Same biome for every run |
| Starting team | Pick by rule: no incapable of Violent or Caring among the three fighters/doctors; record the names | Avoids team quality as a hidden variable |

Day counting: the run starts on the 1st day (`daysPassed` = 0). Ten full days must complete after it, so the run ends when the monitor's normalized SmartRim mod state reaches `daysPassed` 11. The monitor enforces this (`src/smartrim/monitor.py`, `run_length_reached`, `RUN_DAYS` in `src/smartrim/config.py`).

## Start

1. Start RimWorld with the SmartRim mod enabled and confirm its JSON-RPC API is reachable at `http://localhost:8788/`.
2. Start the run's monitor with a fresh run id. Evaluation runs alternate adviser on, then off.

   ```powershell
   smartrim monitor start                 # adviser on: pauses and logs advice
   smartrim monitor start --observe-only        # adviser off: snapshots only, no pause, no advice
   ```

   Leave `RUN_ID` unset. The monitor allocates the next `run-NNN-adv` or
   `run-NNN-obs` id and publishes it in `runtime/control/active.json`.

   Optional third mode — reflex actor (Layer 2, opt-in): set `REFLEX_KILL=0` in `.env` before starting
   the monitor. Reflex actions then run after urgent-alert detection, guarded by the strict safety order
   (REFLEX_KILL → REFLEX_PAUSE one in-game day → OS-backed REFLEX_LOCK → 60s human-action window →
   registry policy → preconditions → dry-run → say intent → execute → `runtime/<run>/actions.jsonl` audit).
   Live writes require both `REFLEX_KILL=0` and `REFLEX_DRY_RUN=0`; counselor direct control uses the same gates.
   Reflex actions do
   not increment `auto_pauses` and do not write `advice_log` records; they are tracked separately.
   Reflex runs record `arm: "reflex"` on the run-end marker for evaluation comparison against `on`/`off`.
   Manage the pause with `python -m smartrim.cli reflex pause|resume|status`.
3. Create the colony with the fixed settings above. Record the tile id and team names in `memory/session-logs/<run-id>.md` (create the directory if it does not exist yet — no run has needed one so far).
4. Confirm the monitor log shows `Reflex monitor started` with the run id.

## During the run

- Advance time with SmartRim mod time controls or real-time waits. Never bare-unpause at speed.
- Record every decision you make in-game through the SmartRim mod UI (the human can see it).
- The monitor auto-pauses on urgent alerts. When it pauses, log the response in the advice log (`python -m smartrim.advice_log update <id> <status> <note>`).
- No reloading, no restarting the colony, no manual save-scumming. If the run is broken, end it and start a new run id.

## End

1. The monitor pauses the game at 10 days, writes the final snapshot, and writes `runtime/<run-id>/end.json`. Confirm the marker exists. If the run was abandoned mid-run instead, it is closed as **inconclusive** (`python -m smartrim.runmarker close <id>` or automatically at the next monitor start) and excluded from `evaluate compare` by default — it does not count as a comparison datapoint.
2. Update the advice log outcomes for any open records.
3. **Record event causes.** The bundle can see symptoms but not causes. Tag the incidents before generating it:
   - `python -m smartrim.advice_log cause-match <run-id> fire "raider arson"` (one tag covers the whole burst)
   - `python -m smartrim.advice_log cause <advice-id> "quest target downed before extraction"`
   Ask the player what happened whenever the cause is not obvious from the game text.
4. Write the session log (`memory/session-logs/<run-id>.md`): setup, timeline by day, decisions, outcome, and what surprised you.
5. Generate the debrief bundle: `python -m smartrim.debrief_bundle <run-id>`. Check that the quest context (section 2) and any recorded causes appear; if a quest was involved and the game did not report it, add it to `runtime/<run-id>/meta.json` under `quests`.
6. Paste the bundle into the chosen model, record the answer in the response file, and score it with `memory/debrief-rubric.md`. Ask the player for corrections before finalising the score.
7. Commit the session log and the run-end marker (snapshots and debriefs stay gitignored).
8. End the session. Do not continue the colony past day 10.

## What is compared across runs

- Days survived within the 10-day window (all runs should reach 10 unless they end early).
- Colonists alive at day 10, lowest mood reached, and whether any downed or mental break happened.
- Days until the first low-food and first medicine alerts.
- Number of urgent alerts and auto-pauses, and how many advice records were marked helped or failed.

Every end.json carries a `protocol` fingerprint (storyteller, difficulty, run_days as the
game reports them). `evaluate summarize` / `compare` exclude runs without a definitive
ending (`manual_close` / `monitor_abort`) **and** definitive runs whose fingerprint violates
the protocol, printing what was excluded; `--include-inconclusive` / `--include-any-protocol`
opt back in. Runs with no protocol fingerprint (pre-2026-11 markers) are treated as
mismatches — markers written by the current monitor are always stamped.

These are the only metrics defined so far. The evaluation harness that consumes them is `src/smartrim/evaluate.py` (`python -m smartrim.evaluate compare|summarize`).

## Decisions

- Run length: 10 full days after the 1st day (ends at `daysPassed` 11). Confirmed.
- Reloads: none during a run (no-reload rule). Confirmed. The game still requires a reload-mode choice at setup; that choice is recorded as "anytime" but is not used.
