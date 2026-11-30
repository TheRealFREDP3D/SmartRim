"""Task board: the planner's durable, deduped, auto-resolving work queue.

The board is the planner's memory between polls. It is deliberately boring:

* **Dedupe** is by a stable key — category + a hash of the normalized evidence —
  so the same gap proposed twice is one task, and a task survives restarts.
* **Auto-resolve** closes a gap task when its evidence disappears (beds exist ->
  the no-beds task resolves), instead of letting finished work pile up.
* **Expiry** mirrors ``advice_log.expire_stale``: an undecided task stops
  polluting the board after a few in-game or wall-clock days.
* **The board is data**: ``runtime/<run>/tasks.json``, written atomically, never
  under the unallocated-run sentinel.

``Task.action`` is a registry tool name or a recipe id — the same vocabulary the
reflex layer and the planner dispatch through. There is no parallel action list.

The LLM only ever *proposes*; the monitor applies proposals on the next poll, so
there is exactly one writer to ``tasks.json``.
"""

import contextlib
import hashlib
import json
import os
import re
from dataclasses import asdict, dataclass, field
from datetime import datetime

from smartrim import action_controls, advice_log, config, situation
from smartrim.file_lock import exclusive_lock

BOARD_FILE = "tasks.json"

STATUS_OPEN = "open"
STATUS_RESOLVED = "resolved"
STATUS_EXPIRED = "expired"
STATUSES = (STATUS_OPEN, STATUS_RESOLVED, STATUS_EXPIRED)

TIER_ORDER = {"urgent": 0, "high": 1, "normal": 2, "low": 3}
TIERS = tuple(TIER_ORDER)

CATEGORIES = ("defense", "food", "housing", "health", "mood", "infrastructure",
              "research", "economy", "other")

# How many attempts a task may accumulate before it is closed as expired: a
# task that keeps failing is a task the sidecar cannot do, not one to repeat.
RETRY_CAP = int(os.getenv("TASK_RETRY_CAP", "3"))
# Ceiling on open tasks, so a chatty planner cannot grow the board without bound.
MAX_OPEN_TASKS = int(os.getenv("TASK_MAX_OPEN", "24"))
# How many tasks one reflect turn may propose.
MAX_PROPOSALS = int(os.getenv("TASK_MAX_PROPOSALS", "6"))
# Dispatches (reads are free) a planner turn may spend.
DISPATCH_BUDGET = int(os.getenv("PLANNER_DISPATCH_BUDGET", "8"))
# The reflex layer's cooldown (reflex_actor.ATTEMPT_COOLDOWN_SECONDS, 600s by
# default): the window in which a planner dispatch of the same action would be
# a repeat of work the reflex already did.
REFLEX_COOLDOWN_SECONDS = int(os.getenv("REFLEX_COOLDOWN_SECONDS", "600"))
# Ledger of reflex-layer attempts (the same file reflex_actor writes); tests
# override it.
ACTIONS_FILE: str | None = None

# Gap category -> the recipe that fixes it, when one exists. A gap with no
# recipe still becomes a task; it just has no action to dispatch.
GAP_ACTIONS = {
    "no_beds": "ensure-beds",
    "no_walls": "ensure-walls",
    "no_stockpile": "ensure-stockpile",
    # Generating power needs no research at all (a fueled generator and a wind
    # turbine are unlocked from the start); only the *battery* is gated, so the
    # gap is something a recipe can actually build.
    "no_power": "ensure-power",
}


@dataclass
class Task:
    """One work item on the board."""

    id: str
    title: str
    category: str = "other"
    tier: str = "normal"
    status: str = STATUS_OPEN
    evidence: str = ""
    action: str = ""
    rationale: str = ""
    # The tool arguments the planner attached to the action (e.g. build's
    # def/x/z). A task with an action but no arguments used to dispatch `{}`,
    # so every parameterised tool failed server-side with "'def' is required"
    # while the ledger recorded it as a plain dispatch.
    arguments: dict = field(default_factory=dict)
    lesson_ids: list[str] = field(default_factory=list)
    day: str | None = None
    created_at: str = ""
    updated_at: str = ""
    days_passed: int | None = None
    retry_count: int = 0
    # Did a sidecar action actually run for this task, and has its outcome been
    # written to the advice log yet? Both are needed to judge it honestly: a gap
    # that cleared because the *human* fixed it is not a win for the sidecar.
    executed: bool = False
    outcome_logged: bool = False
    # A layout this task builds on, when the plan follows a blueprint.
    blueprint_ref: str = ""

    def __post_init__(self):
        # The dataclass is also constructed directly by older callers. Keep the
        # lineage invariant at the object boundary, not only in make_task().
        self.lesson_ids = _clean_lesson_ids(self.lesson_ids)[0]

    def to_dict(self) -> dict:
        return asdict(self)

    @classmethod
    def from_dict(cls, data) -> "Task | None":
        if not isinstance(data, dict) or not data.get("id") or not data.get("title"):
            return None
        known = set(cls.__dataclass_fields__)
        clean = {key: value for key, value in data.items() if key in known}
        if not isinstance(clean.get("arguments"), dict):
            clean.pop("arguments", None)
        task = cls(**clean)
        if task.status not in STATUSES:
            task.status = STATUS_OPEN
        if task.tier not in TIER_ORDER:
            task.tier = "normal"
        task.lesson_ids = _clean_lesson_ids(task.lesson_ids)[0]
        return task


def _now(now=None) -> str:
    return (now or datetime.now()).isoformat()


def _env_flag(name, default):
    value = os.getenv(name)
    if value is None:
        return default
    return str(value).strip().lower() not in ("0", "false", "no", "off", "")


def _normalize(text) -> str:
    # Zero is a meaningful coordinate (and False is a meaningful scalar), not
    # missing data. Only None collapses to an empty identity component.
    value = "" if text is None else str(text)
    return re.sub(r"\s+", " ", value.strip().lower())


# Arguments that name *what* an action would touch. Two proposals with the same
# action and the same target are the same work however differently the model
# worded it; a different def/project/item/location is different work. Coordinate
# values are checked for presence rather than truthiness so (0, 0) is a real
# target, not a missing one.
_BUILD_COORD_ARGS = ("x", "z", "minX", "minZ", "maxX", "maxZ")
_TARGET_ARGS = ("def", "project", "item", "op", "target", "designator",
                *_BUILD_COORD_ARGS)


def evidence_key(category, evidence, action=None, arguments=None) -> str:
    """Stable dedupe key: category + normalized evidence, hashed.

    Direct ``build`` tasks also include their action target (def and
    coordinates). Otherwise two placements with identical prose but different
    cells share an id and the second proposal is folded into the first. Calls
    without action arguments retain the original category/evidence identity.
    """
    identity = _normalize(evidence)
    if _normalize(action) == "build":
        target = action_key(action, arguments)
        if target:
            identity = f"{identity}|{target}"
    digest = hashlib.sha1(
        f"{_normalize(category)}|{identity}".encode()
    ).hexdigest()
    return digest[:12]

# A resolved no-op ("meal bill already present") suppresses the same action for
# an hour instead of letting the next poll re-plan it from the unchanged alert.
ACTION_SUPPRESS_SECONDS = int(os.getenv("PLANNER_ACTION_SUPPRESS_SECONDS", "3600"))


def action_key(action, arguments=None) -> str:
    """Identity of a proposed action: what would run, and on what.

    The planner used to dedupe only by category + evidence text, and the model
    rewords the same work every poll ("Establish cooking bill", "Ensure cooking
    bill for meals", "Cook survival meals"). run-040 carried six near-identical
    cooking tasks and nine "Build defensive cover" tasks, all the same action -
    the plan read like a broken record and each copy burned its own retries.
    """
    action = _normalize(action)
    if not action:
        return ""
    args = arguments if isinstance(arguments, dict) else {}
    target = "|".join(
        f"{name}={_normalize(args.get(name))}"
        for name in _TARGET_ARGS
        if args.get(name) not in (None, "")
    )
    return f"{action}#{target}" if target else action


