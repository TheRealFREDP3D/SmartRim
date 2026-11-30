# reflex_preconditions.py — Precondition Predicates

Pure functions `(game_state) -> bool` for reflex action guards. Testable without a
live SmartRim mod.
`game_state` is the dict returned by `counselor.game_state()` (or a snapshot-derived
equivalent), so every lookup is tolerant of missing keys.

## Exported
```python
__all__ = ["PRECONDITIONS", "has_downed_colonist", "has_fire_alert", "has_food_alert",
          "has_raid_alert", "has_research_idle_alert", "has_shooter_above_5",
          "has_unassigned_colonist", "has_wounded_colonist", "none_drafted"]
```

## Predicates

| Name | Description |
|------|-------------|
| `has_raid_alert` | Raid/enemy/attack/hostile keyword in any alert label or message |
| `has_fire_alert` | Fire keyword in any alert label or message |
| `has_unassigned_colonist` | Idle colonist alert (`category == "idle_colonist"` or "idle" in the text), or a colonist with no bed |
| `has_shooter_above_5` | At least one non-downed, non-sleeping/resting colonist with health > 0 whose `topSkills` reports `Shooting` above 5 |
| `none_drafted` | No colonist currently drafted |
| `has_wounded_colonist` | Any non-downed colonist with `health` below 100 |
| `has_downed_colonist` | Any colonist currently downed |
| `has_food_alert` | Food shortage phrases ("food stock low", "starving", "starvation", "malnutrition", "no food", "food shortage") in any alert |
| `has_research_idle_alert` | The game reports no research project selected |
| `has_no_beds` | No bed building on the map |
| `has_no_walls` | No wall/sandbag segment on the map |
| `has_no_stockpile` | No stockpile zone on the map |
| `has_no_power` | No power grid/battery on the map — reads the `nets` key of the `list_power_grids` payload, accepting either a count or a list (via `situation.power_has_nets`) |

## Registry
```python
PRECONDITIONS = {
    "has_raid_alert": has_raid_alert,
    "has_fire_alert": has_fire_alert,
    "has_unassigned_colonist": has_unassigned_colonist,
    "has_shooter_above_5": has_shooter_above_5,
    "none_drafted": none_drafted,
    "has_wounded_colonist": has_wounded_colonist,
    "has_downed_colonist": has_downed_colonist,
    "has_food_alert": has_food_alert,
    "has_research_idle_alert": has_research_idle_alert,
    "has_no_beds": has_no_beds,
    "has_no_walls": has_no_walls,
    "has_no_stockpile": has_no_stockpile,
    "has_no_power": has_no_power,
}
```

The four `has_no_*` predicates mirror `situation.INFRA_GAPS`, so the reflex synth
alerts and the planner board can never disagree about what is missing.

## Helpers (private)
- `_alerts(game_state)` → list of alerts
- `_colonists(game_state)` → list of colonists
- `_alert_text(alert)` → combined label+message lowercase

## Notes
- 182 lines
- `has_shooter_above_5` reads the name, not a headcount: it used to require five
  combat-ready colonists, which made the raid reflex impossible for a normal early
  colony
