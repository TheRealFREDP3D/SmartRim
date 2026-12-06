# Lessons Learned (generated from lessons.jsonl)

Role: human-readable documentation of the lessons in memory/lessons.jsonl
(the source of truth). No runtime code reads this file - the monitor,
counselor, dashboard and TUI load lessons.jsonl / lessons.sqlite directly.
It is regenerated from lessons.jsonl; do not edit it by hand.

To regenerate, edit memory/lessons.jsonl, then run:
  python -m smartrim.situation render > memory/lessons-learned.md

## Active lessons

### L-0001 When food runs low, establish renewable production and verify food access

- Confidence: 0.3 | applied 0 | helped 0 | failed 0
- Trigger: phases=['early_survival', 'stabilization'] threats=['low_food'] resources=['food_under_5_days', 'food_under_2_days']
- Scope: difficulty=any; storyteller=any; biome=any
- Recommendation: When food alerts appear, assign explicit responsibility for feasible renewable food production and cooking, supplemented by available hunting or foraging. Protect scarce materials for food production, essential sleeping arrangements, and timely basic defenses before discretionary construction. If Starvation or No acceptable food fires while stock remains, check food accessibility, restrictions, and reachability instead of assuming there is no food.
- Rationale: Both runs show declining reserves and food-access anomalies, but neither supports a simple meals-only depletion narrative. Alert disappearance does not prove production was built, and other food appeared in both runs. The evidence supports early production, material budgeting, and access checks rather than a rigid staffing or build order.
- Source: Day 2, 2nd of Aprimay, Day 4, 4th of Aprimay, Day 6, 6th of Aprimay, Day 7, 7th of Aprimay, Day 8, 8th of Aprimay, Day 10, 10th of Aprimay, Day 11, 11th of Aprimay, Day 12, 12th of Aprimay, 5th of Aprimay, 5500, 6th of Aprimay, 5500, 7th of Aprimay, 5500, 8th of Aprimay, 5500, 9th of Aprimay, 5500, 10th of Aprimay, 5500, 11th of Aprimay, 5500, 12th of Aprimay, 5500, adv-20261128-220500-ba6431, adv-20261128-231429-b94784, adv-20261128-232854-8fc128, wiki:Food, wiki:Base
- Tags:

### L-0002 Provide recreation variety early as a mood buffer

- Confidence: 0.3 | applied 0 | helped 0 | failed 0
- Trigger: phases=['early_survival', 'stabilization', 'crisis'] threats=['mood_break_risk'] resources=['any']
- Scope: difficulty=any; storyteller=any; biome=any
- Recommendation: Provide at least two different recreation types when feasible and address Need recreation variety early. When mood later deteriorates, check food, health, combat, and other thoughts instead of attributing the decline to recreation alone.
- Rationale: Recreation variety is a useful mood buffer, but this run did not demonstrate a one-recreation-type failure: the alert cleared early and the activity record is sparse. The later crisis has multiple possible causes.
- Source: Day 1, 1st of Aprimay, Day 2, 2nd of Aprimay, Day 3, 3rd of Aprimay, Day 10, 10th of Aprimay, Day 11, 11th of Aprimay, wiki:Recreation
- Tags:

### L-0003 Address basic defenses during early survival rather than waiting for combat

- Confidence: 0.3 | applied 0 | helped 0 | failed 0
- Trigger: phases=['early_survival', 'stabilization', 'raid_prep', 'crisis'] threats=['danger_high', 'raid_incoming'] resources=['any']
- Scope: difficulty=any; storyteller=any; biome=any
- Recommendation: During early survival or raid preparation, address Need defenses with feasible basic cover or sandbag positions and verify their placement before combat. Treat an alert's disappearance as a prompt to inspect the actual defenses, not as proof that construction occurred.
- Rationale: The alert was not shown to persist until the combat incident, and the incident is not explicitly identified as a raid in this run's advice log. The record supports timely defense checks, not a claim that six days of ignored defenses caused the injury.
- Source: Day 4, 4th of Aprimay, Day 7, 7th of Aprimay, Day 8, 8th of Aprimay, Day 10, 10th of Aprimay, wiki:Cover, wiki:Sandbags
- Tags:

### L-0005 Triage severe food and mood crises before discretionary work

- Confidence: 0.3 | applied 0 | helped 0 | failed 0
- Trigger: phases=['crisis'] threats=['low_food', 'mood_break_risk'] resources=['food_under_2_days']
- Scope: difficulty=any; storyteller=any; biome=any
- Recommendation: When severe food and mood alerts coincide, pause discretionary construction and cleaning while preserving cooking, food hauling, medical tending, and necessary combat response. Assign capable pawns to available food acquisition, check food accessibility, and provide recreation to endangered moods once immediate safety and treatment needs are covered.
- Rationale: Acute triage is warranted by the overlapping food and mood emergencies, but the run does not justify suspending every productive job or assigning every pawn to food regardless of available work. Job snapshots are observations, not proof of priority settings or player intent.
- Source: Day 9, 9th of Aprimay, Day 10, 10th of Aprimay, Day 11, 11th of Aprimay, Day 12, 12th of Aprimay, wiki:Food, wiki:Recreation
- Tags:

### L-0007 When medicine runs low, verify production feasibility and external supplies

