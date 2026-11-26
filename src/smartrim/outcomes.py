"""Outcome tracking: close open advice records at each daily snapshot and update lesson confidence."""

import json
import os
from datetime import datetime

try:
    from smartrim.config import BASE_DIR
except ImportError:
    BASE_DIR = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
LESSONS_FILE = os.path.join(BASE_DIR, "memory", "lessons.jsonl")


def _read_advice():
    """Read advice records via the single owner of the advice file (advice_log)."""
    from smartrim.advice_log import _read_all
    return _read_all()


def _write_advice(records):
    """Rewrite the advice file atomically via the single owner (advice_log)."""
    from smartrim.advice_log import save_atomic
    save_atomic(records)


def _read_lessons():
    if not os.path.exists(LESSONS_FILE):
        return []
    out = []
    with open(LESSONS_FILE, encoding="utf-8") as f:
        for line in f:
            line = line.strip()
            if not line:
                continue
            out.append(json.loads(line))
    return out


def _write_lessons_unlocked(lessons):
    """Write the authoritative JSONL, then best-effort refresh SQLite."""
    from smartrim.lesson_store import DEFAULT_SQLITE_PATH, JsonlLessonStore, SqliteLessonStore

    JsonlLessonStore(LESSONS_FILE)._save_all_unlocked(lessons)
    db_path = (
        os.path.splitext(LESSONS_FILE)[0] + ".sqlite"
        if os.path.join(BASE_DIR, "memory", "lessons.jsonl") != LESSONS_FILE
        else DEFAULT_SQLITE_PATH
    )
    try:
        store = SqliteLessonStore(db_path=db_path, jsonl_path=LESSONS_FILE)
        try:
            store.reindex(verbose=False)
        finally:
            store.close()
    except Exception:
        # JSONL is already durable and authoritative; retrieval can rebuild.
        pass


def _write_lessons(lessons):
    from smartrim.lesson_store import JsonlLessonStore

    with JsonlLessonStore(LESSONS_FILE).locked():
        _write_lessons_unlocked(lessons)

def _close_advice(advice, snapshot_summary):
    """Return (new_status, outcome_note) for an open advice record."""
    # Determine if the risk cleared or worsened
    threats = set()
    alerts = snapshot_summary.get("alerts", [])
    if isinstance(alerts, list):
        for a in alerts:
            threats.add(a.get("label", "").lower() if isinstance(a, dict) else str(a).lower())

    situation = (advice.get("situation") or "").lower()
    trigger_text = situation

    # Food risk (only if this advice is about food)
    if "food" in trigger_text or "meal" in trigger_text:
        food_days = snapshot_summary.get("food_days")
        if food_days is not None:
            if food_days >= 5:
                return "helped", f"food days now {food_days} (>=5)"
            if food_days < 2:
                return "failed", f"food days fell to {food_days} (<2)"
            return None, None  # still at risk

    # Medical risk (only if this advice is about medicine/health)
    if "medicine" in trigger_text or "health" in trigger_text or "injur" in trigger_text:
        med = snapshot_summary.get("medicine_count")
        if med is not None:
            min_health = snapshot_summary.get("min_health")
            injured = min_health is not None and min_health < 90
            if med == 0 and injured:
                return "failed", "medicine 0 and colonist injured"
            if med >= 5 and not injured:
                return "helped", f"medicine stock {med}, no injured colonists"
        return None, None

    # Mood risk (only if this advice is about mood)
    if "mood" in trigger_text:
        min_mood = snapshot_summary.get("min_mood")
        if min_mood is not None:
            if min_mood < 20:
                return "failed", f"min mood fell to {min_mood} (<20)"
            if min_mood >= 35:
                return "helped", f"min mood now {min_mood} (>=35)"
            return None, None  # still at risk

    # If no risk signal matches, the advice may be expired
    still_relevant = False
    for t in threats:
        if t and t in trigger_text:
            still_relevant = True
            break
    if not still_relevant:
        food_days = snapshot_summary.get("food_days")
        min_mood = snapshot_summary.get("min_mood")
        if (food_days is None or food_days >= 5) and (min_mood is None or min_mood >= 35):
            return "expired", "risk cleared, trigger no longer applies"

    return None, None  # stays open


def _days_passed(snapshot_summary) -> int | None:
    """Current in-game day from a snapshot summary, or None when unknown."""
    try:
        return int(snapshot_summary.get("days_passed"))
    except (TypeError, ValueError, AttributeError):
        return None


def _apply_verdict_counters(record, verdict, run_id=None):
    """Move one record's counters and confidence for a decided verdict.

    The single place that math lives, and deliberately record-shaped rather than
    lesson-shaped: ``close_outcomes`` (advice verdicts),
    ``tasks.close_board_outcomes`` (board verdicts) and
    ``blueprints.apply_blueprint_verdict`` (layout outcome) all come through
    here, so a confidence means the same thing whichever layer earned it.
    """
    if verdict == "helped":
        record["times_helped"] = record.get("times_helped", 0) + 1
        record["confidence"] = round(min(1.0, record.get("confidence", 0.3) + 0.1), 2)
    elif verdict == "failed":
        record["times_failed"] = record.get("times_failed", 0) + 1
        record["confidence"] = round(max(0.0, record.get("confidence", 0.3) - 0.15), 2)
        if record.get("times_failed", 0) >= 3 and record.get(
            "times_failed", 0
        ) > record.get("times_helped", 0):
            record["status"] = "needs_review"
    else:
        return
    record["times_applied"] = record.get("times_applied", 0) + 1
    record["last_updated"] = datetime.now().strftime("%Y-%m-%d")
    if run_id:
        runs = record.get("source_runs") or []
        if run_id not in runs:
            runs.append(run_id)
            record["source_runs"] = runs


