"""Baseline work priorities, chosen from each colonist's own skills.

Crashlanded assigns *random* work priorities at creation, and the colony runs in
schedule mode (``Anything`` for the working hours), so a pawn whose Construction
priority is 0 never touches a blueprint. That is the "colonists idle while
construction is not finished" state, and it is not something a colonist can
discover on their own - the sidecar has to set it.
"""

from smartrim import counselor

# The work every colony needs, whatever the pawn is good at. Construction first:
# nothing else gets built, grown or cooked without it.
ALWAYS = (
    ("Construction", 3),
    ("Growing", 3),
    ("Cooking", 3),
    ("Research", 3),
    ("Hauling", 3),
    ("Cleaning", 3),
    ("Flick", 4),
)

# Skill-gated: give the pawn the job they are actually competent at (a doctor
# with Medicine 1 is worse than a doctor with Medicine 8).
BY_SKILL = (
    ("Mining", "Mining", 2, 4),
    ("Smithing", "Crafting", 3, 4),
    ("Crafting", "Crafting", 3, 4),
    ("Tailoring", "Crafting", 3, 4),
    ("PlantCutting", "Plants", 3, 4),
    ("Hunting", "Shooting", 3, 6),
    ("Childcare", "Social", 2, 4),
    ("Warden", "Social", 2, 4),
    ("Doctor", "Medicine", 1, 4),
    ("Art", "Artistic", 4, 4),
)

# The safety net: these are never worth leaving to chance.
SAFETY = (
    ("Firefighter", 1),
    ("Patient", 2),
)


def pawn_skills(pawn_id) -> dict:
    """A pawn's skills as ``{skillName: level}``, from get_pawn's bio tab."""
    payload = counselor._call("get_pawn", {"id": str(pawn_id), "tab": "bio"})
    skills = {}
    if not isinstance(payload, dict):
        return skills
    for row in payload.get("skills") or []:
        if not isinstance(row, dict) or not row.get("skill"):
            continue
        try:
            skills[str(row["skill"])] = int(row.get("level") or 0)
        except (TypeError, ValueError):
            continue
    return skills


def commands_for(colonist) -> list[tuple[str, str, int]]:
    """The ``(colonist, workType, priority)`` triples one pawn should get."""
    if not isinstance(colonist, dict) or not colonist.get("id"):
        return []
    skills = pawn_skills(colonist["id"])
    name = str(colonist.get("name") or colonist["id"])
    pairs = list(ALWAYS) + list(SAFETY)
    for work_type, skill_name, priority, floor in BY_SKILL:
        if skills.get(skill_name, 0) >= floor:
            pairs.append((work_type, priority))
    out, seen = [], set()
    for work_type, priority in pairs:
        if work_type in seen:
            continue
        seen.add(work_type)
        out.append((name, work_type, priority))
    return out


def ensure_work_types(colonists=None) -> tuple[bool, str, int]:
    """Set the baseline for every colonist. Returns ``(ok, detail, set)``."""
    if colonists is None:
        colonists = counselor._call("list_colonists").get("colonists") or []
    colonists = [c for c in (colonists or []) if isinstance(c, dict) and c.get("id")]
    commands = []
    for colonist in colonists:
        commands.extend(commands_for(colonist))
    if not commands:
        return False, "no colonists to assign work types to", 0
    done, failures = 0, []
    for name, work_type, priority in commands:
        result = counselor._call("set_work_priority", {"name": name,
                                                      "workType": work_type,
                                                      "priority": priority})
        if isinstance(result, dict) and not (
            result.get("error")
            or result.get("ok") is False
            or result.get("success") is False
            or result.get("dry_run")
            or result.get("blocked")
        ):
            done += 1
            continue
        # A WorkTypeDef the server does not know is a vocabulary problem, not a
        # pawn problem: it must not fail the whole assignment.
        failures.append(f"{name}/{work_type}")
    detail = f"{done} work priorities set for {len(colonists)} colonists"
    if failures:
        detail += "; refused: " + ", ".join(failures[:3])
        return bool(done), detail, done
    return True, detail, done
