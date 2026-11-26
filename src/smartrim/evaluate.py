"""Evaluation harness for Phase 2.

Reads run-end markers, the advice log, and that run's snapshots. Prints one
summary row per run. Comparison is descriptive only (medians and ranges).
With n=3 per arm this is a first signal, not a significance test.

Usage:
    evaluate.py summarize [--runs-dir runtime] [--write runtime/eval-YYYY-MM-DD.md]
    evaluate.py compare  --runs <id> <id> ... [--write memory/eval-YYYY-MM-DD.md]
"""

import argparse
import glob
import json
import os
import re
import statistics
from datetime import date

try:
    from smartrim import config
    from smartrim.config import BASE_DIR
except ImportError:
    config = None
    BASE_DIR = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))

try:
    from smartrim import runmarker as _runmarker

    def _is_inconclusive(marker):
        return _runmarker.is_inconclusive(marker)
except ImportError:  # pragma: no cover - evaluate must work without runmarker
    def _is_inconclusive(marker):
        if not isinstance(marker, dict):
            return True
        reason = str(marker.get("stop_reason") or "").strip()
        return reason not in ("run_length", "colony_death")

try:
    from smartrim.protocol import protocol_matches as _protocol_matches
except ImportError:  # pragma: no cover
    def _protocol_matches(marker):
        return False

SUMMARY_KEYS = [
    "run_id",
    "arm",
    "days_survived",
    "colonists_alive_day10",
    "lowest_mood",
    "downed_events",
    "break_events",
    "first_low_food_day",
    "first_medicine_day",
    "urgent_alerts",
    "auto_pauses",
    "advice_helped",
    "advice_failed",
    "advice_ignored",
]

# Game-alert phrases. "medical treatment" is an injury alert, not a shortage.
_FOOD_PHRASES = ("low food", "food stock low", "need food", "starvation", "starving")
_MED_PHRASES = ("medicine stock low", "need medicine", "no medicine", "medicine low", "medicine shortage")
_BREAK_PHRASES = ("mental break", "berserk", "catatonic", "sad wander", "murderous rage", "gave up")


def _load_json(path):
    with open(path, encoding="utf-8") as fh:
        return json.load(fh)


def _validated_run_id(run_id) -> str:
    if config is not None:
        return config.validate_run_id(run_id)
    value = str(run_id)
    if not value or value in (".", "..") or "/" in value or "\\" in value:
        raise ValueError(f"invalid run id: {run_id!r}")
    return value


def _load_marker(path):
    if not path or not os.path.isfile(path):
        return None
    try:
        marker = _load_json(path)
    except (OSError, json.JSONDecodeError):
        return None
    return marker if isinstance(marker, dict) else None


def _archive_fallback_id(name):
    return re.sub(r"-\d{8}-\d{6}$", "", name)


def _locations_in_root(root, *, archived=False):
    try:
        names = sorted(os.listdir(root))
    except OSError:
        return []
    locations = []
    seen = set()

    def add(path, marker_path, fallback):
        if not _path_within(marker_path, [root]):
            return
        marker = _load_marker(marker_path)
        if marker is None:
            return
        try:
            run_id = _validated_run_id(marker.get("run_id") or fallback)
        except ValueError:
            return
        if run_id in seen:
            return
        if os.path.isdir(path):
            record_dir = path
        else:
            candidate = os.path.join(root, run_id)
            record_dir = candidate if os.path.isdir(candidate) else root
        seen.add(run_id)
        locations.append((run_id, record_dir, marker_path, marker, archived))

    # Directory markers are authoritative when a legacy root marker also exists.
    for name in names:
        path = os.path.join(root, name)
        if os.path.isdir(path) and _path_within(path, [root]):
            fallback = _archive_fallback_id(name) if archived else name
            add(path, os.path.join(path, "end.json"), fallback)
    for name in names:
        if name.endswith(".end.json"):
            path = os.path.join(root, name)
            add(path, path, name[:-len(".end.json")])
    return locations