def _recently_resolved(board, key, now=None):
    """The action key already resolved inside the suppression window."""
    if not key:
        return None
    now = now or datetime.now()
    for task in board:
        if task.status == STATUS_OPEN or task.executed:
            continue
        if action_key(task.action, task.arguments) != key:
            continue
        try:
            when = datetime.fromisoformat(str(task.updated_at))
        except (TypeError, ValueError):
            continue
        if (now - when).total_seconds() < ACTION_SUPPRESS_SECONDS:
            return task
    return None


# ---------------------------------------------------------------------------
# persistence
# ---------------------------------------------------------------------------

def board_file(run_id=None, create=False):
    """Path of the run's board file, or None when no run id is known.

    The unallocated-run sentinel is never a directory name: it collapses to the
    same resolution every other process uses.
    """
    rid = run_id if run_id and str(run_id) != config.UNSET_RUN_ID else None
    return config.run_file(BOARD_FILE, rid, create=create)


def load_board(run_id=None) -> list[Task]:
    """Read the board; a missing or corrupt file is an empty board."""
    path = board_file(run_id)
    if not path:
        return []
    try:
        with open(path, encoding="utf-8") as f:
            payload = json.load(f)
    except (OSError, json.JSONDecodeError):
        return []
    raw = payload.get("tasks") if isinstance(payload, dict) else payload
    tasks = [Task.from_dict(item) for item in (raw or [])]
    return [task for task in tasks if task is not None]


def save_board(tasks, run_id=None) -> str | None:
    """Write the board atomically. Returns the path, or None without a run id."""
    path = board_file(run_id, create=True)
    if not path:
        return None
    payload = {"version": 1, "updated_at": _now(),
               "tasks": [task.to_dict() for task in tasks]}
    with exclusive_lock(path + ".lock", timeout=30):
        action_controls.atomic_write_json(path, payload)
    return path


# ---------------------------------------------------------------------------
# board operations
# ---------------------------------------------------------------------------

def open_tasks(tasks) -> list[Task]:
    return [task for task in tasks if task.status == STATUS_OPEN]


def _clean_arguments(arguments) -> dict:
    """A JSON-object of tool arguments, or nothing.

    The planner's reply is the only untrusted source of these: keep it a flat
    object of scalars so a malformed payload (list, string, nested junk) becomes
    "no arguments" rather than reaching the SmartRim mod as a broken call.
    """
    if not isinstance(arguments, dict):
        return {}
    out = {}
    for key, value in arguments.items():
        if not isinstance(key, str) or not key:
            continue
        if isinstance(value, (str, int, float, bool)) or value is None:
            out[key] = value
    return out


_LESSON_ID = re.compile(r"^L-[0-9]{4}$")


def _clean_lesson_ids(lesson_ids, known_ids=None) -> tuple[list[str], list]:
    """Return unique real ``L-XXXX`` ids and the rejected values.

    ``known_ids=None`` preserves the historical API for callers that only need
    syntax validation. Planner validation passes the retrieved lesson catalog,
    which also rejects well-formed but fabricated ids.
    """
    if not isinstance(lesson_ids, list):
        return [], []
    clean = []
    rejected = []
    for value in lesson_ids:
        lesson_id = value.strip() if isinstance(value, str) else ""
        if not _LESSON_ID.fullmatch(lesson_id):
            rejected.append(value)
            continue
        if known_ids is not None and lesson_id not in known_ids:
            rejected.append(value)
            continue
        if lesson_id not in clean:
            clean.append(lesson_id)
    return clean, rejected


def make_task(title, category="other", tier="normal", evidence="", action="",
              rationale="", lesson_ids=None, day=None, days_passed=None,
              now=None, arguments=None) -> Task:
    stamp = _now(now)
    category = category if category in CATEGORIES else "other"
    action = str(action or "")
    arguments = _clean_arguments(arguments)
    return Task(
        id=evidence_key(category, evidence or title, action, arguments),
        title=str(title).strip(),
        category=category,
        tier=tier if tier in TIER_ORDER else "normal",
        evidence=str(evidence or title),
        action=action,
        rationale=str(rationale or ""),
        arguments=arguments,
        lesson_ids=_clean_lesson_ids(lesson_ids)[0],
        day=day,
        created_at=stamp,
        updated_at=stamp,
        days_passed=days_passed,
    )


def merge_board(board, candidates, day=None, days_passed=None, known_actions=None,
                now=None, cap=None) -> tuple[list[Task], int, int]:
    """Merge proposals into the board. Returns (board, added, updated).

    Rules, in order:
    - a candidate with no title is ignored;
    - an unknown ``action`` is dropped (the task stays, without an action), so a
      hallucinated tool name can never reach dispatch;
    - a candidate whose dedupe key is already open updates the title/tier/
      rationale/lessons in place and keeps its retry count;
    - a candidate whose key already resolved is not reopened (work that was
      finished stays finished unless the evidence is a *new* gap);
    - new tasks are admitted highest tier first, up to ``cap`` open tasks.
    """
    cap = MAX_OPEN_TASKS if cap is None else cap
    known = set(known_actions or [])
    by_id = {task.id: task for task in board}
    added = 0
    updated = 0
    proposals = [c for c in candidates or [] if isinstance(c, dict) and c.get("title")]
    proposals.sort(key=lambda c: TIER_ORDER.get(str(c.get("tier") or "normal"),
                                                TIER_ORDER["normal"]))
    for candidate in proposals:
        category = str(candidate.get("category") or "other")
        evidence = str(candidate.get("evidence") or candidate.get("title"))
        action = str(candidate.get("action") or "")
        if action and known and action not in known:
            action = ""
        arguments = _clean_arguments(candidate.get("arguments"))
        key = evidence_key(category, evidence, action, arguments)
        existing = by_id.get(key)
        if existing is not None:
            if existing.status == STATUS_OPEN:
                existing.title = str(candidate.get("title")).strip() or existing.title
                existing.tier = str(candidate.get("tier") or existing.tier)
                if existing.tier not in TIER_ORDER:
                    existing.tier = "normal"
                existing.rationale = str(candidate.get("rationale") or existing.rationale)
                if "lesson_ids" in candidate:
                    existing.lesson_ids = _clean_lesson_ids(candidate["lesson_ids"])[0]
                existing.action = action or existing.action
                if candidate.get("arguments"):
                    existing.arguments = arguments
                existing.updated_at = _now(now)
                updated += 1
            continue
        # Same work, different wording: fold the proposal into the open task
        # that would run the same action on the same target instead of adding a
        # near-duplicate. This is what collapsed run-040's six "cooking bill"
        # tasks and nine "defensive cover" tasks to one each.
        akey = action_key(action, arguments)
        if akey:
            twin = next(
                (task for task in board
                 if task.status == STATUS_OPEN
                 and action_key(task.action, task.arguments) == akey),
                None,
            )
            if twin is not None:
                twin.title = str(candidate.get("title")).strip() or twin.title
                twin.tier = str(candidate.get("tier") or twin.tier)
                if twin.tier not in TIER_ORDER:
                    twin.tier = "normal"
                twin.rationale = str(candidate.get("rationale") or twin.rationale)
                if "lesson_ids" in candidate:
                    twin.lesson_ids = _clean_lesson_ids(candidate["lesson_ids"])[0]
                if candidate.get("arguments"):
                    twin.arguments = arguments
                twin.updated_at = _now(now)
                updated += 1
                continue
            if _recently_resolved(board, akey, now=datetime.now()):
                # Already done and nothing has changed: re-adding it would only
                # repeat the advice and burn attempts on a no-op.
                continue
        if open_tasks(board) and len(open_tasks(board)) >= cap:
            break
        task = make_task(
            candidate.get("title"), category=category,
            tier=str(candidate.get("tier") or "normal"), evidence=evidence,
            action=action, rationale=candidate.get("rationale") or "",
            lesson_ids=candidate.get("lesson_ids"), day=day,
            days_passed=days_passed, now=now,
            arguments=candidate.get("arguments"),
        )
        board.append(task)
        by_id[task.id] = task
        added += 1
    return board, added, updated