- Confidence: 0.3 | applied 0 | helped 0 | failed 0
- Trigger: phases=['early_survival', 'stabilization'] threats=['medical_untreated'] resources=['no_medicine', 'medicine_under_5']
- Scope: difficulty=any; storyteller=any; biome=any
- Recommendation: Check research, drug-lab, and input availability before relying on Medicine production. Until a feasible path exists, use trade or other external sources and preserve available herbal medicine. Investigate unexplained inventory swings rather than assuming consumption.
- Rationale: The run shows no recorded path to industrial-medicine production, but it does not show harm from the stockouts. The repeated 0-to-19 increases also mean the stock was not simply fixed or being consumed; its source is unexplained.
- Source: 3rd of Aprimay, 5500, 5th of Aprimay, 5500, 6th of Aprimay, 5500, 10th of Aprimay, 5500, 11th of Aprimay, 5500, 12th of Aprimay, 5500, adv-20261128-204401-d38f41, adv-20261128-220500-ba6431, adv-20261128-231429-b94784, adv-20261128-232854-8fc128, wiki:Medicine
- Tags:

### L-0008 Resolve Combatant unarmed at colony start and whenever it returns

- Confidence: 0.3 | applied 0 | helped 0 | failed 0
- Trigger: phases=['any'] threats=['combatant_unarmed'] resources=['any']
- Scope: difficulty=any; storyteller=any; biome=any
- Recommendation: Review and equip every combatant whenever Combatant unarmed appears, using available weapons, and re-check after fights or new arrivals. Do not treat the alert's disappearance alone as proof of weapon equipment or defensive readiness.
- Rationale: The alert provides a direct equipment-readiness signal. Run-068's injury-free raid snapshots and run-079's cleared alert are useful observations, but neither verifies armament or proves that preparation caused the outcome.
- Source: 5th of Aprimay, 5500, 7th of Aprimay, 5500, 10th of Aprimay, 5500, adv-20261128-203914-ca12ba, adv-20261128-205458-c3ced2, adv-20261128-211512-dfcf21, adv-20261128-220856-7b6b5f, 1st of Aprimay, 5500, 2nd of Aprimay, 5500, adv-20261205-152727-f4015f, adv-20261205-153153-fdf68c
- Tags:

### L-0009 Resolve Need colonist beds promptly

- Confidence: 0.3 | applied 0 | helped 0 | failed 0
- Trigger: phases=['early_survival'] threats=['mood_break_risk'] resources=['any']
- Scope: difficulty=any; storyteller=any; biome=any
- Recommendation: Provide suitable sleeping arrangements as research and materials permit, and assign each colonist a bed. Treat Need colonist beds as an early-survival checklist item rather than evidence that a mood failure has already occurred.
- Rationale: The Day 1 alert identifies an unresolved sleeping need, and the wiki verifies a -4 ground-sleeping thought. The alert had cleared by Day 2 and no mood failure was observed, so this is preparedness guidance rather than a demonstrated failure.
- Source: 1st of Aprimay, 5500, 2nd of Aprimay, 5500, adv-20261205-152727-f4015f, adv-20261205-153153-fdf68c, wiki:Bed
- Tags:

## Retired lessons

### L-0004 In a woodless desert start, follow a survival build order before expansion spending

- Confidence: 0.3 | applied 0 | helped 0 | failed 0
- Trigger: phases=['early_survival', 'stabilization', 'expansion'] threats=['low_food'] resources=['low_steel', 'food_under_5_days']
- Scope: difficulty=any; storyteller=Cassandra Classic; biome=Desert
- Recommendation: Superseded by L-0001; its supported material-budget guidance was merged there.
- Rationale: The expansion and battery-spending diagnosis was not supported by the run record. Food-first material budgeting was merged into L-0001; the original evidence remains for provenance.
- Source: Day 1, 1st of Aprimay, Day 4, 4th of Aprimay, Day 8, 8th of Aprimay, Day 10, 10th of Aprimay
- Tags: superseded-by-L-0001, unsupported-diagnosis

### L-0006 Starting food reserve was the only supply for the whole run; start crops and cooking before it runs down

- Confidence: 0.3 | applied 0 | helped 0 | failed 0
- Trigger: phases=['early_survival', 'stabilization'] threats=['low_food'] resources=['food_under_5_days', 'food_under_2_days']
- Scope: difficulty=any; storyteller=any; biome=any
- Recommendation: Superseded by L-0001; use that lesson instead.
- Rationale: Duplicate of L-0001. Its evidence was merged into the canonical lesson and is retained here only for provenance.
- Source: 10th of Aprimay, 5500, 11th of Aprimay, 5500, 12th of Aprimay, 5500, adv-20261128-220500-ba6431, adv-20261128-231429-b94784, adv-20261128-232854-8fc128, wiki:Food
- Tags: duplicate, superseded-by-L-0001

### L-0010 Resolve unarmed combatant status before the first threat

- Confidence: 0.55 | applied 0 | helped 0 | failed 0
- Trigger: phases=['early_survival', 'raid_prep'] threats=['combatant_unarmed', 'raid_incoming', 'predator_near_worker'] resources=['low_steel']
- Scope: difficulty=any; storyteller=any; biome=any
- Recommendation: Superseded by L-0008; use that lesson for Combatant unarmed readiness.
- Rationale: Duplicate of L-0008 after the equipment-readiness evidence was merged. Static cover advice remains separately in L-0003; the original run-079 evidence is retained for provenance.
- Source: 1st of Aprimay, 5500, adv-20261205-152727-f4015f, adv-20261205-153153-fdf68c
- Tags: duplicate, superseded-by-L-0008