def _iter_run_records(runs_dir):
    """Return live and archived run records, preferring a live copy on duplicates."""
    records = {}
    archived_root = os.path.join(runs_dir, "archive")
    for record in _locations_in_root(archived_root, archived=True):
        records.setdefault(record[0], record)
    for record in _locations_in_root(runs_dir):
        if record[0] in ("control", "archive"):
            continue
        records[record[0]] = record
    return [records[run_id] for run_id in sorted(records)]


def _find_run_record(runs_dir, run_id):
    run_id = _validated_run_id(run_id)
    for record in _iter_run_records(runs_dir):
        if record[0] == run_id:
            return record
    return None


def _load_end_marker(runs_dir, run_id, marker_path=None):
    """Run-end marker from the live tree or runtime/archive/ (legacy supported)."""
    if marker_path:
        return _load_marker(marker_path)
    record = _find_run_record(runs_dir, run_id)
    return record[3] if record else None


def _load_advice(advice_file, run_id):
    if not advice_file or not os.path.exists(advice_file):
        return []
    out = []
    try:
        with open(advice_file, encoding="utf-8") as fh:
            for line in fh:
                line = line.strip()
                if not line:
                    continue
                try:
                    rec = json.loads(line)
                except json.JSONDecodeError:
                    continue
                if isinstance(rec, dict) and rec.get("run_id") == run_id:
                    out.append(rec)
    except OSError:
        return []
    return out


def _path_within(path, roots):
    if not path or not isinstance(path, (str, os.PathLike)):
        return False
    realpath = config._normalized_realpath if config is not None else os.path.realpath
    candidate = realpath(path)
    for root in roots:
        if not root:
            continue
        try:
            real_root = realpath(root)
            common = os.path.commonpath((real_root, candidate))
            if os.path.normcase(common) == os.path.normcase(real_root):
                return True
        except ValueError:
            continue
    return False


def _has_snapshots(path):
    return bool(
        path
        and os.path.isdir(path)
        and (
            glob.glob(os.path.join(path, "day-*.json"))
            or glob.glob(os.path.join(path, "end-day-*.json"))
        )
    )


def resolve_snapshots_dir(run_id, marker=None, snapshots_root=None, run_dir=None, runs_dir=None):
    """Resolve live/archived snapshots without trusting stale or escaping marker paths."""
    nested = ""
    if run_id is not None:
        run_id = _validated_run_id(run_id)
    if run_dir:
        actual = os.path.join(run_dir, "snapshots")
        if _path_within(actual, [run_dir]) and _has_snapshots(actual):
            return actual
    if snapshots_root:
        nested = os.path.join(snapshots_root, str(run_id)) if run_id else snapshots_root
    elif config is not None:
        try:
            nested = config.snapshots_dir(run_id) or ""
        except ValueError:
            nested = ""
    else:  # pragma: no cover
        nested = os.path.join(BASE_DIR, "runtime", str(run_id), "snapshots")
    allowed = [snapshots_root]
    if run_dir and os.path.isdir(run_dir):
        allowed.append(run_dir)
    else:
        allowed.extend([runs_dir, config.RUNTIME_DIR if config is not None else None])
    marker_dir = (marker or {}).get("snapshots_dir")
    if _path_within(marker_dir, allowed) and os.path.isdir(marker_dir):
        return marker_dir
    if run_dir and os.path.isdir(run_dir):
        nested_roots = [snapshots_root]
    else:
        nested_roots = [snapshots_root, runs_dir, config.RUNTIME_DIR if config is not None else None]
    if _path_within(nested, nested_roots) and _has_snapshots(nested):
        return nested
    final = (marker or {}).get("final_snapshot")
    if _path_within(final, allowed) and os.path.isfile(final):
        parent = os.path.dirname(final)
        if os.path.isdir(parent):
            return parent
    return nested