def close_cleared(board, active_keys, now=None, kind="infrastructure") -> int:
    """Resolve gap tasks whose evidence no longer appears in the current gaps.

    Only tasks in category ``kind`` (the gap category) can auto-resolve; a task
    an operator or the planner added by hand stays until it is decided.
    """
    active = set(active_keys or ())
    closed = 0
    for task in board:
        if task.status != STATUS_OPEN or task.category != kind:
            continue
        if task.id in active:
            continue
        task.status = STATUS_RESOLVED
        task.updated_at = _now(now)
        closed += 1
    return closed


def mark_attempted(board, task_id, note=None, cap=None, now=None) -> Task | None:
    """Record an attempt; close the task once it has failed ``cap`` times."""
    cap = RETRY_CAP if cap is None else cap
    for task in board:
        if task.id != task_id:
            continue
        if task.status != STATUS_OPEN:
            return task
        task.retry_count += 1
        task.updated_at = _now(now)
        if note:
            task.rationale = str(note)
        if cap and task.retry_count >= cap:
            task.status = STATUS_EXPIRED
        return task
    return None


def expire_stale(board, now=None, current_days_passed=None, max_age_days=None) -> int:
    """Expire undecided tasks using the same thresholds as stale advice."""
    wall_days, game_days = advice_log.expiry_thresholds(max_age_days)
    expired = 0
    for task in board:
        if task.status != STATUS_OPEN:
            continue
        record = {"status": "open", "timestamp": task.created_at,
                 "days_passed": task.days_passed}
        if advice_log.expiry_matches(
            record, now=now or datetime.now(), wall_days=wall_days,
            game_days=game_days, current_days_passed=current_days_passed,
        ):
            task.status = STATUS_EXPIRED
            task.updated_at = _now(now)
            expired += 1
    return expired


def rank(board, limit=5) -> list[Task]:
    """Rank open tasks deterministically: tier, then age, then id."""
    tasks = open_tasks(board)
    tasks.sort(key=lambda t: (
        TIER_ORDER.get(t.tier, TIER_ORDER["normal"]),
        t.created_at or "",
        t.id,
    ))
    return tasks[:limit] if limit else tasks


def top_task(board) -> Task | None:
    ranked = rank(board, limit=1)
    return ranked[0] if ranked else None


def plan_text(board, limit=3) -> str:
    """One-line plan for the in-game say channel.

    Actionable tasks come first: an advice-only task (empty ``action``) can
    never make a colonist move, and announcing it read as a plan the colony
    ignored. Duplicate wording of the same action is collapsed, so the say
    never drones "1. cooking bill 2. cooking bill 3. cooking".
    """
    tasks = rank(board)
    actionable = [task for task in tasks if task.action]
    seen = set()
    picked = []
    for task in actionable:
        key = action_key(task.action, task.arguments)
        if key in seen:
            continue
        seen.add(key)
        picked.append(task)
        if len(picked) >= limit:
            break
    if not picked:
        # Nothing the sidecar can do itself. Saying these as a numbered "plan"
        # is what made the colony look deaf: an operator can only react if the
        # line says it needs one.
        notes = [task.title for task in tasks if task.title][:limit]
        if not notes:
            return "Plan: nothing open."
        return "Needs an operator: " + "; ".join(notes)
    parts = [f"{i}. {task.title}" for i, task in enumerate(picked, 1)]
    return "Plan: " + "; ".join(parts)


def board_summary(board) -> dict:
    counts = dict.fromkeys(STATUSES, 0)
    for task in board:
        counts[task.status] = counts.get(task.status, 0) + 1
    return counts


# ---------------------------------------------------------------------------
# proposals
# ---------------------------------------------------------------------------

def collect_gaps(summary, game_state, survey=None) -> list[dict]:
    """Current gaps as task-shaped evidence: infrastructure, thresholds, survey.

    Infrastructure gaps share ``situation.infra_gaps`` with the reflex layer's
    synthesized alerts. ``survey`` adds the *spatial* findings from the latest
    colony survey (see ``survey.spatial_gaps``), which is what makes
    construction recipes able to declare ``needs: {survey: fresh}``.
    """
    gaps = []
    for gap in situation.infra_gaps(game_state):
        category = gap["category"]
        gaps.append({
            "title": gap["message"],
            "category": "infrastructure",
            "tier": "high",
            "evidence": f"gap:{category}",
            "action": GAP_ACTIONS.get(category, ""),
            "rationale": "Infrastructure gap detected from game state.",
            "kind": "gap",
        })
    if isinstance(summary, dict):
        if summary.get("food_days") is not None and float(summary["food_days"]) < 2:
            gaps.append({
                "title": "Food supply under 2 days",
                "category": "food",
                "tier": "urgent",
                "evidence": "food_days<2",
                "action": "",
                "rationale": "Cooked food will run out before the next harvest.",
                "kind": "gap",
            })
        min_health = summary.get("min_health")
        if isinstance(min_health, (int, float)) and min_health < 60:
            gaps.append({
                "title": "Colonist health below 60%",
                "category": "health",
                "tier": "high",
                "evidence": "min_health<60",
                "action": "",
                "rationale": "An untreated injury can become permanent.",
                "kind": "gap",
            })
    if survey:
        from smartrim import survey as _survey

        gaps.extend(_survey.spatial_gaps(survey))
    return gaps


def gap_keys(gaps) -> set[str]:
    """Dedupe keys for the gaps currently present (used by auto-resolve)."""
    return {
        evidence_key(gap.get("category") or "other",
                     gap.get("evidence") or gap.get("title"),
                     gap.get("action"), gap.get("arguments"))
        for gap in gaps or []
    }


# Advice and alert wording -> the capability that actually carries it out. The
# advice a player reads in-game and the work a colonist performs used to be two
# different lists: "Arm unarmed combatant" sat on the board with no action and
# "Start electricity research" named a tool and no project, so both read as a
# plan the colony ignored. This table is the one vocabulary the say channel, the
# board and the dispatcher all use.
ADVICE_ACTIONS = (
    (("research", "study", "analyze", "analyse"), "set_research"),
    (("bed", "sleep", "bunk"), "ensure-beds"),
    (("cooler", "freezer", "refrigerat"), "ensure-freezer"),
    (("cook", "meal", "stove", "kitchen", "bill"), "ensure-cooking-bill"),
    (("food", "crop", "rice", "farm", "grow", "harvest"), "ensure-food-supply"),
    (("wall", "defen", "cover", "shelter"), "ensure-walls"),
    (("stockpile", "storage", "shelf", "store"), "ensure-stockpile"),
)


def advice_action(text):
    """The capability that carries out this advice, or "" when there is none.

    Returns "" rather than guessing: an action the sidecar cannot perform is
    better kept as a log entry than shown in game as a task nobody does.
    """
    words = str(text or "").lower()
    for keys, action in ADVICE_ACTIONS:
        if any(key in words for key in keys):
            return action
    return ""


