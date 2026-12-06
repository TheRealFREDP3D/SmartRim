"""Append-only advice ledger with serialized, atomic mutations."""

import contextlib
import json
import os
import threading
import uuid
from datetime import datetime, timedelta

from smartrim import config
from smartrim.file_lock import exclusive_lock

ADVICE_DIR: str | None = None
ADVICE_FILE: str | None = None
_LOCK = threading.RLock()


def _advice_path(create: bool = False) -> str | None:
    if ADVICE_FILE:
        return ADVICE_FILE
    if ADVICE_DIR:
        return os.path.join(ADVICE_DIR, "advice.jsonl")
    return config.advice_file(create=create)


def _ensure_dir():
    path = _advice_path(create=True)
    if path:
        os.makedirs(os.path.dirname(path), exist_ok=True)


def new_advice_id():
    return "adv-" + datetime.now().strftime("%Y%m%d-%H%M%S") + "-" + uuid.uuid4().hex[:6]


def _read_all_path_unlocked(path):
    if not path or not os.path.exists(path):
        return []
    out = []
    with open(path, encoding="utf-8") as f:
        for line in f:
            line = line.strip()
            if line:
                out.append(json.loads(line))
    return out


def _read_all_unlocked():
    return _read_all_path_unlocked(_advice_path())


def _read_all():
    """Read every advice record under the same lock used by writers."""
    path = _advice_path()
    if not path:
        return []
    with _LOCK, exclusive_lock(path + ".lock", timeout=5):
        return _read_all_unlocked()


def log_advice(run_id, snapshot_day, trigger, severity, situation, actions,
               risks=None, watch_next=None, linked_lessons=None, reflex_name=None,
               auto_paused=False, llm_model=None, context_tokens=None, event_cause=None,
               days_passed=None, advice_id=None):
    """Append one advice record, optionally using a deterministic id.

    Deterministic ids make planner outcome logging replay-safe: a crash after
    the append but before the board save reuses the existing row on retry.
    """
    _ensure_dir()
    path = _advice_path()
    if not path:
        return None
    advice_id = advice_id or new_advice_id()
    record = {
        "advice_id": advice_id,
        "run_id": run_id,
        "timestamp": datetime.now().isoformat(),
        "snapshot_day": snapshot_day,
        "trigger": trigger,
        "reflex_name": reflex_name,
        "severity": severity,
        "status": "open",
        "outcome_note": None,
        "situation": situation,
        "risks": risks or [],
        "actions": actions,
        "watch_next": watch_next or [],
        "linked_lessons": linked_lessons or [],
        "auto_paused": auto_paused,
        "llm_model": llm_model,
        "context_tokens": context_tokens,
        "event_cause": event_cause,
        "days_passed": days_passed,
    }
    with _LOCK, exclusive_lock(path + ".lock", timeout=5):
        records = _read_all_unlocked()
        if any(rec.get("advice_id") == advice_id for rec in records):
            return advice_id
        _atomic_write_jsonl(path, [*records, record])
    return advice_id


def read_advice(run_id=None, status=None):
    return [
        rec for rec in _read_all()
        if (not run_id or rec.get("run_id") == run_id)
        and (not status or rec.get("status") == status)
    ]


def find_advice_by_id(advice_id):
    return next((rec for rec in _read_all() if rec.get("advice_id") == advice_id), None)


def _atomic_write_jsonl(path, records):
    from smartrim.schema_validation import validate_records

    records = list(records)
    validate_records(records, "advice")
    os.makedirs(os.path.dirname(path) or ".", exist_ok=True)
    tmp = f"{path}.{os.getpid()}.{uuid.uuid4().hex[:8]}.tmp"
    try:
        with open(tmp, "w", encoding="utf-8") as f:
            for rec in records:
                f.write(json.dumps(rec, default=str) + "\n")
            f.flush()
            os.fsync(f.fileno())
        os.replace(tmp, path)
    finally:
        with contextlib.suppress(OSError):
            os.remove(tmp)


@contextlib.contextmanager
def transaction(path=None, *, write=True):
    """Hold the advice lock across one complete read/modify/replace transaction."""
    path = path or _advice_path(create=True)
    if not path:
        yield []
        return
    with _LOCK, exclusive_lock(path + ".lock", timeout=5):
        records = _read_all_path_unlocked(path)
        yield records
        if write:
            _atomic_write_jsonl(path, records)


def save_atomic_at(path, records):
    """Atomically replace an arbitrary advice file."""
    _atomic_write_jsonl(path, records)


def save_atomic(records):
    path = _advice_path(create=True)
    if not path:
        return
    with _LOCK, exclusive_lock(path + ".lock", timeout=5):
        _atomic_write_jsonl(path, records)


def _mutate(predicate, mutator):
    path = _advice_path(create=True)
    if not path:
        return []
    with _LOCK, exclusive_lock(path + ".lock", timeout=5):
        records = _read_all_unlocked()
        changed = []
        for rec in records:
            if predicate(rec):
                mutator(rec)
                changed.append(rec)
        if changed:
            _atomic_write_jsonl(path, records)
        return changed


def update_outcome(advice_id, status, outcome_note=None):
    def _set(rec):
        rec["status"] = status
        if outcome_note is not None:
            rec["outcome_note"] = outcome_note

    return bool(_mutate(lambda rec: rec.get("advice_id") == advice_id, _set))


RATING_OUTCOME_SIGNALS = {
    "yes": "positive",
    "helpful": "positive",
    "no": "negative",
    "harmful": "negative",
    "not_sure": "neutral",
    "neutral": "neutral",
    "later": "deferred",
}