def _snapshot_data_sort_key(data, path):
    timestamp = str(data.get("timestamp") or "")
    status = data.get("status") if isinstance(data.get("status"), dict) else {}
    summary = data.get("summary") if isinstance(data.get("summary"), dict) else {}
    dp = status.get("daysPassed")
    if dp is None:
        dp = summary.get("days_passed")
    try:
        day = int(dp)
    except (TypeError, ValueError):
        day_label = summary.get("day") or data.get("day") or ""
        match = re.search(r"(\d+)", str(day_label))
        try:
            day = int(match.group(1)) if match else 9999
        except (TypeError, ValueError):
            day = 9999
    is_final = os.path.basename(path).startswith("end-day-")
    return (day, timestamp, 1 if is_final else 0, path)


def _snapshot_sort_key(path):
    try:
        data = _load_json(path)
    except (json.JSONDecodeError, OSError):
        return (9999, "", 0, path)
    if not isinstance(data, dict):
        return (9999, "", 0, path)
    return _snapshot_data_sort_key(data, path)


def _load_snapshots(snapshots_dir):
    """Daily stills plus the single newest final end-day still, in game order."""
    if not snapshots_dir or not os.path.isdir(snapshots_dir):
        return []
    paths = (
        glob.glob(os.path.join(snapshots_dir, "day-*.json"))
        + glob.glob(os.path.join(snapshots_dir, "end-day-*.json"))
    )
    daily = [p for p in paths if not os.path.basename(p).startswith("end-day-")]
    finals = [p for p in paths if os.path.basename(p).startswith("end-day-")]
    snaps = []
    for path in sorted(daily, key=_snapshot_sort_key):
        try:
            snap = _load_json(path)
        except (json.JSONDecodeError, OSError):
            continue
        if isinstance(snap, dict):
            snap["_file"] = os.path.basename(path)
            snaps.append(snap)
    if finals:
        path = max(finals, key=_snapshot_sort_key)
        try:
            final = _load_json(path)
        except (json.JSONDecodeError, OSError):
            final = None
        if isinstance(final, dict):
            final["_file"] = os.path.basename(path)
            snaps.append(final)
    return snaps


def _load_reflex_snapshots(snapshots_dir):
    if not snapshots_dir or not os.path.isdir(snapshots_dir):
        return []
    snaps = []
    for path in sorted(glob.glob(os.path.join(snapshots_dir, "reflex-*.json")),
                       key=_snapshot_sort_key):
        try:
            snap = _load_json(path)
        except (json.JSONDecodeError, OSError):
            continue
        if isinstance(snap, dict):
            snap["_file"] = os.path.basename(path)
            snaps.append(snap)
    return snaps


def _summary(snap):
    summary = snap.get("summary")
    return summary if isinstance(summary, dict) else {}


def _days_passed(snap):
    status = snap.get("status")
    if isinstance(status, dict) and status.get("daysPassed") is not None:
        return status.get("daysPassed")
    return _summary(snap).get("days_passed")


def _day_label(snap):
    summary = _summary(snap)
    return summary.get("day") or snap.get("day")


def _is_day10(snap):
    """Day 10 of the protocol window: daysPassed == 10, or a '10th' date label.

    daysPassed starts at 0 on Day 1, so 10 means ten days have elapsed and the
    Day-10 state is on disk. The end marker (daysPassed 11) is the window close,
    used only as a fallback.
    """
    passed = _days_passed(snap)
    try:
        if passed is not None and int(passed) == 10:
            return True
    except (TypeError, ValueError):
        pass
    label = str(_day_label(snap) or "")
    return bool(re.match(r"^10(?:th|\b)", label))


def _colonists_alive(snap):
    summary = _summary(snap)
    if summary.get("colonist_count") is not None:
        return summary.get("colonist_count")
    status = snap.get("status")
    if isinstance(status, dict):
        return status.get("colonistCount")
    return None