def deterministic_candidates(summary, alerts, actions, lessons=None,
                             gaps=None) -> list[dict]:
    """Rule-based proposals: the planner's fallback when there is no LLM.

    Gaps first (they are the most actionable and the most objective), then the
    ranked advice from ``situation.rank_actions``.
    """
    candidates = list(gaps or [])
    for action in actions or []:
        text = str(action.get("action") or "").strip()
        if not text:
            continue
        candidates.append({
            "title": text,
            "category": "other",
            "tier": "normal",
            "evidence": f"advice:{text}",
            "action": advice_action(text),
            "rationale": str(action.get("rationale") or ""),
            "lesson_ids": _clean_lesson_ids(
                [action["lesson_id"]] if action.get("lesson_id") else [])[0],
            "kind": "advice",
        })
    for alert in alerts or []:
        if not isinstance(alert, dict) or alert.get("type") not in ("urgent", "warning"):
            continue
        message = str(alert.get("message") or "").strip()
        if not message:
            continue
        candidates.append({
            "title": message,
            "category": "other",
            "tier": "urgent" if alert.get("type") == "urgent" else "normal",
            "evidence": f"alert:{message}",
            "action": "",
            "rationale": "Live alert from the game.",
            "kind": "advice",
        })
    # Gaps are facts, not suggestions: every one of them is kept. The cap
    # applies to the derived rows (advice, then alerts) - with MAX_PROPOSALS at
    # 6, a seventh gap used to truncate a survey finding off the board.
    advice_candidates = []
    for action in actions or []:
        if not isinstance(action, dict):
            continue
        text = str(action.get("action") or "").strip()
        if not text:
            continue
        advice_candidates.append({
            "title": text,
            "category": "other",
            "tier": "normal",
            "evidence": f"advice:{text}",
            "action": advice_action(text),
            "rationale": str(action.get("rationale") or ""),
            "lesson_ids": _clean_lesson_ids(
                [action["lesson_id"]] if action.get("lesson_id") else [])[0],
            "kind": "advice",
        })
    alert_candidates = []
    for alert in alerts or []:
        if not isinstance(alert, dict) or alert.get("type") not in ("urgent", "warning"):
            continue
        message = str(alert.get("message") or "").strip()
        if not message:
            continue
        alert_candidates.append({
            "title": message,
            "category": "other",
            "tier": "urgent" if alert.get("type") == "urgent" else "normal",
            "evidence": f"alert:{message}",
            "action": "",
            "rationale": "Live alert from the game.",
            "kind": "advice",
        })
    derived = advice_candidates + alert_candidates
    room = max(0, MAX_PROPOSALS - len(gaps or []))
    candidates = list(gaps or []) + derived[:room]
    return candidates


def _lesson_catalog_ids(lessons) -> set[str] | None:
    """Valid ids in a retrieved lesson catalog, or None when none was supplied."""
    if lessons is None:
        return None
    return {
        str(lesson.get("id")).strip()
        for lesson in lessons
        if isinstance(lesson, dict)
        and _LESSON_ID.fullmatch(str(lesson.get("id") or "").strip())
    }


def validate_plan(data, known_actions=None, limit=None,
                  lessons=None) -> tuple[list[dict], list[str]]:
    """Validate a planner proposal payload. Returns (tasks, errors).

    Malformed input yields an empty task list and the reasons, so the caller can
    fall back to the deterministic ranker instead of trusting a bad payload.
    When ``lessons`` is supplied, lineage must name one of those real lessons as
    well as matching ``L-XXXX``; invalid ids are reported and cleared.
    """
    limit = limit or MAX_PROPOSALS
    errors = []
    if not isinstance(data, dict):
        return [], ["proposal is not an object"]
    raw = data.get("tasks")
    if not isinstance(raw, list):
        return [], ["proposal has no 'tasks' list"]
    known = set(known_actions or [])
    known_lessons = _lesson_catalog_ids(lessons)
    tasks = []
    for index, item in enumerate(raw[:limit]):
        if not isinstance(item, dict):
            errors.append(f"task {index}: not an object")
            continue
        title = str(item.get("title") or "").strip()
        if not title:
            errors.append(f"task {index}: missing title")
            continue
        action = str(item.get("action") or "").strip()
        if action and known and action not in known:
            errors.append(f"task {index}: unknown action {action!r}")
            action = ""
        category = str(item.get("category") or "other")
        tier = str(item.get("tier") or "normal")
        raw_lessons = item.get("lesson_ids") or []
        if not isinstance(raw_lessons, list):
            errors.append(f"task {index}: lesson_ids must be a list")
            raw_lessons = []
        lesson_ids, rejected = _clean_lesson_ids(raw_lessons, known_lessons)
        for lesson_id in rejected:
            errors.append(f"task {index}: invalid or unknown lesson id {lesson_id!r}")
        tasks.append({
            "title": title,
            "category": category if category in CATEGORIES else "other",
            "tier": tier if tier in TIER_ORDER else "normal",
            "evidence": str(item.get("evidence") or title),
            "action": action,
            "arguments": _clean_arguments(item.get("arguments")),
            "rationale": str(item.get("rationale") or ""),
            "lesson_ids": lesson_ids,
        })
    return tasks, errors


# ---------------------------------------------------------------------------
# the planner turn
# ---------------------------------------------------------------------------

def _extract_json(text):
    """Pull the first JSON object out of an LLM reply (tolerates code fences)."""
    if not isinstance(text, str):
        return None
    fenced = re.search(r"```(?:json)?\s*(\{.*?\})\s*```", text, re.S)
    candidate = fenced.group(1) if fenced else text
    start = candidate.find("{")
    end = candidate.rfind("}")
    if start < 0 or end <= start:
        return None
    try:
        return json.loads(candidate[start:end + 1])
    except json.JSONDecodeError:
        return None


def build_prompt(summary, alerts, lessons, board, gaps, action_vocabulary,
                 action_signatures=None, build_defs=None,
                 research_projects=None) -> str:
    """Compact planner prompt: state, gaps, current board, and the action list."""
    open_now = rank(board, limit=8)
    resolved = [t for t in board if t.status == STATUS_RESOLVED][-5:]
    # When the catalog is known, spell out each action's required arguments
    # ("build(def,x,z)"): a bare name left the model guessing, and every
    # parameterised tool came back "'def' is required".
    if action_signatures:
        actions_line = ", ".join(
            sorted(action_signatures.get(name, name) for name in action_vocabulary))
    else:
        actions_line = json.dumps(sorted(action_vocabulary))
    lesson_rows = [
        {"id": str(lesson.get("id")), "title": str(lesson.get("title") or "")}
        for lesson in (lessons or [])[:8]
        if isinstance(lesson, dict)
        and _LESSON_ID.fullmatch(str(lesson.get("id") or "").strip())
    ]
    lines = [
        "You are the planner for a RimWorld colony sidecar.",
        ("Return JSON only: {\"tasks\": [{\"title\": str, \"category\": "
         f"{list(CATEGORIES)}, \"tier\": {list(TIERS)}, \"evidence\": str, "
         "\"action\": str, \"arguments\": {str: str|int|bool}, \"rationale\": str, "
         "\"lesson_ids\": [str]}]}"),
        ("Rules: at most 6 tasks; one task per distinct problem; keep evidence "
         "stable and short (it is the dedupe key); action must be one of the "
         "listed ids or empty; never invent tool names; when an action takes "
         "arguments, fill in \"arguments\" with their values (see the names in "
         "parentheses) - an action with no arguments is skipped; when naming a "
         "build target, use ONLY a def listed under BUILD DEFS; lesson_ids must "
         "contain only real L-XXXX ids shown under LESSONS, or be empty."),
        "",
        "COLONY: " + json.dumps(summary or {}, default=str)[:1200],
        "ALERTS: " + json.dumps([a.get("message") for a in (alerts or [])
                                 if isinstance(a, dict)])[:600],
        "GAPS: " + json.dumps([g.get("title") for g in (gaps or [])])[:400],
        "OPEN TASKS: " + json.dumps([t.title for t in open_now])[:600],
        "RECENTLY RESOLVED: " + json.dumps([t.title for t in resolved])[:400],
        "LESSONS: " + json.dumps(lesson_rows)[:900],
        "ACTIONS: " + actions_line[:1200],
    ]
    if build_defs:
        defs_line = ", ".join(
            f'{name}("{label}")' for name, label in sorted(build_defs.items()))
        lines.append("BUILD DEFS: " + defs_line[:1600])
    if research_projects:
        projects_line = ", ".join(
            f'{name}("{label}")' for name, label in sorted(research_projects.items()))
        lines.append("RESEARCH: " + projects_line[:900])
    return "\n".join(lines)


