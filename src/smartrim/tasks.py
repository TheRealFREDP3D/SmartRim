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

from smartrim import advice_log, config, situation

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

# Gap category -> the recipe that fixes it, when one exists. A gap with no
# recipe still becomes a task; it just has no action to dispatch.
GAP_ACTIONS = {
    "no_beds": "ensure-beds",
    "no_walls": "ensure-walls",
    "no_stockpile": "ensure-stockpile",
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

    def to_dict(self) -> dict:
        return asdict(self)

    @classmethod
    def from_dict(cls, data) -> "Task | None":
        if not isinstance(data, dict) or not data.get("id") or not data.get("title"):
            return None
        known = set(cls.__dataclass_fields__)
        clean = {key: value for key, value in data.items() if key in known}
        task = cls(**clean)
        if task.status not in STATUSES:
            task.status = STATUS_OPEN
        if task.tier not in TIER_ORDER:
            task.tier = "normal"
        if not isinstance(task.lesson_ids, list):
            task.lesson_ids = []
        return task


def _now(now=None) -> str:
    return (now or datetime.now()).isoformat()


def _env_flag(name, default):
    value = os.getenv(name)
    if value is None:
        return default
    return str(value).strip().lower() not in ("0", "false", "no", "off", "")


def _normalize(text) -> str:
    return re.sub(r"\s+", " ", str(text or "").strip().lower())


def evidence_key(category, evidence) -> str:
    """Stable dedupe key: category + normalized evidence, hashed."""
    digest = hashlib.sha1(
        f"{_normalize(category)}|{_normalize(evidence)}".encode()
    ).hexdigest()
    return digest[:12]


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
    tmp = path + ".tmp"
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(payload, f, indent=1)
    os.replace(tmp, path)
    return path


# ---------------------------------------------------------------------------
# board operations
# ---------------------------------------------------------------------------

def open_tasks(tasks) -> list[Task]:
    return [task for task in tasks if task.status == STATUS_OPEN]


def make_task(title, category="other", tier="normal", evidence="", action="",
              rationale="", lesson_ids=None, day=None, days_passed=None,
              now=None) -> Task:
    stamp = _now(now)
    category = category if category in CATEGORIES else "other"
    return Task(
        id=evidence_key(category, evidence or title),
        title=str(title).strip(),
        category=category,
        tier=tier if tier in TIER_ORDER else "normal",
        evidence=str(evidence or title),
        action=str(action or ""),
        rationale=str(rationale or ""),
        lesson_ids=[str(x) for x in (lesson_ids or [])],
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
        key = evidence_key(category, evidence)
        existing = by_id.get(key)
        if existing is not None:
            if existing.status == STATUS_OPEN:
                existing.title = str(candidate.get("title")).strip() or existing.title
                existing.tier = str(candidate.get("tier") or existing.tier)
                if existing.tier not in TIER_ORDER:
                    existing.tier = "normal"
                existing.rationale = str(candidate.get("rationale") or existing.rationale)
                existing.lesson_ids = [str(x) for x in
                                       (candidate.get("lesson_ids") or existing.lesson_ids)]
                existing.action = action or existing.action
                existing.updated_at = _now(now)
                updated += 1
            continue
        if open_tasks(board) and len(open_tasks(board)) >= cap:
            break
        task = make_task(
            candidate.get("title"), category=category,
            tier=str(candidate.get("tier") or "normal"), evidence=evidence,
            action=action, rationale=candidate.get("rationale") or "",
            lesson_ids=candidate.get("lesson_ids"), day=day,
            days_passed=days_passed, now=now,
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
    """One-line plan for the in-game say channel."""
    tasks = rank(board, limit=limit)
    if not tasks:
        return "Plan: nothing open."
    parts = [f"{i}. {task.title}" for i, task in enumerate(tasks, 1)]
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
                "evidence": f"food_days<2 (now {summary['food_days']})",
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
                "evidence": f"min_health<60 (now {min_health})",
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
                     gap.get("evidence") or gap.get("title"))
        for gap in gaps or []
    }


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
            "action": "",
            "rationale": str(action.get("rationale") or ""),
            "lesson_ids": [action["lesson_id"]] if action.get("lesson_id") else [],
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
    return candidates[:MAX_PROPOSALS]


def validate_plan(data, known_actions=None, limit=None) -> tuple[list[dict], list[str]]:
    """Validate a planner proposal payload. Returns (tasks, errors).

    Malformed input yields an empty task list and the reasons, so the caller can
    fall back to the deterministic ranker instead of trusting a bad payload.
    """
    limit = limit or MAX_PROPOSALS
    errors = []
    if not isinstance(data, dict):
        return [], ["proposal is not an object"]
    raw = data.get("tasks")
    if not isinstance(raw, list):
        return [], ["proposal has no 'tasks' list"]
    known = set(known_actions or [])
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
        lessons = item.get("lesson_ids") or []
        if not isinstance(lessons, list):
            lessons = []
        tasks.append({
            "title": title,
            "category": category if category in CATEGORIES else "other",
            "tier": tier if tier in TIER_ORDER else "normal",
            "evidence": str(item.get("evidence") or title),
            "action": action,
            "rationale": str(item.get("rationale") or ""),
            "lesson_ids": [str(x) for x in lessons],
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


def build_prompt(summary, alerts, lessons, board, gaps, action_vocabulary) -> str:
    """Compact planner prompt: state, gaps, current board, and the action list."""
    open_now = rank(board, limit=8)
    resolved = [t for t in board if t.status == STATUS_RESOLVED][-5:]
    lines = [
        "You are the planner for a RimWorld colony sidecar.",
        ("Return JSON only: {\"tasks\": [{\"title\": str, \"category\": "
         f"{list(CATEGORIES)}, \"tier\": {list(TIERS)}, \"evidence\": str, "
         "\"action\": str, \"rationale\": str, \"lesson_ids\": [str]}]}"),
        ("Rules: at most 6 tasks; one task per distinct problem; keep evidence "
         "stable and short (it is the dedupe key); action must be one of the "
         "listed ids or empty; never invent tool names."),
        "",
        "COLONY: " + json.dumps(summary or {}, default=str)[:1200],
        "ALERTS: " + json.dumps([a.get("message") for a in (alerts or [])
                                 if isinstance(a, dict)])[:600],
        "GAPS: " + json.dumps([g.get("title") for g in (gaps or [])])[:400],
        "OPEN TASKS: " + json.dumps([t.title for t in open_now])[:600],
        "RECENTLY RESOLVED: " + json.dumps([t.title for t in resolved])[:400],
        "LESSONS: " + json.dumps([str((lesson.get("title") or "")[:80])
                                  for lesson in (lessons or [])[:8]])[:600],
        "ACTIONS: " + json.dumps(sorted(action_vocabulary))[:1200],
    ]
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


def reflect(summary, alerts, lessons, board, gaps, action_vocabulary,
            generate=None) -> dict:
    """Compute one planner turn. No board writes, no dispatch — pure compute.

    Returns ``{"tasks", "plan", "source", "errors"}``. Any LLM problem (none
    configured, outage, malformed JSON, schema violation) degrades to the
    deterministic ranker, so the caller never branches on "did the model work".

    ``generate=None`` means "use the configured LLM"; pass ``generate=False``
    (or any callable) to force one path.
    """
    gaps = list(gaps or [])
    generate = _default_generate() if generate is None else generate
    errors = []
    proposals = []
    source = "fallback"
    if generate:
        prompt = build_prompt(summary, alerts, lessons, board, gaps,
                              action_vocabulary)
        try:
            payload = _extract_json(generate(prompt))
        except Exception as e:  # an LLM outage must never stop the planner
            payload = None
            errors.append(f"llm: {e}")
        if payload is None:
            errors.append("llm: no JSON object in reply")
        else:
            proposals, parse_errors = validate_plan(payload, action_vocabulary)
            errors.extend(parse_errors)
            if proposals:
                source = "llm"
    if source != "llm":
        proposals = deterministic_candidates(
            summary, alerts, [], gaps=gaps)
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


def dispatch_plan(board, client=None, registry=None, recipes_dir=None, budget=None,
                  audit_path=None, human_recent=None, dry_run=None,
                  kill=None, rank_limit=5) -> list[dict]:
    """Dispatch the top tasks' actions through the registry gate.

    Same posture as the reflex layer: a forbidden tool is skipped, and an action
    only executes when policy allows it *and* the kill switch and dry-run flags
    are off. A task's action is either a registry tool (dispatched through
    ``registry.dispatch``) or a recipe id (run through ``recipes.run_recipe_id``,
    whose own ``policy`` decides dry or live). Every attempt is audited as
    ``actor=planner``.
    """
    from smartrim import recipes
    from smartrim import registry as capability_registry

    reg = registry or capability_registry.get_default()
    recipe_ids = set(recipes.load_recipes(recipes_dir))
    budget = DISPATCH_BUDGET if budget is None else budget
    kill = _env_flag("REFLEX_KILL", True) if kill is None else kill
    dry = _env_flag("REFLEX_DRY_RUN", True) if dry_run is None else dry_run
    if human_recent is None:
        human_recent = _human_recent()
    results = []
    if reg is None and not recipe_ids:
        return results
    for task in rank(board, limit=rank_limit):
        if len(results) >= budget:
            break
        action = task.action
        if not action:
            continue
        tool_known = reg is not None and reg.knows(action)
        recipe_known = action in recipe_ids
        if not (tool_known or recipe_known):
            continue
        record = {
            "timestamp": _now(),
            # The resolved run id, never the unallocated-run sentinel: the audit
            # row names the run it belongs to, and "current-run" names nothing.
            "run_id": config.resolve_run_id() or config.RUN_ID,
            "actor": "planner",
            "task_id": task.id,
            "action": action,
            "kind": "tool" if tool_known else "recipe",
            "policy": reg.policy_for(action) if tool_known else "allow",
            "dry_run": True,
            "executed": False,
            "skipped_reason": None,
        }
        if record["policy"] == capability_registry.POLICY_FORBID:
            record["skipped_reason"] = "policy_forbidden"
        elif human_recent:
            record["skipped_reason"] = "human_window"
        elif kill:
            record["skipped_reason"] = "kill_switch"
        elif not dry:
            record["dry_run"] = False
            record["skipped_reason"] = "policy_dry_run"   # until proven otherwise
            note = "dispatched"
            if tool_known:
                outcome = reg.dispatch(action, {}, actor="planner", client=client)
                failed = bool(isinstance(outcome, dict) and outcome.get("error"))
                planned = bool(isinstance(outcome, dict) and outcome.get("dry_run"))
                record["executed"] = not (failed or planned)
                record["result"] = outcome
                note = str((outcome or {}).get("error") or "dispatched")
            else:
                run = recipes.run_recipe_id(action, client=client, actor="planner",
                                            directory=recipes_dir, registry=reg)
                record["executed"] = bool(run.get("executed"))
                record["detail"] = run.get("detail")
                note = str(run.get("detail") or "dispatched")
            if record["executed"]:
                record["skipped_reason"] = None
                task.executed = True
            # Every attempt the loop actually made is an attempt: the retry cap
            # exists so a task the sidecar keeps working on stops consuming it.
            mark_attempted(board, task.id, note=note)
        else:
            record["skipped_reason"] = "dry_run"
            if tool_known:
                record.update(reg.dispatch(action, {}, actor="planner"))
            else:
                run = recipes.run_recipe_id(action, client=client, actor="planner",
                                            dry_run=True, directory=recipes_dir,
                                            registry=reg)
                record.update({"detail": run.get("detail"),
                               "intents": run.get("intents") or []})
        results.append(record)
        _audit(record, audit_path)
    return results


def task_verdict(task: "Task") -> tuple[str | None, str]:
    """Judge a finished task. Returns ``(verdict, note)``.

    ``verdict`` is ``helped``/``failed``/``expired``, or ``None`` when the task
    is still open. The honesty rule: a gap that cleared counts as a win only if
    the sidecar actually did something — otherwise the human or the game fixed
    it, and that is not evidence for a lesson.
    """
    if task.status == STATUS_OPEN:
        return None, ""
    if task.status == STATUS_RESOLVED:
        if task.executed:
            return "helped", f"gap cleared after the sidecar ran {task.action}"
        return "expired", "resolved without a sidecar action (human or game fixed it)"
    if task.retry_count >= RETRY_CAP:
        return "failed", f"exhausted {task.retry_count} attempt(s) on {task.action}"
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
        advice_id = advice_log.log_advice(
            run_id=run_id,
            snapshot_day=day or task.day or "unknown",
            trigger="planner",
            # severity describes the *risk*, and a failed plan is a warning; a
            # resolved one is informational. The verdict itself lives in status.
            severity="warning" if verdict == "failed" else "info",            situation=f"Task {task.title}",
            actions=[{"action": task.action, "task_id": task.id,
                      "lesson_id": lid} for lid in task.lesson_ids] or
            [{"action": task.action, "task_id": task.id}],
            linked_lessons=list(task.lesson_ids),
            days_passed=task.days_passed,
            event_cause="planner task",
        )
        advice_log.update_outcome(advice_id, verdict, note)
        outcomes.apply_verdict(task.lesson_ids, verdict, run_id=run_id)
        # A task that followed a blueprint also teaches that blueprint: the same
        # arithmetic, the same caller, so a layout's confidence is earned exactly
        # like a lesson's.
        if task.blueprint_ref:
            try:
                from smartrim import blueprints as _blueprints

                _blueprints.judge(task.blueprint_ref, verdict, run_id=run_id,
                                  note=f"via task {task.id}")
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


def _human_recent() -> bool:
    from smartrim import reflex_actor

    try:
        return reflex_actor.ReflexActor()._human_recent()
    except (OSError, ValueError, TypeError, KeyError):
        return False


def _audit(record, path=None):
    """Append one planner action to the run's actions.jsonl ledger."""
    path = path or config.actions_file(create=True)
    if not path:
        return
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, "a", encoding="utf-8") as f:
        f.write(json.dumps(record, default=str) + "\n")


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


__all__ = [
    "BOARD_FILE",
    "DISPATCH_BUDGET",
    "MAX_OPEN_TASKS",
    "STATUS_EXPIRED",
    "STATUS_OPEN",
    "STATUS_RESOLVED",
    "TIER_ORDER",
    "Task",
    "action_vocabulary",
    "apply_plan",
    "board_file",
    "board_summary",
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
    "save_board",
    "top_task",
    "validate_plan",
]