def _alert_texts(snap):
    texts = []
    summary = _summary(snap)
    for item in summary.get("alerts") or []:
        if isinstance(item, dict):
            texts.append(str(item.get("label") or item.get("message") or ""))
        else:
            texts.append(str(item))
    alerts = snap.get("alerts")
    if isinstance(alerts, dict):
        for item in alerts.get("activeAlerts") or []:
            if isinstance(item, dict):
                texts.append(str(item.get("label") or item.get("message") or ""))
            else:
                texts.append(str(item))
    elif isinstance(alerts, list):
        for item in alerts:
            if isinstance(item, dict):
                texts.append(str(item.get("label") or item.get("message") or ""))
            else:
                texts.append(str(item))
    return [text for text in texts if text]


def _first_day(snaps, predicate):
    for snap in snaps:
        if any(predicate(text.lower()) for text in _alert_texts(snap)):
            return _day_label(snap)
    return None


def _is_food(text):
    return any(phrase in text for phrase in _FOOD_PHRASES)


def _is_medicine(text):
    return any(phrase in text for phrase in _MED_PHRASES)


def _is_break(text):
    return any(phrase in text for phrase in _BREAK_PHRASES)


def _downed_names(snap):
    names = set()
    for item in _summary(snap).get("downed") or []:
        name = item.get("name") if isinstance(item, dict) else item
        if name:
            names.add(name)
    wrap = snap.get("colonists") or {}
    colonists = (wrap.get("colonists") or []) if isinstance(wrap, dict) else []
    for colonist in colonists:
        if isinstance(colonist, dict) and colonist.get("downed") and colonist.get("name"):
            names.add(colonist["name"])
    return names


def _event_metrics(snapshots):
    """Count incident onsets, not unique pawns or repeated daily observations."""
    downed_events = 0
    break_events = 0
    previous_downed = set()
    previous_breaks = set()
    for snap in snapshots:
        current_downed = _downed_names(snap)
        downed_events += len(current_downed - previous_downed)
        current_breaks = {
            text.strip().lower()
            for text in _alert_texts(snap)
            if _is_break(text.lower())
        }
        break_events += len(current_breaks - previous_breaks)
        previous_downed = current_downed
        previous_breaks = current_breaks
    return downed_events, break_events


def _arm(marker, run_id=None):
    if config is not None:
        return config.normalize_arm(
            (marker or {}).get("arm"),
            observe_only=(marker or {}).get("observe_only"),
            run_id=run_id,
        )
    arm = str((marker or {}).get("arm") or "").lower()
    if arm in ("on", "off", "reflex"):
        return arm
    if (marker or {}).get("observe_only") is True:
        return "off"
    if (marker or {}).get("observe_only") is False:
        return "on"
    return "unknown"


def _marker_count(marker, key):
    value = (marker or {}).get(key)
    if isinstance(value, bool):
        return None
    try:
        number = int(value)
    except (TypeError, ValueError):
        return None
    return number if number >= 0 else None