def _default_generate():
    """The configured LLM as a callable, or None when none is available.

    Imported lazily so the planner (and its tests) never pay for the LLM stack
    when the caller injects its own ``generate``.
    """
    try:
        from smartrim import llm as _llm
    except ImportError:  # pragma: no cover - llm ships with the package
        return None
    return lambda prompt, **kw: _llm.generate(prompt, task="reflexion", **kw)


# Architect categories whose buildables a colony actually places early. The
# full Build-def vocabulary is fetchable from the game (list_architect per
# category); this is what the planner prompt shows and the gate accepts.
BUILD_DEF_CATEGORIES = ("Structure", "Production", "Furniture", "Power",
                        "Security", "Temperature", "Misc", "Orders")
BUILD_DEF_CACHE_TTL = 900  # seconds: the def list changes only with research
_BUILD_DEF_CACHE: dict = {"fetched_at": 0.0, "defs": {}}


def build_defs(client, categories=None) -> dict[str, str]:
    """Every buildable def the game currently offers, as {defName: label}.

    Read from the server's own Architect lists (``list_architect``), so the
    planner names defs that exist - a model that said ``dining_table`` was
    inventing a name, and the game rejected it ("Unknown build def"). Cached
    briefly: the list only grows as research unlocks things.
    """
    import time

    cats = list(categories or BUILD_DEF_CATEGORIES)
    now = time.time()
    cached = _BUILD_DEF_CACHE["defs"]
    if cached and now - _BUILD_DEF_CACHE["fetched_at"] < BUILD_DEF_CACHE_TTL:
        return cached
    if client is None:
        return cached or {}
    found: dict[str, str] = {}
    for category in cats:
        try:
            payload = client.call_tool("list_architect", {"category": category})
        except Exception:  # one dead category must not lose the vocabulary
            continue
        if not isinstance(payload, dict) or payload.get("error"):
            continue
        for row in payload.get("designators") or []:
            if not isinstance(row, dict) or row.get("type") != "Designator_Build":
                continue
            def_name = str(row.get("buildDef") or "")
            if def_name:
                found.setdefault(def_name, str(row.get("label") or def_name))
    if found:  # keep a failed refresh from wiping a good cache
        _BUILD_DEF_CACHE["defs"] = found
        _BUILD_DEF_CACHE["fetched_at"] = now
    return _BUILD_DEF_CACHE["defs"] or found


def _unknown_build_def(arguments, vocabulary) -> str | None:
    """The ``def`` a build task names that the game does not have, if any."""
    if not vocabulary:
        return None
    def_name = str((arguments or {}).get("def") or "")
    if def_name and def_name not in vocabulary:
        return def_name
    return None


_RESEARCH_CACHE: dict = {"fetched_at": 0.0, "projects": {}}


def research_projects(client) -> dict[str, str]:
    """Every currently available research project, as {defName: label}.

    ``set_research`` without a project answers in list mode - a project is
    never actually selected. Naming the real ones (fetched read-only from
    ``get_research``, cached) is the only way the planner can start research.
    """
    import time

    now = time.time()
    cached = _RESEARCH_CACHE["projects"]
    if cached and now - _RESEARCH_CACHE["fetched_at"] < BUILD_DEF_CACHE_TTL:
        return cached
    if client is None:
        return cached or {}
    try:
        payload = client.call_tool("get_research", {})
    except Exception:  # one failed read must not lose a good cache
        return cached or {}
    if not isinstance(payload, dict) or payload.get("error"):
        return cached or {}
    found = {}
    for row in payload.get("available") or []:
        if isinstance(row, dict) and row.get("defName"):
            found[str(row["defName"])] = str(row.get("label") or row["defName"])
    if found:
        _RESEARCH_CACHE["projects"] = found
        _RESEARCH_CACHE["fetched_at"] = now
    return _RESEARCH_CACHE["projects"] or found


_GEAR_CACHE: dict = {"fetched_at": 0.0, "items": {}}


def gear_items(client) -> dict[str, str]:
    """Every item def on the map, as {defName: label} (cached briefly).

    ``manage_gear`` takes a ThingID or a defName. The planner kept sending
    "weapon" / "steel longsword" - neither is a def - so the equip task
    "dispatched" and nothing happened. This is the vocabulary that lets the
    gate reject (or resolve) the name before the game sees it.
    """
    import time

    now = time.time()
    cached = _GEAR_CACHE["items"]
    if cached and now - _GEAR_CACHE["fetched_at"] < BUILD_DEF_CACHE_TTL:
        return cached
    if client is None:
        return cached or {}
    try:
        payload = client.call_tool(
            "list_things", {"category": "item", "summary": True, "confirm": True})
    except Exception:
        return cached or {}
    found: dict[str, str] = {}
    if isinstance(payload, dict):
        for group in payload.get("groups") or []:
            if not isinstance(group, dict):
                continue
            def_name = str(group.get("def") or "")
            if def_name:
                found.setdefault(def_name, str(group.get("label") or def_name))
    if found:  # keep a failed refresh from wiping a good cache
        _GEAR_CACHE["items"] = found
        _GEAR_CACHE["fetched_at"] = now
    return _GEAR_CACHE["items"] or found


def resolve_gear_item(arguments, vocabulary) -> tuple[str | None, str | None]:
    """Resolve a ``manage_gear`` item to a real defName.

    Returns ``(defName, None)`` on success, ``(None, problem)`` otherwise. The
    server accepts a ThingID ("MeleeWeapon_Knife123") or a defName; a model
    phrase like "steel longsword" is neither, so it is mapped by label when the
    match is unambiguous and rejected when it is not.
    """
    item = str((arguments or {}).get("item") or "").strip()
    if not item:
        return None, "(none named)"
    if not vocabulary:
        return item, None  # no catalog (tests/offline): let the game decide
    lower = item.lower()
    for def_name in vocabulary:
        if def_name == item:
            return def_name, None
        if item.startswith(def_name) and item[len(def_name):].isdigit():
            return def_name, None
    label_hits = sorted({d for d, label in vocabulary.items()
                         if lower == label.lower() or lower in label.lower()})
    if len(label_hits) == 1:
        return label_hits[0], None
    def_hits = sorted({d for d in vocabulary if lower in d.lower()})
    if len(def_hits) == 1:
        return def_hits[0], None
    if len(label_hits) > 1 or len(def_hits) > 1:
        return None, f"ambiguous gear item: {item}"
    return None, f"unknown gear item: {item}"