def set_fact_check(advice_id, rating, *, note=None, evidence=None, task_id=None,
                   state=None, outcome_note=None, checked_at=None):
    """Persist a player fact-check rating as evidence (no live lesson mutation)."""
    rating_norm = str(rating).strip().lower() if rating is not None else None
    if rating_norm == "":
        rating_norm = None
    signal = RATING_OUTCOME_SIGNALS.get(rating_norm)

    def _set(rec):
        if state:
            rec["status"] = state
        elif rating_norm in {"yes", "helpful"}:
            rec["status"] = "resolved"
        elif rating_norm in {"no", "harmful"}:
            rec["status"] = "unrelated"
        elif rating_norm in {"not_sure", "neutral"}:
            rec["status"] = "resolved"  # closed as unverified; outcome_signal stays neutral
        # "later"/deferred keeps current status (usually verify_pending).
        if rating_norm is not None:
            rec["rating"] = rating_norm
        if note is not None:
            rec["rating_note"] = note
        if evidence is not None:
            rec["resolution_evidence"] = evidence
        if task_id is not None:
            rec["task_id"] = task_id
        if signal is not None:
            rec["outcome_signal"] = signal
        if outcome_note is not None:
            rec["outcome_note"] = outcome_note
        elif rating_norm in {"not_sure", "neutral"}:
            rec["outcome_note"] = "fact_check:not_sure (unverified)"
        elif rating_norm == "later":
            rec["outcome_note"] = "fact_check:later (deferred)"
        rec["fact_checked_at"] = checked_at or datetime.now().isoformat()

    return bool(_mutate(lambda rec: rec.get("advice_id") == advice_id, _set))


def set_event_cause(advice_id, cause):
    def _set(rec):
        rec["event_cause"] = cause
        rec["event_cause_source"] = "human"

    return bool(_mutate(lambda rec: rec.get("advice_id") == advice_id, _set))


def set_cause_matching(run_id, needle, cause):
    needle_low = str(needle).lower()

    def _matches(rec):
        return rec.get("run_id") == run_id and needle_low in str(rec.get("situation", "")).lower()

    def _set(rec):
        rec["event_cause"] = cause
        rec["event_cause_source"] = "human"

    return len(_mutate(_matches, _set))


def _parse_ts(value):
    try:
        return datetime.fromisoformat(str(value))
    except (TypeError, ValueError):
        return None


def _record_days_passed(rec):
    try:
        return int(rec["days_passed"])
    except (KeyError, TypeError, ValueError):
        return None


def expiry_matches(rec, *, now, wall_days, game_days, current_days_passed):
    if rec.get("status") != "open":
        return False
    if current_days_passed is not None:
        rec_days = _record_days_passed(rec)
        if rec_days is not None:
            return (current_days_passed - rec_days) > game_days
    ts = _parse_ts(rec.get("timestamp"))
    return ts is not None and ts < now - timedelta(days=wall_days)


def expiry_thresholds(max_age_days=None):
    wall = max_age_days if max_age_days is not None else float(os.getenv("ADVICE_EXPIRE_DAYS", "7.0"))
    game = float(os.getenv("ADVICE_EXPIRE_IN_GAME_DAYS", "3.0"))
    return wall, game


def expire_stale(max_age_days: float | None = None, now: datetime | None = None,
                 current_days_passed: int | None = None, run_id=None) -> int:
    now = now or datetime.now()
    wall, game = expiry_thresholds(max_age_days)

    def _matches(rec):
        return (not run_id or rec.get("run_id") == run_id) and expiry_matches(
            rec, now=now, wall_days=wall, game_days=game,
            current_days_passed=current_days_passed,
        )

    def _expire(rec):
        rec["status"] = "expired"
        if current_days_passed is not None and _record_days_passed(rec) is not None:
            rec["outcome_note"] = f"auto-expired: no outcome recorded within {game:g} in-game day(s)"
        else:
            rec["outcome_note"] = f"auto-expired: no outcome recorded within {wall:g} day(s)"

    return len(_mutate(_matches, _expire))


def find_open_duplicate(run_id, situation):
    for rec in read_advice(run_id=run_id, status="open"):
        if rec.get("situation") == situation:
            return rec.get("advice_id")
    return None


if __name__ == "__main__":
    import sys

    if len(sys.argv) < 2:
        print("Usage: advice_log.py list [run_id] | update <advice_id> <status> [note] "
              "| cause <advice_id> <text> | cause-match <run_id> <substring> <text> "
              "| expire [days]")
        sys.exit(0)
    cmd = sys.argv[1]
    if cmd == "list":
        rid = sys.argv[2] if len(sys.argv) > 2 else None
        for rec in read_advice(run_id=rid):
            print(rec["advice_id"], rec["trigger"], rec["severity"], rec["status"],
                  "-", rec["situation"][:60])
    elif cmd == "update":
        print("updated:", update_outcome(sys.argv[2], sys.argv[3],
                                          " ".join(sys.argv[4:]) or None))
    elif cmd == "cause":
        print("cause set:", set_event_cause(sys.argv[2], " ".join(sys.argv[3:])))
    elif cmd == "cause-match":
        print("records changed:", set_cause_matching(sys.argv[2], sys.argv[3],
                                                      " ".join(sys.argv[4:])))
    elif cmd == "expire":
        days = float(sys.argv[2]) if len(sys.argv) > 2 else 3.0
        print("records expired:", expire_stale(days))