def summarize_run(run_id, runs_dir, advice_file, snapshots_root=None, *,
                  run_dir=None, marker_path=None):
    run_id = _validated_run_id(run_id)
    if run_dir is None or marker_path is None:
        record = _find_run_record(runs_dir, run_id)
        if record:
            run_dir = run_dir or record[1]
            marker_path = marker_path or record[2]
    marker = _load_end_marker(runs_dir, run_id, marker_path)
    if not advice_file:
        if run_dir:
            candidate = os.path.join(run_dir, "advice.jsonl")
            advice_file = candidate if _path_within(candidate, [run_dir]) else None
        elif config is not None:
            advice_file = config.advice_file(run_id)
    advice = _load_advice(advice_file, run_id)
    snapshots_dir = resolve_snapshots_dir(
        run_id, marker, snapshots_root, run_dir=run_dir, runs_dir=runs_dir,
    )
    snaps = _load_snapshots(snapshots_dir)
    reflex = _load_reflex_snapshots(snapshots_dir)
    observed = sorted(
        [*snaps, *reflex],
        key=lambda snap: _snapshot_sort_key(os.path.join(snapshots_dir, snap["_file"])),
    )

    days_survived = marker.get("days_passed") if marker else None
    day10 = next((snap for snap in snaps if _is_day10(snap)), None)
    end_snap = snaps[-1] if snaps else None
    allowed_final_roots = [run_dir, snapshots_root]
    if not run_dir or not os.path.isdir(run_dir):
        allowed_final_roots.extend([runs_dir, config.RUNTIME_DIR if config is not None else None])
    final_path = (marker or {}).get("final_snapshot")
    if _path_within(final_path, allowed_final_roots) and os.path.isfile(final_path):
        try:
            marked_final = _load_json(final_path)
            if isinstance(marked_final, dict):
                end_snap = marked_final
        except (json.JSONDecodeError, OSError):
            pass
    colonists = _colonists_alive(day10) if day10 is not None else _colonists_alive(end_snap or {})

    lowest_mood = None
    for snap in observed:
        mood = _summary(snap).get("min_mood")
        if (
            isinstance(mood, (int, float))
            and not isinstance(mood, bool)
            and (lowest_mood is None or mood < lowest_mood)
        ):
            lowest_mood = mood
    downed_events, break_events = _event_metrics(observed)

    helped = sum(1 for rec in advice if rec.get("status") == "helped")
    failed = sum(1 for rec in advice if rec.get("status") == "failed")
    ignored = sum(1 for rec in advice if rec.get("status") in ("open", "dismissed", "expired"))
    arm = _arm(marker, run_id)
    marker_pauses = _marker_count(marker, "auto_pauses")
    if arm in ("off", "reflex"):
        auto_pauses = 0
    elif marker_pauses is not None:
        auto_pauses = marker_pauses
    else:
        auto_pauses = sum(1 for rec in advice if rec.get("auto_paused") is True)
    urgent = _marker_count(marker, "urgent_alerts")
    if urgent is None:
        urgent = sum(1 for rec in advice if rec.get("severity") == "urgent")

    return {
        "run_id": run_id,
        "arm": arm,
        "days_survived": days_survived,
        "colonists_alive_day10": colonists,
        "lowest_mood": lowest_mood,
        "downed_events": downed_events,
        "break_events": break_events,
        "first_low_food_day": _first_day(observed, _is_food),
        "first_medicine_day": _first_day(observed, _is_medicine),
        "urgent_alerts": urgent,
        "auto_pauses": auto_pauses,
        "advice_helped": helped,
        "advice_failed": failed,
        "advice_ignored": ignored,
        "advice_total": len(advice),
        "has_end_marker": marker is not None,
        "stop_reason": marker.get("stop_reason") if marker else None,
        "inconclusive": _is_inconclusive(marker),
        "protocol_ok": bool(marker) and not _is_inconclusive(marker) and _protocol_matches(marker),
    }


def _numbers(rows, key):
    return [row[key] for row in rows if isinstance(row.get(key), (int, float))]


def _median_range(values):
    if not values:
        return None
    mid = statistics.median(values)
    if isinstance(mid, float) and mid.is_integer():
        mid = int(mid)
    return {"median": mid, "min": min(values), "max": max(values), "n": len(values)}


def arm_summary(rows):
    """Descriptive medians and ranges. No significance test."""
    out = {}
    for arm in ("on", "off", "reflex"):
        group = [row for row in rows if row.get("arm") == arm]
        out[arm] = {
            "n": len(group),
            "days_survived": _median_range(_numbers(group, "days_survived")),
            "colonists_alive_day10": _median_range(_numbers(group, "colonists_alive_day10")),
            "lowest_mood": _median_range(_numbers(group, "lowest_mood")),
            "urgent_alerts": _median_range(_numbers(group, "urgent_alerts")),
            "auto_pauses": _median_range(_numbers(group, "auto_pauses")),
            "advice_helped": _median_range(_numbers(group, "advice_helped")),
            "advice_failed": _median_range(_numbers(group, "advice_failed")),
            "advice_ignored": _median_range(_numbers(group, "advice_ignored")),
        }
    return out