def reflect(summary, alerts, lessons, board, gaps, action_vocabulary,
            generate=None, action_signatures=None, build_defs=None,
            research_projects=None, advice=None) -> dict:
    """Compute one planner turn. No board writes, no dispatch — pure compute.

    Returns ``{"tasks", "plan", "source", "errors"}``. Any LLM problem (none
    configured, outage, malformed JSON, schema violation) degrades to the
    deterministic ranker, so the caller never branches on "did the model work".

    ``generate=None`` means "use the configured LLM"; pass ``generate=False``
    (or any callable) to force one path.
    """
    gaps = list(gaps or [])
    # The rows the player was shown by the daily status: '' rows are dropped,
    # advice_action() leaves lines it cannot carry out without an action.
    advice = [row for row in (advice or []) if isinstance(row, dict)]
    generate = _default_generate() if generate is None else generate
    known_lessons = _lesson_catalog_ids(lessons)
    errors = []
    proposals = []
    source = "fallback"
    if generate:
        prompt = build_prompt(summary, alerts, lessons, board, gaps,
                              action_vocabulary, action_signatures,
                              build_defs=build_defs,
                              research_projects=research_projects)
        try:
            payload = _extract_json(generate(prompt))
        except Exception as e:  # an LLM outage must never stop the planner
            payload = None
            errors.append(f"llm: {e}")
        if payload is None:
            errors.append("llm: no JSON object in reply")
        else:
            proposals, parse_errors = validate_plan(
                payload, action_vocabulary, lessons=lessons)
            errors.extend(parse_errors)
            if proposals:
                source = "llm"
    if source != "llm":
        proposals = deterministic_candidates(
            summary, alerts, advice, gaps=gaps)
    else:
        # The model's plan, plus every displayed advice row that maps to a
        # capability and the model did not already cover: advice the player can
        # read is advice the board has to be able to run.
        covered = {p.get("action") for p in proposals if p.get("action")}
        proposals.extend(row for row in deterministic_candidates(
            summary, [], advice, gaps=[]) if row.get("action")
            and row.get("action") not in covered)
    # Advice rows and legacy callers can bypass validate_plan. Enforce the same
    # lineage boundary before any proposal reaches the persistent board.
    for proposal in proposals:
        proposal["lesson_ids"] = _clean_lesson_ids(
            proposal.get("lesson_ids"), known_lessons)[0]
    return {
        "tasks": proposals,
        "plan": _plan_from_proposals(proposals),
        "source": source,
        "errors": errors,
    }


def _plan_from_proposals(proposals, limit=3) -> str:
    titled = [str(p.get("title")) for p in proposals if p.get("title")]
    if not titled:
        return "Plan: nothing open."
    return "Plan: " + "; ".join(
        f"{i}. {title}" for i, title in enumerate(titled[:limit], 1))


def apply_plan(board, result, day=None, days_passed=None, known_actions=None,
               gaps=None) -> tuple[list[Task], dict]:
    """Apply a computed planner turn to the board (the only writer path).

    Auto-resolution runs first, so a gap task that was just fixed does not get
    re-proposed by the same turn. Returns ``(board, stats)``.
    """
    gaps = list(gaps or [])
    closed = close_cleared(board, gap_keys(gaps), kind="infrastructure")
    board, added, updated = merge_board(
        board, (result or {}).get("tasks") or [], day=day,
        days_passed=days_passed, known_actions=known_actions,
    )
    stats = {"added": added, "updated": updated, "resolved": closed,
             "source": (result or {}).get("source"),
             "errors": (result or {}).get("errors") or []}
    return board, stats


def _reflex_paused(current_day=None) -> bool:
    """True when the operator has paused sidecar actions (``reflex pause``).

    Mirrors ReflexActor._paused, including its fail-closed reading of a
    malformed pause file and the one-in-game-day expiry on a day roll, so the
    planner cannot write while the reflex layer is suspended.
    """
    import json
    import os

    if not _env_flag("REFLEX_PAUSE", "1"):
        return False
    path = config.REFLEX_PAUSE_FILE
    if not path or not os.path.exists(path):
        return False
    try:
        with open(path, encoding="utf-8") as f:
            data = json.load(f)
    except (OSError, json.JSONDecodeError):
        return True
    if not isinstance(data, dict):
        return True
    day = data.get("day")
    if day is None:
        return True  # indefinite pause, cleared by `reflex resume`
    return not (current_day is not None and str(day) != str(current_day))


def _missing_required(spec, arguments) -> list[str]:
    """Required schema properties the task's arguments do not provide.

    The explicit supported-tool catalog carries each tool's ``inputSchema``; a task whose
    action names a tool but omits a required argument is a planning error, not
    a game error - catching it here keeps the ledger honest ("missing required
    arguments: def") instead of quoting the server's rejection.

    ``build`` adds its own rule below (a def with no target).
    """
    schema = getattr(spec, "schema", None) if spec is not None else None
    if not isinstance(schema, dict):
        return []
    name = getattr(spec, "name", "")
    arguments = arguments or {}
    # ``build`` declares no single required field, yet a def with no target is
    # exactly what the game rejects ("Provide a target: 'x'+'z', or a
    # rectangle ..."), and exactly the shape an LLM emits for "build a cooler":
    # an unanimous no-op in the ledger.
    if name == "build" and arguments.get("def") and not any(
            arguments.get(axis) not in (None, "")
            for axis in ("x", "z", "minX", "minZ")):
        return ["x+z (or minX/minZ)"]
    required = schema.get("required")
    if not isinstance(required, list) or not required:
        return []
    have = set(arguments)
    return [str(name_) for name_ in required if str(name_) not in have]


def _reflex_recently_acted(action, window_seconds=None) -> float | None:
    """Seconds since the reflex layer executed this same action, or None.

    Both layers act on the same gap detectors, so without this the planner
    repeats a reflex's work minutes later - the reflex placed three beds, the
    planner placed a fourth. Only an *executed* reflex attempt counts, and only
    inside the reflex cooldown window, so a genuinely new need later still gets
    planned.
    """
    import os
    from datetime import datetime

    window = REFLEX_COOLDOWN_SECONDS if window_seconds is None else window_seconds
    if window <= 0:
        return None
    path = ACTIONS_FILE or config.actions_file(create=True)
    if not path or not os.path.exists(path):
        return None
    needle = str(action or "").replace("-", "_").strip().lower()
    if not needle:
        return None
    cutoff = datetime.now().timestamp() - window
    for rec in _read_ledger(path):
        if rec.get("executed") is not True:
            continue
        name = str(rec.get("action") or "").replace("-", "_").strip().lower()
        if name != needle:
            continue
        try:
            when = datetime.fromisoformat(str(rec.get("timestamp"))).timestamp()
        except (TypeError, ValueError):
            continue
        if when >= cutoff:
            return max(0.0, datetime.now().timestamp() - when)
    return None


def _read_ledger(path):
    import json

    rows = []
    try:
        with open(path, encoding="utf-8") as fh:
            for line in fh:
                line = line.strip()
                if not line:
                    continue
                try:
                    rec = json.loads(line)
                except json.JSONDecodeError:
                    continue
                if isinstance(rec, dict):
                    rows.append(rec)
    except OSError:
        return []
    return rows


