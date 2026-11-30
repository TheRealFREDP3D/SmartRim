"""Precondition predicates for reflex actions.

Each predicate is a pure function ``(game_state) -> bool``. game_state is the
dict returned by ``counselor.game_state()`` (or a snapshot-derived equivalent),
so predicates are testable without the SmartRim mod. All lookups are tolerant of
missing keys.
"""

__all__ = [
    "PRECONDITIONS",
    "has_downed_colonist",
    "has_fire_alert",
    "has_food_alert",
    "has_raid_alert",
    "has_research_idle_alert",
    "has_shooter_above_5",
    "has_unassigned_colonist",
    "has_wounded_colonist",
    "none_drafted",
]

_ALERT_KEYS = ("label", "message")


def _alerts(game_state):
    return game_state.get("alerts") or [] if isinstance(game_state, dict) else []


def _colonists(game_state):
    return game_state.get("colonists") or [] if isinstance(game_state, dict) else []


def _alert_text(alert):
    if not isinstance(alert, dict):
        return ""
    return " ".join(str(alert.get(k) or "") for k in _ALERT_KEYS).lower()


def has_raid_alert(game_state) -> bool:
    """Raid/enemy/attack keyword in any alert label or message."""
    text = " ".join(_alert_text(a) for a in _alerts(game_state))
    return any(kw in text for kw in ("raid", "enem", "attack", "hostile"))


def has_fire_alert(game_state) -> bool:
    """Fire keyword in any alert label or message."""
    text = " ".join(_alert_text(a) for a in _alerts(game_state))
    return "fire" in text


def has_unassigned_colonist(game_state) -> bool:
    """Idle colonist alert, or a colonist with no assigned bed."""
    for a in _alerts(game_state):
        if not isinstance(a, dict):
            # Every sibling routes through _alert_text; a bare .get() here
            # raised AttributeError out of evaluate() and skipped every
            # remaining action for that poll.
            continue
        if a.get("category") == "idle_colonist" or "idle" in _alert_text(a):
            return True
    for c in _colonists(game_state):
        if isinstance(c, dict) and not c.get("bed_id") and not c.get("bed"):
            return True
    return False


def has_shooter_above_5(game_state) -> bool:
    """At least one combat-ready colonist with Shooting skill above 5.

    The previous version required five combat-ready colonists, which made the
    raid reflex impossible for a normal early colony. The name and the intent
    are about a competent shooter, not a headcount.
    """
    import re

    for c in _colonists(game_state):
        if not isinstance(c, dict):
            continue
        if c.get("downed"):
            continue
        job = str(c.get("job", "")).lower()
        if "sleep" in job or "rest" in job:
            continue
        health = c.get("health")
        if health is not None and health <= 0:
            continue
        for skill in c.get("topSkills") or []:
            match = re.search(r"Shooting\s+(\d+)", str(skill))
            if match and int(match.group(1)) > 5:
                return True
    return False


def none_drafted(game_state) -> bool:
    """No colonist is currently drafted."""
    for c in _colonists(game_state):
        if isinstance(c, dict) and c.get("drafted") is True:
            return False
    return True


def has_wounded_colonist(game_state) -> bool:
    """Any colonist injured (health below 100) and not already downed."""
    for c in _colonists(game_state):
        if not isinstance(c, dict):
            continue
        if c.get("downed"):
            continue
        health = c.get("health")
        if health is not None and health < 100:
            return True
    return False


def has_downed_colonist(game_state) -> bool:
    """Any colonist currently downed."""
    return any(
        isinstance(c, dict) and c.get("downed")
        for c in _colonists(game_state)
    )


def has_food_alert(game_state) -> bool:
    """Food shortage mentioned in any alert label or message."""
    text = " ".join(_alert_text(a) for a in _alerts(game_state))
    return any(kw in text for kw in (
        "food stock low", "starving", "starvation", "malnutrition",
        "no food", "food shortage",
    ))


def has_research_idle_alert(game_state) -> bool:
    """The game reports that no research project is selected."""
    text = " ".join(_alert_text(a) for a in _alerts(game_state))
    return "research project" in text or "no research" in text


def has_unarmed_combatant(game_state) -> bool:
    """The game's "Combatant unarmed" alert is on screen.

    We cannot see a pawn's equipped weapon in ``list_colonists`` (no gear
    field), so the alert itself is the evidence: RimWorld only raises it while
    a colonist who *can* fight has no weapon. The executor then looks up the
    real weapon/pawn ids before it writes.
    """
    text = " ".join(_alert_text(a) for a in _alerts(game_state))
    return "unarmed" in text


def has_no_beds(game_state) -> bool:
    """No bed building exists on the map yet (early colony)."""
    from smartrim.situation import section_readable

    if isinstance(game_state, dict) and not section_readable(game_state, "beds"):
        return False        # the read failed; an absence cannot be asserted
    beds = (game_state.get("beds") or []) if isinstance(game_state, dict) else []
    return not beds


def has_no_walls(game_state) -> bool:
    """No wall/sandbag segment exists on the map yet."""
    from smartrim.situation import section_readable

    if isinstance(game_state, dict) and not section_readable(game_state, "walls"):
        return False
    walls = (game_state.get("walls") or []) if isinstance(game_state, dict) else []
    return not walls


def has_no_stockpile(game_state) -> bool:
    """No stockpile zone exists on the map yet."""
    from smartrim.situation import section_readable

    if isinstance(game_state, dict) and not section_readable(game_state, "zones"):
        return False
    zones = (game_state.get("zones") or []) if isinstance(game_state, dict) else []
    return not any(
        isinstance(z, dict) and z.get("kind") == "stockpile" for z in zones
    )


def has_no_power(game_state) -> bool:
    """No power grid/battery exists on the map yet."""
    # list_power_grids answers with "nets"; situation.power_has_nets owns the
    # shape question so the reflex and the planner can never disagree about it.
    from smartrim.situation import power_has_nets, section_readable

    power = game_state.get("power") if isinstance(game_state, dict) else None
    if isinstance(game_state, dict) and not section_readable(game_state, "power"):
        return False
    return not power_has_nets(power)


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
    "has_unarmed_combatant": has_unarmed_combatant,
}