def format_table(rows):
    if not rows:
        return "No runs."
    keys = SUMMARY_KEYS
    widths = {key: max(len(key), max(len(_cell(row.get(key))) for row in rows)) for key in keys}
    header = " | ".join(key.ljust(widths[key]) for key in keys)
    lines = [header, "-" * len(header)]
    for row in rows:
        lines.append(" | ".join(_cell(row.get(key)).ljust(widths[key]) for key in keys))
    return "\n".join(lines)


def _cell(value):
    return "-" if value is None else str(value)


def _fmt_range(stat):
    if not stat:
        return "-"
    return f"{stat['median']} ({stat['min']}-{stat['max']}, n={stat['n']})"


def format_arm_summary(summary):
    lines = [
        "Arm comparison (median, min-max). Descriptive only; no significance test.",
    ]
    for arm in ("on", "off", "reflex"):
        block = summary.get(arm) or {}
        n = block.get("n", 0)
        note = "" if n >= 3 else "  ** fewer than 3 runs — not enough for the planned comparison **"
        lines.append(f"arm={arm} n={n}{note}")
        if n == 0:
            continue
        lines.append(f"  days_survived: {_fmt_range(block.get('days_survived'))}")
        lines.append(f"  colonists_alive_day10: {_fmt_range(block.get('colonists_alive_day10'))}")
        lines.append(f"  lowest_mood: {_fmt_range(block.get('lowest_mood'))}")
        lines.append(f"  urgent_alerts: {_fmt_range(block.get('urgent_alerts'))}")
        lines.append(f"  auto_pauses: {_fmt_range(block.get('auto_pauses'))}")
        lines.append(f"  advice helped/failed/ignored: "
                     f"{_fmt_range(block.get('advice_helped'))} / "
                     f"{_fmt_range(block.get('advice_failed'))} / "
                     f"{_fmt_range(block.get('advice_ignored'))}")
    return "\n".join(lines)


def render_report(rows):
    summary = arm_summary(rows)
    unknown = [row["run_id"] for row in rows if row.get("arm") not in ("on", "off", "reflex")]
    lines = [
        f"# Evaluation {date.today().isoformat()}",
        "",
        ("Protocol: Crashlanded, Cassandra Classic, Adventure story, flat temperate forest, "
         "no reload. Adviser-on pauses and logs advice. Adviser-off observes only."),
        ("Both arms pause once at the protocol stop (run length or colony death). "
         "That stop is not counted as an adviser auto-pause."),
        "",
        "This report is descriptive. Medians and ranges only. No significance claim.",
        "",
        "## Runs",
        "",
        format_table(rows),
        "",
        "## Arms",
        "",
        format_arm_summary(summary),
        "",
    ]
    if unknown:
        lines.append(f"Runs with no arm recorded (excluded from the arm summary): {', '.join(unknown)}")
        lines.append("")
    ready = all((summary[arm]["n"] >= 3) for arm in ("on", "off"))
    lines.append("Exit: both arms have at least 3 runs." if ready else
                 "Exit not met: both arms need at least 3 runs before this comparison means anything.")
    lines.append("")
    return "\n".join(lines)


def _print_rows(rows):
    print(format_table(rows))
    print()
    print(format_arm_summary(arm_summary(rows)))


def _maybe_write(rows, path):
    if not path:
        return
    os.makedirs(os.path.dirname(os.path.abspath(path)), exist_ok=True)
    text = render_report(rows)
    with open(path, "w", encoding="utf-8") as fh:
        fh.write(text)
    print(f"\nWrote {path}")