def dispatch_plan(board, client=None, registry=None, recipes_dir=None, budget=None,
                  audit_path=None, human_recent=None, dry_run=None,
                  kill=None, rank_limit=5, current_day=None) -> list[dict]:
    """Dispatch the top tasks' actions through the registry gate.

    Same posture as the reflex layer: a forbidden tool is skipped, and an action
    only executes when policy allows it *and* the reflex kill switch, dry-run
    flag, and operator pause are all clear. A task's action is either a registry
    tool (dispatched through ``registry.dispatch``) or a recipe id (run through
    ``recipes.run_recipe_id``, whose own ``policy`` decides dry or live). Every
    attempt is audited as ``actor=planner``.
    """
    from smartrim import recipes
    from smartrim import registry as capability_registry

    reg = registry or capability_registry.get_default()
    recipe_map = recipes.load_recipes(recipes_dir)
    budget = DISPATCH_BUDGET if budget is None else budget
    kill = _env_flag("REFLEX_KILL", True) if kill is None else kill
    dry = _env_flag("REFLEX_DRY_RUN", True) if dry_run is None else dry_run
    if human_recent is None:
        human_recent = _human_recent()
    # An operator who paused sidecar actions paused *sidecar actions*: the
    # planner writes to the game through the same reflex machinery, so it obeys
    # the same switch instead of only the kill/dry-run pair.
    paused = _reflex_paused(current_day)
    results = []
    if reg is None and not recipe_map:
        return results
    for task in rank(board, limit=rank_limit):
        if len(results) >= budget:
            break
        action = task.action
        if not action:
            continue
        tool_known = reg is not None and reg.knows(action)
        recipe_known = action in recipe_map
        if not (tool_known or recipe_known):
            continue
        # A recipe's own policy is what run_recipe resolves to; hardcoding
        # "allow" here meant the policy_forbidden branch could never fire for
        # recipes, so the ledger claimed a policy the run never had.
        recipe_policy = recipe_map[action].policy if recipe_known else ""
        # The reflex layer shares these gap detectors: if it executed this
        # action inside its cooldown window, the planner stands down instead of
        # doing the same work again (beds built twice: 4 for 3 colonists).
        reflex_age = _reflex_recently_acted(action)
        if reflex_age is not None:
            note = f"reflex handled this {reflex_age:.0f}s ago"
            record = {
                "timestamp": _now(),
                "run_id": config.resolve_run_id() or None,
                "actor": "planner",
                "task_id": task.id,
                "correlation_id": task.id,
                "action": action,
                "kind": "tool" if tool_known else "recipe",
                "policy": reg.policy_for(action) if tool_known else recipe_policy,
                "dry_run": True,
                "executed": False,
                "skipped_reason": note,
            }
            results.append(record)
            _audit(record, audit_path)
            continue
        # A recipe's own policy is what run_recipe resolves to; hardcoding
        # "allow" here meant the policy_forbidden branch could never fire for
        # recipes, so the ledger claimed a policy the run never had.
        recipe_policy = recipe_map[action].policy if recipe_known else ""
        record = {
            "timestamp": _now(),
            # The resolved run id, never the unallocated-run sentinel: the audit
            # row names the run it belongs to, and "current-run" names nothing.
            "run_id": config.resolve_run_id() or None,
            "actor": "planner",
            "task_id": task.id,
            "action": action,
            "kind": "tool" if tool_known else "recipe",
            "policy": reg.policy_for(action) if tool_known else recipe_policy,
            "dry_run": True,
            "executed": False,
            "skipped_reason": None,
        }
        if record["policy"] == capability_registry.POLICY_FORBID:
            record["skipped_reason"] = "policy_forbidden"
        elif paused:
            record["skipped_reason"] = "paused"
        elif human_recent:
            record["skipped_reason"] = "human_window"
        elif kill:
            record["skipped_reason"] = "kill_switch"
        elif not dry:
            record["dry_run"] = False
            note = "dispatched"
            if tool_known:
                # Gate BEFORE dispatch: the explicit schema knows which
                # arguments the tool requires, and a call that would come
                # straight back "'def' is required" is recorded as what it is
                # instead of burning a game round-trip and a task attempt on it.
                missing = _missing_required(reg.get(action), task.arguments)
                if missing:
                    note = f"missing required arguments: {', '.join(missing)}"
                    record["skipped_reason"] = note
                    mark_attempted(board, task.id, note=note)
                    results.append(record)
                    _audit(record, audit_path)
                    continue
                # An invented build def reaches the game as a rejection
                # ("Unknown build def"); gate it against the real Architect
                # list (cached) so the ledger says which name was bogus. Only
                # def-bearing actions pay for the vocabulary lookup.
                bad_def = None
                if (task.arguments or {}).get("def"):
                    bad_def = _unknown_build_def(task.arguments, build_defs(client))
                if bad_def:
                    note = f"unknown build def: {bad_def}"
                    record["skipped_reason"] = note
                    mark_attempted(board, task.id, note=note)
                    results.append(record)
                    _audit(record, audit_path)
                    continue
                # Same shape for research: a project the game does not offer
                # comes back an error, and none selected means no research.
                bad_project = None
                if action == "set_research":
                    project = str((task.arguments or {}).get("project") or "")
                    if not project:
                        bad_project = "(none named)"
                    else:
                        known = research_projects(client)
                        if known and project not in known:
                            bad_project = project
                if bad_project:
                    note = f"unknown research project: {bad_project}"
                    record["skipped_reason"] = note
                    mark_attempted(board, task.id, note=note)
                    results.append(record)
                    _audit(record, audit_path)
                    continue
                # Gear: manage_gear needs a pawn and a *real* item. "weapon" and
                # "steel longsword" are not defs, so the equip "dispatched" and
                # the pawn stayed empty-handed. Resolve to a def, or skip with
                # the exact reason instead of pretending the order happened.
                if action == "manage_gear":
                    args = task.arguments or {}
                    item_def, problem = resolve_gear_item(args, gear_items(client))
                    if not (args.get("id") or args.get("name")):
                        problem = "manage_gear needs a pawn id or name"
                    if problem:
                        record["skipped_reason"] = problem
                        mark_attempted(board, task.id, note=problem)
                        results.append(record)
                        _audit(record, audit_path)
                        continue
                    task.arguments["item"] = item_def
                outcome = reg.dispatch(action, task.arguments or {},
                                       actor="planner", client=client,
                                       correlation_id=task.id)
                record["executed"] = bool(outcome.get("executed")) if isinstance(outcome, dict) \
                    else False
                record["result"] = outcome
                note = str((outcome or {}).get("error") or
                           (outcome or {}).get("message") or "dispatched")
            else:
                run = recipes.run_recipe_id(action, client=client, actor="planner",
                                            directory=recipes_dir, registry=reg,
                                            correlation_id=task.id)
                if run.get("noop"):
                    # The need is already met ("meal bill already present"):
                    # that is a resolved task, not a failed attempt. Without
                    # this the board retried the same cooking bill three times
                    # and then re-planned it from the still-low food alert.
                    task.status = STATUS_RESOLVED
                    task.executed = False
                    task.updated_at = _now()
                    record["executed"] = True
                    record["skipped_reason"] = "already_satisfied"
                    record["detail"] = run.get("detail")
                    results.append(record)
                    _audit(record, audit_path)
                    continue
                record["executed"] = bool(run.get("executed"))
                record["detail"] = run.get("detail")
                record["tool_calls"] = run.get("calls") or []
                record["intents"] = run.get("intents") or []
                record["partial_success"] = bool(
                    run.get("executed") and run.get("last_error")
                )
                note = str(run.get("detail") or "dispatched")
            if record["executed"]:
                record["skipped_reason"] = None
                task.executed = True
            else:
                # An attempt that was made and failed is not a policy skip: the
                # ledger has to say what actually happened.
                record["skipped_reason"] = note or "dispatch_failed"
            # Every attempt the loop actually made is an attempt: the retry cap
            # exists so a task the sidecar keeps working on stops consuming it.
            mark_attempted(board, task.id, note=note)
        else:
            record["skipped_reason"] = "dry_run"
            if tool_known:
                record.update({
                    "dry_run": True,
                    "executed": False,
                    "policy": reg.policy_for(action),
                    "arguments": task.arguments or {},
                    "correlation_id": task.id,
                })
            else:
                run = recipes.run_recipe_id(action, client=client, actor="planner",
                                            dry_run=True, directory=recipes_dir,
                                            registry=reg, correlation_id=task.id)
                record.update({"detail": run.get("detail"),
                               "tool_calls": run.get("calls") or [],
                               "intents": run.get("intents") or []})
        results.append(record)
        _audit(record, audit_path)
    return results