def apply_verdict(linked_lessons, verdict, run_id=None, application_id=None) -> bool:
    from smartrim.lesson_store import JsonlLessonStore

    with JsonlLessonStore(LESSONS_FILE).locked():
        return _apply_verdict_unlocked(linked_lessons, verdict, run_id, application_id)


def _apply_verdict_unlocked(linked_lessons, verdict, run_id=None, application_id=None) -> bool:
    """Apply one judged verdict to the lessons it came from.

    Only ``helped``/``failed`` move counters; inconclusive verdicts ("expired",
    "resolved without a sidecar action") are recorded on the advice or task
    record and never touch a lesson, so ``times_applied`` counts judged advice
    rather than retrieval frequency. Returns True when a lesson changed.
    """
    if verdict not in ("helped", "failed"):
        return False
    lessons = _read_lessons()
    lesson_map = {lesson["id"]: lesson for lesson in lessons}
    changed = False
    for lid in linked_lessons or []:
        lesson = lesson_map.get(lid)
        if not lesson:
            continue
        applied_ids = lesson.get("_verdict_ids")
        if not isinstance(applied_ids, list):
            applied_ids = []
        if application_id and application_id in applied_ids:
            continue
        _apply_verdict_counters(lesson, verdict, run_id)
        if application_id:
            applied_ids.append(application_id)
            lesson["_verdict_ids"] = applied_ids
        changed = True
    if changed:
        _write_lessons_unlocked(list(lesson_map.values()))
    return changed


def close_outcomes(snapshot_summary, run_id=None):
    from smartrim import advice_log
    from smartrim.lesson_store import JsonlLessonStore

    # Lock order is always advice -> lessons. The advice transaction publishes
    # only after the idempotent lesson commit succeeds.
    with advice_log.transaction() as records, JsonlLessonStore(LESSONS_FILE).locked():
        return _close_outcomes_unlocked(snapshot_summary, run_id, records)


def _close_outcomes_unlocked(snapshot_summary, run_id=None, records=None):
    """Close open advice records and update lesson confidence. Idempotent.

    Order matters: records are judged (helped/failed/expired) *first* at each
    day roll, and only then are still-undecidable records aged out. Expiry
    prefers in-game days when the record and the snapshot both carry
    ``days_passed``. Only helped/failed verdicts touch lesson counters —
    expiry and other inconclusive closures update the advice record alone,
    so ``times_applied`` counts judged advice, not retrieval frequency.
    """
    days_passed = _days_passed(snapshot_summary)

    records = records if records is not None else _read_advice()
    lessons = _read_lessons()
    lesson_map = {lesson["id"]: lesson for lesson in lessons}

    changed = False
    lessons_changed = False
    for rec in records:
        if rec.get("status") not in ("open", "applied"):
            continue
        if run_id and rec.get("run_id") != run_id:
            continue
        new_status, note = _close_advice(rec, snapshot_summary)
        if new_status is None:
            continue
        rec["status"] = new_status
        if note:
            rec["outcome_note"] = note
        changed = True

        # A verdict is required to learn anything. Inconclusive closures
        # (e.g. "expired" = risk cleared before a decision could be made)
        # are recorded on the advice record and never touch lessons.
        if new_status not in ("helped", "failed"):
            continue

        # A lesson is applied as soon as a verdict is recorded. Record that
        # touch so lineage is complete, and move the counters through the one
        # helper every layer shares.
        effective_run_id = run_id or rec.get("run_id")
        application_id = f"advice:{rec.get('advice_id')}:{new_status}"
        for lid in rec.get("linked_lessons") or []:
            lesson = lesson_map.get(lid)
            if not lesson:
                continue
            applied_ids = lesson.get("_verdict_ids")
            if not isinstance(applied_ids, list):
                applied_ids = []
            if application_id in applied_ids:
                continue
            _apply_verdict_counters(lesson, new_status, effective_run_id)
            applied_ids.append(application_id)
            lesson["_verdict_ids"] = applied_ids
            lessons_changed = True

    # Judge everything decidable first; only then age out the undecidable —
    # inline, on the same in-memory records, so the single atomic write below
    # carries both the verdicts and the expiries.
    from smartrim.advice_log import expiry_matches, expiry_thresholds

    now = datetime.now()
    wall, game = expiry_thresholds()
    for rec in records:
        if run_id and rec.get("run_id") != run_id:
            continue
        if not expiry_matches(rec, now=now, wall_days=wall, game_days=game,
                              current_days_passed=days_passed):
            continue
        rec["status"] = "expired"
        if days_passed is not None and rec.get("days_passed") is not None:
            rec["outcome_note"] = f"auto-expired: no outcome recorded within {game:g} in-game day(s)"
        else:
            rec["outcome_note"] = f"auto-expired: no outcome recorded within {wall:g} day(s)"
        changed = True

    if lessons_changed:
        _write_lessons_unlocked(list(lesson_map.values()))

    return changed


if __name__ == "__main__":
    import sys

    if len(sys.argv) < 2:
        print("Usage: outcomes.py <snapshot.json> [run_id]")
        sys.exit(0)
    snap = json.load(open(sys.argv[1]))
    summary = snap.get("summary", snap)
    rid = sys.argv[2] if len(sys.argv) > 2 else None
    changed = close_outcomes(summary, run_id=rid)
    print("changed:", changed)