def _exclude_rows(rows, include_inconclusive=False, include_any_protocol=False):
    """Split evaluable rows from quarantined ones.

    Returns (kept, exclusions) where exclusions is a list of (run_id, reason).
    Inconclusive runs (no definitive ending) and definitive runs that violate
    the evaluation protocol are excluded unless explicitly opted in.
    """
    kept, exclusions = [], []
    for row in rows:
        if row.get("inconclusive"):
            if not include_inconclusive:
                exclusions.append((row["run_id"], "inconclusive"))
                continue
        elif not row.get("protocol_ok") and not include_any_protocol:
            exclusions.append((row["run_id"], "protocol mismatch"))
            continue
        kept.append(row)
    return kept, exclusions


def _rows_from_dir(runs_dir, advice_file, snapshots_root, include_inconclusive=False,
                   include_any_protocol=False):
    if not os.path.isdir(runs_dir):
        return None, []
    records = _iter_run_records(runs_dir)
    rows = [
        summarize_run(run_id, runs_dir, advice_file, snapshots_root,
                      run_dir=record_dir, marker_path=marker_path)
        for run_id, record_dir, marker_path, _marker, _archived in records
    ]
    return _exclude_rows(rows, include_inconclusive, include_any_protocol)


def _print_exclusions(exclusions):
    if not exclusions:
        return
    by_reason = {}
    for run_id, reason in exclusions:
        by_reason.setdefault(reason, []).append(run_id)
    for reason, ids in sorted(by_reason.items()):
        print(f"Excluded {len(ids)} run(s) ({reason}): {', '.join(sorted(ids))}")
    print("Pass --include-inconclusive / --include-any-protocol to include them.")
    print()


def cmd_summarize(args):
    rows, excluded = _rows_from_dir(args.runs_dir, args.advice, args.snapshots_dir,
                                    include_inconclusive=args.include_inconclusive,
                                    include_any_protocol=args.include_any_protocol)
    if rows is None:
        print(f"Runs dir not found: {args.runs_dir}")
        return
    _print_exclusions(excluded)
    if not rows:
        print("No completed runs found.")
        return
    _print_rows(rows)
    _maybe_write(rows, args.write)


def _load_lessons_file(path):
    lessons = []
    with open(path, encoding="utf-8") as fh:
        for line in fh:
            line = line.strip()
            if line:
                lessons.append(json.loads(line))
    return lessons


def cmd_lessons(args):
    path = args.lessons or os.path.join(BASE_DIR, "memory", "lessons.jsonl")
    if not os.path.isfile(path):
        print(f"Lessons file not found: {path}")
        return 1
    lessons = _load_lessons_file(path)
    min_n = args.min_evidence
    rows = []
    for lesson in lessons:
        if not args.include_inactive and lesson.get("status") != "active":
            continue
        helped = int(lesson.get("times_helped") or 0)
        failed = int(lesson.get("times_failed") or 0)
        applied = int(lesson.get("times_applied") or 0)
        n = helped + failed
        win = (helped - failed) / n if n >= min_n and n else None
        rows.append((win, lesson, helped, failed, applied, n))
    judged = [r for r in rows if r[0] is not None]
    unjudged = [r for r in rows if r[0] is None]
    judged.sort(key=lambda r: (r[0], r[1].get("confidence") or 0))
    unjudged.sort(key=lambda r: -(r[1].get("confidence") or 0))
    limit = args.limit

    print(f"Lesson effectiveness — {len(rows)} lessons ({'active' if not args.include_inactive else 'all'}), "
          f"min evidence {min_n} judged verdicts")
    print()
    print("Judged, worst first (review for demotion/retirement):")
    print("id | win_rate | helped | failed | applied | conf | title")
    for win, lesson, helped, failed, applied, _n in judged[:limit]:
        print(f"{lesson.get('id')} | {win:+.2f} | {helped} | {failed} | {applied} | "
              f"{lesson.get('confidence')} | {lesson.get('title', '')[:60]}")
    if not judged:
        print("(none — no lesson has enough judged outcomes yet)")
    print()
    print(f"Unjudged (fewer than {min_n} verdicts; ineligible for auto-demotion): {len(unjudged)}")
    if args.dupes:
        from smartrim.promote import similarity

        active = [lesson for lesson in lessons if lesson.get("status") == "active"]
        print()
        print("Near-duplicate active lessons (token similarity >= 0.6):")
        shown = 0
        for i in range(len(active)):
            for j in range(i + 1, len(active)):
                first, second = active[i], active[j]
                score = similarity(f"{first.get('title', '')} {first.get('recommendation', '')}",
                                   f"{second.get('title', '')} {second.get('recommendation', '')}")
                if score >= 0.6:
                    shown += 1
                    print(f"{first.get('id')} ~ {second.get('id')} ({score:.2f}): {first.get('title', '')[:50]} / {second.get('title', '')[:50]}")
        if shown == 0:
            print("(none)")
    return 0