def task_verdict(task: "Task") -> tuple[str | None, str]:
    """Judge a finished task. Returns ``(verdict, note)``.

    ``verdict`` is ``helped``/``failed``/``expired``, or ``None`` when the task
    is still open. The honesty rule: a gap that cleared counts as a win only if
    the sidecar actually did something — otherwise the human or the game fixed
    it, and that is not evidence for a lesson. Retry exhaustion is likewise a
    failure only after at least one action actually executed.
    """
    if task.status == STATUS_OPEN:
        return None, ""
    if task.status == STATUS_RESOLVED:
        if task.executed:
            return "helped", f"gap cleared after the sidecar ran {task.action}"
        return "expired", "resolved without a sidecar action (human or game fixed it)"
    if task.executed and task.retry_count >= RETRY_CAP:
        return "failed", f"exhausted {task.retry_count} attempt(s) on {task.action}"
    if task.retry_count >= RETRY_CAP:
        return "expired", "retry cap reached without an executed sidecar action"
    return "expired", "no outcome recorded before expiry"


def close_board_outcomes(board, run_id=None, day=None, now=None) -> list[dict]:
    """Write finished tasks into the advice log and teach the linked lessons.

    Runs once per finished task, in the same place the board is saved, so a task
    is never counted twice. Only ``helped``/``failed`` move lesson confidence —
    that happens through ``outcomes.apply_verdict``, the one place the counters
    live. Inconclusive verdicts are still recorded on the advice record, so the
    debrief bundle keeps the lineage.
    """
    from smartrim import advice_log, outcomes

    logged = []
    for task in board:
        if task.outcome_logged or task.status == STATUS_OPEN:
            continue
        verdict, note = task_verdict(task)
        if verdict is None:  # pragma: no cover - defensive
            continue
        advice_id = f"planner-{run_id or 'unknown'}-{task.id}"
        existing = advice_log.find_advice_by_id(advice_id)
        if existing is not None and existing.get("status") != "open":
            # The advice commit survived a crash before the board save. Reuse
            # its terminal verdict instead of emitting or teaching it twice.
            recorded_verdict = existing.get("status")
            application_id = f"task:{run_id or 'unknown'}:{task.id}:{recorded_verdict}"
            # The advice row may have committed before a lesson/blueprint write
            # failed. Reapply idempotently before marking the board complete.
            outcomes.apply_verdict(
                task.lesson_ids, recorded_verdict, run_id=run_id,
                application_id=application_id,
            )
            if task.blueprint_ref and recorded_verdict in ("helped", "failed"):
                try:
                    from smartrim import blueprints as _blueprints

                    _blueprints.judge(
                        task.blueprint_ref, recorded_verdict, run_id=run_id,
                        note=f"via task {task.id}", application_id=application_id,
                    )
                except (ImportError, OSError, ValueError):
                    logger_blueprint_skip(task)
                    raise
            task.outcome_logged = True
            logged.append({
                "task_id": task.id,
                "advice_id": advice_id,
                "verdict": recorded_verdict,
                "note": existing.get("outcome_note") or note,
            })
            continue
        advice_id = advice_log.log_advice(
            run_id=run_id,
            snapshot_day=day or task.day or "unknown",
            trigger="planner",
            severity="warning" if verdict == "failed" else "info",
            situation=f"Task {task.title}",
            actions=[{"action": task.action, "task_id": task.id,
                      "lesson_id": lid} for lid in task.lesson_ids] or
                     [{"action": task.action, "task_id": task.id}],
            linked_lessons=list(task.lesson_ids),
            days_passed=task.days_passed,
            event_cause="planner task",
            advice_id=advice_id,
        )
        if advice_id is None:
            logger_planner_skip(task)
            continue
        advice_log.update_outcome(advice_id, verdict, note)
        application_id = f"task:{run_id or 'unknown'}:{task.id}:{verdict}"
        outcomes.apply_verdict(
            task.lesson_ids, verdict, run_id=run_id, application_id=application_id
        )
        if task.blueprint_ref and verdict in ("helped", "failed"):
            try:
                from smartrim import blueprints as _blueprints

                _blueprints.judge(
                    task.blueprint_ref, verdict, run_id=run_id,
                    note=f"via task {task.id}", application_id=application_id,
                )
            except (ImportError, OSError, ValueError):
                logger_blueprint_skip(task)
        task.outcome_logged = True
        logged.append({"task_id": task.id, "advice_id": advice_id,
                       "verdict": verdict, "note": note})
    return logged


def logger_blueprint_skip(task) -> None:
    """A missing blueprint store is not a reason to lose the lesson verdict."""
    import logging

    logging.getLogger(__name__).debug(
        "blueprint verdict skipped for task %s (blueprint store unavailable)",
        getattr(task, "id", "?"))


def logger_planner_skip(task) -> None:
    """No run to log into yet: the verdict waits rather than being dropped."""
    import logging

    logging.getLogger(__name__).debug(
        "task verdict for %s deferred (no active run to record it in)",
        getattr(task, "id", "?"))


def _human_recent() -> bool:
    return action_controls.human_recent()


def _audit(record, path=None):
    """Append one planner action to the run's actions.jsonl ledger."""
    path = path or config.actions_file(create=True)
    if not path:
        return
    from smartrim import action_ledger

    action_ledger.append(path, record)


def action_vocabulary(registry, recipes_dir=None) -> set[str]:
    """Ids a planner proposal may name: dispatchable writes + recipe ids.

    Reads are deliberately absent: a task is *work*, not an observation, so the
    vocabulary is the actions the sidecar could actually carry out.
    """
    from smartrim import recipes

    vocabulary = set()
    if registry is not None:
        for spec in registry.tools():
            policy = registry.policy_for(spec.name)
            if policy in ("allow", "dry-run"):
                vocabulary.add(spec.name)
    with contextlib.suppress(OSError, ValueError):
        vocabulary.update(recipes.load_recipes(recipes_dir))
    return vocabulary


def action_signatures(registry, recipes_dir=None) -> dict[str, str]:
    """Each dispatchable action rendered with its required arguments.

    ``{"build": "build(def,x,z)", "set_research": "set_research(project)"}`` -
    the prompt shows these so the planner can fill in ``arguments`` instead of
    naming a bare tool and watching dispatch fail on the server's validation.
    Recipe ids carry no arguments and render plain.
    """
    from smartrim import recipes

    signatures = {}
    if registry is not None:
        for spec in registry.tools():
            policy = registry.policy_for(spec.name)
            if policy not in ("allow", "dry-run"):
                continue
            required = []
            schema = spec.schema if isinstance(spec.schema, dict) else {}
            if isinstance(schema.get("required"), list):
                required = [str(name) for name in schema["required"]]
            signatures.setdefault(spec.name, f"{spec.name}({','.join(required)})")
    with contextlib.suppress(OSError, ValueError):
        for recipe_id in recipes.load_recipes(recipes_dir):
            signatures.setdefault(recipe_id, recipe_id)
    return signatures


__all__ = [
    "BOARD_FILE",
    "DISPATCH_BUDGET",
    "MAX_OPEN_TASKS",
    "STATUS_EXPIRED",
    "STATUS_OPEN",
    "STATUS_RESOLVED",
    "TIER_ORDER",
    "Task",
    "action_signatures",
    "action_vocabulary",
    "apply_plan",
    "board_file",
    "board_summary",
    "build_defs",
    "build_prompt",
    "close_board_outcomes",
    "close_cleared",
    "collect_gaps",
    "deterministic_candidates",
    "dispatch_plan",
    "evidence_key",
    "expire_stale",
    "gap_keys",
    "load_board",
    "make_task",
    "mark_attempted",
    "merge_board",
    "open_tasks",
    "plan_text",
    "rank",
    "reflect",
    "research_projects",
    "save_board",
    "top_task",
    "validate_plan",
]