def cmd_compare(args):
    rows = [summarize_run(run_id, args.runs_dir, args.advice, args.snapshots_dir) for run_id in args.runs]
    rows, excluded = _exclude_rows(rows, getattr(args, "include_inconclusive", False),
                                   getattr(args, "include_any_protocol", False))
    _print_exclusions(excluded)
    if not rows:
        print("No conclusive runs to compare.")
        return
    _print_rows(rows)
    _maybe_write(rows, args.write)


def main():
    parser = argparse.ArgumentParser(description="Phase 2 evaluation harness")
    sub = parser.add_subparsers(dest="cmd", required=True)

    default_runs = config.RUNTIME_DIR if config is not None else os.path.join(BASE_DIR, "runtime")
    default_advice = None  # auto: the run's own advice.jsonl
    default_snaps = None   # auto: runtime/<run>/snapshots

    summarize = sub.add_parser("summarize")
    summarize.add_argument("--runs-dir", default=default_runs)
    summarize.add_argument("--advice", default=default_advice)
    summarize.add_argument("--snapshots-dir", default=default_snaps)
    summarize.add_argument("--write", default=None, help="Write the markdown report to this path")
    summarize.add_argument("--include-inconclusive", action="store_true",
                           help="Keep runs with no definitive ending (manual_close/monitor_abort)")
    summarize.add_argument("--include-any-protocol", action="store_true",
                           help="Keep definitive runs that violate the evaluation protocol")
    summarize.set_defaults(func=cmd_summarize)

    compare = sub.add_parser("compare")
    compare.add_argument("--runs", nargs="+", required=True)
    compare.add_argument("--runs-dir", default=default_runs)
    compare.add_argument("--advice", default=default_advice)
    compare.add_argument("--snapshots-dir", default=default_snaps)
    compare.add_argument("--write", default=None, help="Write the markdown report to this path")
    compare.add_argument("--include-inconclusive", action="store_true",
                         help="Keep runs with no definitive ending (manual_close/monitor_abort)")
    compare.add_argument("--include-any-protocol", action="store_true",
                         help="Keep definitive runs that violate the evaluation protocol")
    compare.set_defaults(func=cmd_compare)

    lessons = sub.add_parser("lessons", help="Per-lesson effectiveness report (win rate, min evidence)")
    lessons.add_argument("--lessons", default=None, help="Path to lessons.jsonl (default: memory/lessons.jsonl)")
    lessons.add_argument("--include-inactive", action="store_true",
                         help="Include needs_review/retired lessons, not just active")
    lessons.add_argument("--min-evidence", type=int, default=4,
                         help="Minimum judged verdicts (helped+failed) for a win-rate score")
    lessons.add_argument("--limit", type=int, default=None, help="Cap printed rows")
    lessons.add_argument("--dupes", action="store_true", help="Also report near-duplicate active lessons")
    lessons.set_defaults(func=cmd_lessons)

    args = parser.parse_args()
    args.func(args)


if __name__ == "__main__":
    main()
