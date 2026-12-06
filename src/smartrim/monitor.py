import contextlib
import glob
import json
import logging
import os
import re
import sys
import threading
import time
from dataclasses import dataclass
from datetime import datetime
from typing import Any

from smartrim import action_controls, config
from smartrim import registry as capability_registry
from smartrim.config import (
    COUNSELOR_EVERY_POLLS,
    COUNSELOR_MODE,
    HEALTH_THRESHOLD,
    MOD_DELAY,
    MOD_URL,
    MOOD_EXTREME_THRESHOLD,
    MOOD_MAJOR_THRESHOLD,
    MOOD_MINOR_THRESHOLD,
    PLANNER_EVERY_POLLS,
    POLL_INTERVAL,
    RUN_DAYS,
    RUN_ID,
    SAY_DAILY_HOURS,
    SAY_DAILY_USE_LLM,
    SAY_THOUGHTS,
    TASK_BOARD,
    UNSET_RUN_ID,
    URGENT_KEYWORDS,
    allocate_run_id,
    clear_active_run,
    write_active_run,
)
from smartrim.file_lock import FileLock
from smartrim.game_client import SmartRimClient, SmartRimError
from smartrim.logging_config import get_logger, setup_logging

logger = get_logger(__name__)

# Granularity of the stop-file check while the loop is sleeping.
STOP_POLL_SECONDS = 0.25

try:
    from smartrim import situation as _situation
except ImportError:
    _situation = None

try:
    from smartrim import tasks as _tasks
except ImportError:  # pragma: no cover - tasks is part of the package
    _tasks = None

try:
    from smartrim import survey as _survey
except ImportError:  # pragma: no cover - survey is part of the package
    _survey = None

try:
    from smartrim import quests as _quests
except ImportError:
    _quests = None

try:
    from smartrim import say_daily as _say_daily
except ImportError:
    _say_daily = None

try:
    from smartrim import counselor as _counselor
except ImportError:  # pragma: no cover
    _counselor = None

try:
    from smartrim import counselor_llm as _counselor_llm
except ImportError:  # pragma: no cover
    _counselor_llm = None

try:
    from smartrim.reflex_actor import ReflexActor, close_action_outcomes
    _REFLEX_ACTOR = ReflexActor(RUN_ID)
except ImportError:  # pragma: no cover
    _REFLEX_ACTOR = None
    close_action_outcomes = None

# Reflex master kill switch: REFLEX_KILL=1 (default) disables all reflex actions.
REFLEX_ENABLED = os.getenv("REFLEX_KILL", "1") != "1"

_counselor_future: Any | None = None
_counselor_last_poll = 0

# A reflex snapshot is taken when a new urgent alert appears, so incidents that start and
# end between two daily snapshots (a raid, a fire) still leave evidence for the debrief.
REFLEX_SNAPSHOT_LIMIT = 40


def ensure_dirs() -> None:
    os.makedirs(config.CONTROL_DIR, exist_ok=True)
    run_id = config.resolve_run_id()
    if run_id:
        config.alerts_dir(run_id, create=True)
        config.snapshots_dir(run_id, create=True)


def _sig_file(run_id=None) -> str | None:
    """Per-run alert signature file, used to avoid re-logging a restart."""
    alert_dir = config.alerts_dir(run_id or RUN_ID, create=True)
    return os.path.join(alert_dir, "last_signature.json") if alert_dir else None


def _load_last_sig() -> dict[str, Any] | None:
    """Load the last alert signature so a monitor restart does not re-log the same urgent set."""
    path = _sig_file()
    if not path:
        return None
    try:
        with open(path, encoding="utf-8") as f:
            data = json.load(f)
        if data.get("run_id") == RUN_ID and isinstance(data.get("sig"), list):
            return tuple(tuple(x) for x in data["sig"])
    except (OSError, json.JSONDecodeError, TypeError, KeyError):
        pass
    return None


def _save_last_sig(sig: dict[str, Any]) -> None:
    path = _sig_file()
    if not path:
        return
    try:
        os.makedirs(os.path.dirname(path), exist_ok=True)
        with open(path, "w", encoding="utf-8") as f:
            json.dump({"run_id": RUN_ID, "sig": [list(x) for x in (sig or ())]}, f, indent=2)
    except (OSError, TypeError, ValueError) as e:
        logger.debug("sig save failed: %s", e)


def _is_urgent_label(label):
    low = (label or "").lower()
    return any(kw in low for kw in URGENT_KEYWORDS)




def _ready_to_eat_food(res_map) -> int:
    """Ready-to-eat meals only.

    Raw ingredients (rice, corn, potatoes, berries, meat, ...) are measured in
    harvest units, not meals, and must not be mixed into the meal count (see
    run-005 starvation-with-full-pantry). normalize_snapshot documented that
    rule while run_reflex_checks still used the raw-unit heuristic, so a colony
    with 100 rice and 0 cooked meals reported plenty of food to one half of the
    monitor and starvation to the other.
    """
    food = 0
    for k, v in res_map.items():
        kl = str(k).lower()
        if (("meal" in kl) or ("pemmican" in kl) or ("kibble" in kl)
                or ("survival" in kl and "pack" in kl)
                or ("paste" in kl and "nutrient" in kl)):
            try:
                food += int(v)
            except (TypeError, ValueError):
                continue
    return food


def run_reflex_checks(client: SmartRimClient) -> list[dict[str, Any]]:
    alerts: list[dict[str, Any]] = []
    timestamp = datetime.now().isoformat()

    try:
        status = client.call_tool("get_status")
        if not status or not isinstance(status, dict) or status.get("error"):
            alerts.append({"type": "error", "category": "system", "message": f"get_status failed: {status}", "timestamp": timestamp})
            return alerts

        if status.get("loaded") is False or status.get("programState") in ("Entry", "Menu"):
            return []

        _bundled = status.get("bundled")
        if not isinstance(_bundled, dict):
            _bundled = {}
        colonists = (
            (_bundled.get("list_colonists") or {}).get("colonists", [])
            if isinstance(_bundled.get("list_colonists"), dict)
            else []
        )
        if not colonists:
            cr = client.call_tool("list_colonists")
            if isinstance(cr, dict):
                colonists = cr.get("colonists", [])

        for colonist in colonists:
            name = colonist.get("name", "Unknown")
            mood = colonist.get("mood")
            health = colonist.get("health")
            downed = colonist.get("downed")

            if downed:
                alerts.append({"type": "urgent", "category": "downed", "message": f"{name} is DOWNED", "timestamp": timestamp})

            if mood is not None:
                if mood < MOOD_EXTREME_THRESHOLD:
                    alerts.append({"type": "urgent", "category": "mood_extreme", "message": f"{name} mood at {mood}% (extreme break risk)", "timestamp": timestamp})
                elif mood < MOOD_MAJOR_THRESHOLD:
                    alerts.append({"type": "urgent", "category": "mood_major", "message": f"{name} mood at {mood}% (major break risk)", "timestamp": timestamp})
                elif mood < MOOD_MINOR_THRESHOLD:
                    alerts.append({"type": "warning", "category": "mood_minor", "message": f"{name} mood at {mood}% (minor break risk)", "timestamp": timestamp})

            if health is not None and health < HEALTH_THRESHOLD:
                alerts.append({"type": "urgent", "category": "health", "message": f"{name} health at {health}%", "timestamp": timestamp})

        _bundled_alerts = (_bundled.get("get_alerts") if isinstance(_bundled, dict) else None)
        bundled_alerts = _bundled_alerts if isinstance(_bundled_alerts, dict) else {}
        if not bundled_alerts:
            bundled_alerts = client.call_tool("get_alerts") or {}

        for d in (bundled_alerts.get("dangerByMap", []) if isinstance(bundled_alerts, dict) else []):
            rating = d.get("dangerRating", "None")
            if rating and str(rating).lower() not in ("none", "null"):
                urgent = str(rating).lower() in ("high", "extreme", "danger")
                alerts.append({"type": "urgent" if urgent else "warning", "category": "danger_rating", "message": f"Map {d.get('mapIndex')} danger rating: {rating}", "timestamp": timestamp})

        for alert in (bundled_alerts.get("activeAlerts", []) if isinstance(bundled_alerts, dict) else []):
            label = alert.get("label", "")
            low = label.lower()
            if "idle" in low:
                alerts.append({"type": "warning", "category": "idle_colonist", "message": label, "timestamp": timestamp})
                continue
            if "medical treatment" in low:
                alerts.append({"type": "warning", "category": "medical_treatment_needed", "message": label, "timestamp": timestamp})
                continue
            if "low food" in low or "starv" in low or "food stock" in low:
                alerts.append({"type": "warning", "category": "food_low", "message": label, "timestamp": timestamp})
                continue
            alert_type = "urgent" if _is_urgent_label(label) else "warning"
            alerts.append({"type": alert_type, "category": "game_alert", "message": label, "timestamp": timestamp})

        # Predator proximity and hostile-near-colonist checks removed: these duplicate
        # in-game alerts (the game already warns about nearby hostiles and predators).
        # The game's own alert system (get_alerts) covers these cases.

        try:
            res = client.call_tool("get_resources")
            if isinstance(res, dict) and not res.get("error"):
                res_list = res.get("resources", [])
                # An empty readout means the game is still loading (or the readout failed);
                # it must not be reported as "medicine 0 / food 0".
                if res_list:
                    res_map = {(r.get("defName") or r.get("label")): r.get("count", 0) for r in res_list if isinstance(r, dict)}
                    med = sum(v for k, v in res_map.items() if "medicine" in str(k).lower())
                    if med < 5:
                        alerts.append({"type": "warning", "category": "medicine_low", "message": f"Medicine stock low ({med})", "timestamp": timestamp})
                    food = _ready_to_eat_food(res_map)
                    if food < 20:
                        alerts.append({"type": "warning", "category": "food_low", "message": f"Food stock low ({food} meals)", "timestamp": timestamp})
        except (SmartRimError, OSError, ValueError, TypeError, KeyError, AttributeError):
            pass

        colonist_count = status.get("colonistCount", 0)
        days_now = status.get("daysPassed", 0)
        # Only call colony death once this process has actually seen the colony alive;
        # during a save load the status briefly reports zero colonists.
        if colonists:
            run_reflex_checks._seen_colonists = True
        if colonist_count == 0 and days_now and days_now > 0 and getattr(run_reflex_checks, "_seen_colonists", False):
            alerts.append({"type": "urgent", "category": "colony_death", "message": "All colonists dead — debrief recommended", "timestamp": timestamp})

        try:
            if isinstance(bundled_alerts, dict):
                threat_labels = [a.get("label", "") for a in bundled_alerts.get("activeAlerts", [])]
                if any("raid" in lbl.lower() or "attack" in lbl.lower() or "enemy" in lbl.lower() for lbl in threat_labels):
                    for colonist in colonists:
                        job = str(colonist.get("job", "")).lower()
                        if "sleep" in job or "rest" in job:
                            alerts.append({"type": "urgent", "category": "sleeping_during_threat", "message": f"{colonist.get('name')} is sleeping during a threat", "timestamp": timestamp})
        except (SmartRimError, OSError, ValueError, TypeError, KeyError, AttributeError):
            pass

    except (SmartRimError, OSError, ValueError, TypeError, KeyError, AttributeError, json.JSONDecodeError) as e:
        alerts.append({"type": "error", "category": "system", "message": f"Reflex check failed: {e!s}", "timestamp": timestamp})

    return alerts


def normalize_snapshot(snapshot: dict[str, Any]) -> dict[str, Any]:
    try:
        status = snapshot.get("status", {}) or {}
        conditions = snapshot.get("conditions", {}) or {}
        colonists_wrap = snapshot.get("colonists", {}) or {}
        colonists = colonists_wrap.get("colonists", []) if isinstance(colonists_wrap, dict) else []
        resources_wrap = snapshot.get("resources", {}) or {}
        res_list = resources_wrap.get("resources", []) if isinstance(resources_wrap, dict) else []
        alerts_wrap = snapshot.get("alerts", {}) or {}
        active_alerts = alerts_wrap.get("activeAlerts", []) if isinstance(alerts_wrap, dict) else []

        moods = [c.get("mood") for c in colonists if isinstance(c, dict) and c.get("mood") is not None]
        healths = [c.get("health") for c in colonists if isinstance(c, dict) and c.get("health") is not None]
        downed = [c.get("name") for c in colonists if isinstance(c, dict) and c.get("downed")]

        res_map = {}
        for r in res_list:
            if isinstance(r, dict):
                res_map[r.get("defName") or r.get("label")] = r.get("count", 0)

        # Count ready-to-eat meals only. Raw ingredients (rice, corn, potatoes,
        # berries, meat, ...) are measured in harvest units, not meals, and must
        # not be mixed into the meal count (see run-005 starvation-with-full-pantry).
        food_items = 0
        for k, v in res_map.items():
            kl = str(k).lower()
            if ("meal" in kl) or ("pemmican" in kl) or ("kibble" in kl) or ("survival" in kl and "pack" in kl) or ("paste" in kl and "nutrient" in kl):
                food_items += v
        colonist_count = status.get("colonistCount") or len(colonists)
        if colonist_count and colonist_count > 0:
            food_days = round(food_items / (colonist_count * 2), 1)
        else:
            food_days = None

        snapshot["summary"] = {
            "day": conditions.get("date") or snapshot.get("day"),
            "days_passed": status.get("daysPassed") if isinstance(status, dict) else None,
            "hour": conditions.get("hour"),
            "season": conditions.get("seasonLabel"),
            "temp": (conditions.get("temperature", {}) or {}).get("outdoorC") if isinstance(conditions.get("temperature"), dict) else None,
            "colonist_count": status.get("colonistCount"),
            "min_mood": min(moods) if moods else None,
            "min_health": min(healths) if healths else None,
            "downed": downed,
            "alerts": [a.get("label") for a in active_alerts if isinstance(a, dict)],
            "resources": res_map,
            "food_days": food_days,
            "medicine_count": sum(v for k, v in res_map.items() if "medicine" in str(k).lower()),
            "wealth": status.get("wealthTotal") or (resources_wrap.get("wealthTotal") if isinstance(resources_wrap, dict) else None),
            "difficulty": status.get("difficulty"),
            "storyteller": status.get("storyteller"),
            "biome": None,
        }
    except (OSError, ValueError, TypeError, KeyError, AttributeError, json.JSONDecodeError) as e:
        logger.debug("snapshot normalization failed: %s", e)
        snapshot["summary"] = {"error": "normalization failed"}
    # Populate biome from run metadata when available, so biome-scoped lessons can match.
    try:
        if isinstance(snapshot.get("summary"), dict) and "error" not in snapshot["summary"]:
            rid = snapshot.get("run_id")
            if rid:
                meta_path = config.run_file("meta.json", rid)
                if meta_path and os.path.exists(meta_path):
                    with open(meta_path, encoding="utf-8") as _f:
                        _meta = json.load(_f)
                    if isinstance(_meta, dict) and _meta.get("biome"):
                        snapshot["summary"]["biome"] = _meta.get("biome")
                else:
                    end_path = config.run_file("end.json", rid)
                    if end_path and os.path.exists(end_path):
                        with open(end_path, encoding="utf-8") as _f:
                            _end = json.load(_f)
                        if isinstance(_end, dict) and _end.get("biome"):
                            snapshot["summary"]["biome"] = _end.get("biome")
    except (OSError, ValueError, TypeError, KeyError, json.JSONDecodeError) as e:
        logger.debug("biome population failed: %s", e)
    return snapshot


def snapshot_dir_for(run_id, root=None):
    """Per-run snapshot directory: runtime/<run_id>/snapshots."""
    if root:
        return os.path.join(root, str(run_id))
    if not run_id:
        return ""
    return config.snapshots_dir(run_id) or ""


def _prune_daily_snapshots(dest: str, *, prefix: str, filename_stem=None) -> None:
    """Prune old daily snapshots when SNAPSHOT_RETENTION is set.

    Only daily snapshots (prefix 'day', no explicit filename_stem like end-day/reflex)
    are pruned. Reflex/incident/end snapshots are kept.
    """
    limit = int(getattr(config, "SNAPSHOT_RETENTION", 0) or 0)
    if limit <= 0 or prefix != "day" or filename_stem:
        return
    try:
        files = [os.path.join(dest, n) for n in os.listdir(dest)
                 if n.startswith("day-") and n.endswith(".json") and not n.startswith("end-day-")]
        files.sort(key=lambda p: (os.path.getmtime(p), os.path.basename(p)))
        excess = len(files) - limit
        for path in files[:max(0, excess)]:
            with contextlib.suppress(OSError):
                os.remove(path)
    except OSError:
        logger.debug("snapshot retention prune failed", exc_info=True)


def write_snapshot(client: SmartRimClient, day_label: str, run_id: str | None = None, prefix: str = "day", quest_registry_path: str | None = None,
                   filename_stem=None):
    run_id = RUN_ID if run_id is None else run_id
    status = client.call_tool("get_status")
    conditions = client.call_tool("get_conditions")
    colonists = client.call_tool("list_colonists")
    resources = client.call_tool("get_resources")
    research = client.call_tool("get_research")
    alerts = client.call_tool("get_alerts")

    effective_day = day_label
    if prefix == "day" and not filename_stem and isinstance(conditions, dict):
        cond_date = conditions.get("date")
        if cond_date:
            effective_day = cond_date

    snapshot = {
        "run_id": run_id,
        "day": effective_day,
        "timestamp": datetime.now().isoformat(),
        "status": status,
        "conditions": conditions,
        "colonists": colonists,
        "resources": resources,
        "research": research,
        "alerts": alerts,
    }
    # Quest context. Optional: an older game build without get_quest must not break snapshots.
    if _quests is not None:
        try:
            snapshot["quests"] = _quests.update(client, day_label=str(effective_day), path=quest_registry_path)
        except (SmartRimError, OSError, ValueError, TypeError, KeyError, AttributeError, json.JSONDecodeError) as e:
            logger.debug("quest update failed: %s", e)
            snapshot["quests"] = []
    normalize_snapshot(snapshot)
    from smartrim.schema_validation import validate_snapshot

    validate_snapshot(snapshot)

    safe = str(effective_day).replace("/", "-").replace("\\", "-")
    dest = snapshot_dir_for(run_id)
    if not dest:
        return None
    os.makedirs(dest, exist_ok=True)
    stem = filename_stem or f"{prefix}-{safe}"
    path = os.path.join(dest, f"{stem}.json")
    if filename_stem:
        # Incident snapshots must each keep their own file, even if two fire in one second.
        suffix = 2
        while os.path.exists(path):
            path = os.path.join(dest, f"{stem}-{suffix}.json")
            suffix += 1
    action_controls.atomic_write_json(path, snapshot)
    _prune_daily_snapshots(dest, prefix=prefix, filename_stem=filename_stem)
    return path


def reflex_snapshot_name(now=None):
    """Filename stem for an incident snapshot. Sortable, filesystem-safe, no spaces."""
    now = now or datetime.now()
    return f"reflex-{now.strftime('%Y%m%d-%H%M%S')}"


def write_reflex_snapshot(client: SmartRimClient, run_id: str | None = None, limit: int = REFLEX_SNAPSHOT_LIMIT, quest_registry_path: str | None = None) -> str | None:
    """Snapshot at the moment an urgent alert fires. Returns the path, or None when capped."""
    run_id = RUN_ID if run_id is None else run_id
    dest = snapshot_dir_for(run_id)
    if os.path.isdir(dest) and len(glob.glob(os.path.join(dest, "reflex-*.json"))) >= limit:
        return None
    return write_snapshot(client, reflex_snapshot_name(), run_id=run_id, prefix="reflex",
                         quest_registry_path=quest_registry_path,
                         filename_stem=reflex_snapshot_name())



def adviser_acts(observe_only):
    """Adviser-off runs observe and snapshot, but do not pause or write advice."""
    return not observe_only


def configure_observe_only(argv=None):
    """CLI --observe-only overrides the OBSERVE_ONLY env var. Returns the flag."""
    argv = sys.argv[1:] if argv is None else argv
    if "--observe-only" in argv:
        return True
    if "--advise" in argv:
        return False
    return os.getenv("OBSERVE_ONLY", "0") == "1"


PID_FILE = config.MONITOR_PID_FILE


_MONITOR_LOCKS: dict[str, FileLock] = {}


def _acquire_lock(path=None) -> bool:
    default_lock = path is None
    path = str(path or config.MONITOR_LOCK_FILE)
    if path in _MONITOR_LOCKS:
        return False
    lock = FileLock(path)
    if not lock.acquire():
        return False
    _MONITOR_LOCKS[path] = lock
    if default_lock:
        try:
            action_controls.atomic_write_text(config.MONITOR_PID_FILE, f"{os.getpid()}\n")
        except OSError:
            _MONITOR_LOCKS.pop(path, None)
            lock.release()
            logger.exception("Could not write monitor PID record")
            return False
    logger.info("Monitor lock acquired (PID %s, %s)", os.getpid(), path)
    return True


def _release_lock(path=None):
    default_lock = path is None
    path = str(path or config.MONITOR_LOCK_FILE)
    lock = _MONITOR_LOCKS.pop(path, None)
    if lock is None:
        return
    try:
        if default_lock:
            # Remove our record before another process can acquire the lock;
            # releasing first would let a new monitor write and then have its
            # PID deleted by this exiting process.
            try:
                with open(config.MONITOR_PID_FILE, encoding="ascii") as f:
                    recorded_pid = int(f.read().strip())
            except (OSError, ValueError):
                recorded_pid = None
            if recorded_pid == os.getpid():
                with contextlib.suppress(OSError):
                    os.remove(config.MONITOR_PID_FILE)
    finally:
        lock.release()


def run_length_reached(days_passed: int, run_days: int | None = None) -> bool:
    run_days = RUN_DAYS if run_days is None else run_days
    if not run_days or run_days <= 0:
        return False
    return days_passed is not None and days_passed >= run_days


def write_run_end(client: SmartRimClient, run_id: str, days_passed: int, observe_only: bool = False,
                  urgent_alerts: int = 0, auto_pauses=0, stop_reason="run_length",
                  reflex_snapshots=0, arm=None):
    # Protocol stop. Adviser-on runs pause so the window closes; observe-only runs
    # never pause (observe only, no intervention), even at the end of the run.
    if not observe_only:
        import contextlib
        with contextlib.suppress(Exception), capability_registry.action_context("monitor"):
            client.call_tool("set_speed", {"action": "pause"})
    if arm is None:
        arm = "off" if observe_only else "on"
    final_day = f"end-day-{days_passed}"
    # The label names the *file*, not the in-game day: write_snapshot keeps the
    # game's own date in the `day` field, and this used to be silently thrown
    # away, so the run's final snapshot was indistinguishable from any other.
    path = write_snapshot(client, final_day, run_id=run_id,
                          filename_stem=final_day)
    status = {}
    if path:
        try:
            with open(path, encoding="utf-8") as fh:
                status = (json.load(fh).get("status") or {})
        except (OSError, json.JSONDecodeError):
            status = {}
    marker = config.run_file("end.json", run_id, create=True)
    if not marker:
        return None
    from smartrim import protocol

    effective_run_days = RUN_DAYS
    try:
        effective_run_days = int(effective_run_days)
    except (TypeError, ValueError):
        effective_run_days = 0
    if effective_run_days < 0:
        effective_run_days = 0
    marker_dict = {
        "run_id": run_id,
        "created_by": "smartrim.monitor",
        "arm": arm,
        "observe_only": bool(observe_only),
        "run_days": effective_run_days,
        "days_passed": days_passed,
        "stop_reason": stop_reason,
        "urgent_alerts": urgent_alerts,
        "auto_pauses": auto_pauses,
        "reflex_snapshots": reflex_snapshots,
        "difficulty": status.get("difficulty"),
        "storyteller": status.get("storyteller"),
        "biome": _run_meta_field(run_id, "biome"),
        "map_name": _run_meta_field(run_id, "map_name"),
        "biome_source": "monitor" if _run_meta_field(run_id, "biome") else None,
        "ended_at": datetime.now().isoformat(),
        "snapshots_dir": snapshot_dir_for(run_id),
        "final_snapshot": path,
    }
    marker_dict = protocol.stamp(marker_dict,
                                 storyteller=status.get("storyteller"),
                                 difficulty=status.get("difficulty"),
                                 run_days=effective_run_days)
    from smartrim.schema_validation import validate_end

    validate_end(marker_dict)
    action_controls.atomic_write_json(marker, marker_dict)
    return marker


def _advice_context(client, status_now, conditions, alerts):
    """Build a situation and ranked actions. Never references loop-local names."""
    snap_summary = {}
    situation = {}
    actions = []
    linked = []
    try:
        snap_summary = normalize_snapshot({
            "status": status_now,
            "conditions": conditions,
            "colonists": client.call_tool("list_colonists"),
            "resources": client.call_tool("get_resources"),
            "alerts": client.call_tool("get_alerts"),
        }).get("summary") or {}
    except (SmartRimError, OSError, ValueError, TypeError, KeyError, AttributeError, json.JSONDecodeError) as e:
        logger.debug("advice context snapshot failed: %s", e)
        snap_summary = {}
    if _situation is not None:
        try:
            situation = _situation.build_situation(snap_summary, alerts)
            lessons_list = _situation.load_lessons() if _situation else []
            retrieved = _situation.retrieve(situation, lessons_list, limit=5)
            linked = [lesson.get("id") for lesson in retrieved]
            actions, _ = _situation.rank_actions(alerts, situation, retrieved, limit=5)
        except (OSError, ValueError, TypeError, KeyError, AttributeError, json.JSONDecodeError) as e:
            logger.error(f"situation/lessons error: {e}")
    return snap_summary, situation, actions, linked


def _situation_facts(situation, limit=2):
    """One or two curated wiki facts for this situation, or [] when unavailable.

    The page list comes from the same phase/threat mapping the debrief bundle
    uses, so the in-game say and the end-of-run debrief agree on what matters.
    """
    if not situation or _situation is None:
        return []
    try:
        from smartrim.debrief_bundle import _select_wiki_pages
        from smartrim.wiki_store import get_store

        pages = _select_wiki_pages(
            situation.get("phase"), situation.get("threats") or [], [], limit=4)
        return get_store().retrieve(pages=pages, limit=limit)
    except Exception as e:  # display-only: never break the poll loop over a fact lookup
        logger.debug("situation facts unavailable: %s", e)
        return []


def _say_thoughts(client, status_now, conditions, alerts, day_label):
    """Display the sidecar's reasoning + ranked actions via the in-game say.

    Read-only and observational: never pauses. The player sees what the monitor
    is thinking and what it would do, every poll, when SAY_THOUGHTS=1.
    """
    if OBSERVE_ONLY:
        return None
    snap_summary, situation, actions, linked = _advice_context(
        client, status_now, conditions, alerts)
    days_now = status_now.get("daysPassed") if isinstance(status_now, dict) else None
    colonists = snap_summary.get("colonist_count", "?")
    min_mood = snap_summary.get("min_mood")
    min_health = snap_summary.get("min_health")
    food_days = snap_summary.get("food_days")
    med = snap_summary.get("medicine_count", "?")
    alert_msgs = [a.get("message", "") for a in (alerts or [])]
    alert_str = "; ".join(alert_msgs) if alert_msgs else "none"
    lines = [
        (
            f"SmartRim thinking (Day {day_label or '?'}, {days_now} days): "
            f"{colonists} colonists, min mood {min_mood}%, min health {min_health}%, "
            f"food {food_days} days, medicine {med}."
        ),
        f"Alerts: {alert_str}",
    ]
    if situation:
        lines.append(f"Situation: {situation}")
    if actions:
        # A recommended line with no capability behind it is a note for the
        # operator, not something a colonist can start - those stay out of
        # "Recommended:" so it never promises work the colony cannot do.
        doable = [a for a in actions if _tasks.advice_action(a.get("action"))]
        if doable:
            ranked = "; ".join(
                f"{a.get('rank', i+1)}. {a.get('action', '')}"
                for i, a in enumerate(doable[:3])
            )
            lines.append(f"Recommended: {ranked}")
        else:
            lines.append("Recommended: none (nothing the colony can do)")
    else:
        lines.append("Recommended: none")
    if linked:
        lines.append(f"Lessons: {', '.join(linked)}")
    facts = _situation_facts(situation)
    if facts:
        lines.append("Wiki: " + "; ".join(fact.citation() for fact in facts))
    _say_visible(client, " | ".join(lines))


OBSERVE_ONLY = os.getenv("OBSERVE_ONLY", "0") == "1"


# --- slow advice work off the poll loop -------------------------------------
#
# The daily say and the day-roll advice both call a language model. With a slow
# provider a single call blocked the loop for four minutes, which delayed the
# next poll (and therefore the reflex) by the same amount. Reflex evaluation
# also now runs before any advice work, so a raid is answered in the same poll
# that detected it.

_BACKGROUND: Any = None
_BACKGROUND_FUTURES: list = []
_BACKGROUND_LOCK = threading.Lock()


def _background_pool():
    global _BACKGROUND
    with _BACKGROUND_LOCK:
        if _BACKGROUND is None:
            from concurrent.futures import ThreadPoolExecutor

            _BACKGROUND = ThreadPoolExecutor(max_workers=1, thread_name_prefix="smartrim-advice")
        return _BACKGROUND


def submit_background(fn, *args, **kwargs):
    """Queue slow, non-critical work (LLM advice) without blocking the poll loop.

    The future resolves to the worker's return value, so a caller can collect a
    result later (the planner's reflect turn is exactly that).
    """

    def run():
        try:
            return fn(*args, **kwargs)
        except Exception as e:
            # A background task must never kill the monitor.
            logger.error("background %s failed: %s", getattr(fn, "__name__", fn), e)
            return None

    future = _background_pool().submit(run)

    def forget(done):
        with _BACKGROUND_LOCK:
            if done in _BACKGROUND_FUTURES:
                _BACKGROUND_FUTURES.remove(done)

    with _BACKGROUND_LOCK:
        _BACKGROUND_FUTURES.append(future)
    future.add_done_callback(forget)
    return future


def drain_background(timeout: float = 10.0) -> None:
    """Wait for queued background work without losing timed-out futures."""
    with _BACKGROUND_LOCK:
        pending = [future for future in _BACKGROUND_FUTURES if not future.done()]
    for future in pending:
        try:
            future.result(timeout=timeout)
        except Exception:
            future.cancel()
    with _BACKGROUND_LOCK:
        _BACKGROUND_FUTURES[:] = [future for future in _BACKGROUND_FUTURES if not future.done()]


def shutdown_background(*, wait: bool = False) -> None:
    """Cancel queued work and release the executor.

    Production shutdown stays non-blocking; tests can request ``wait=True`` so
    no worker survives fixture teardown and its path/registry patches.
    """
    global _BACKGROUND
    with _BACKGROUND_LOCK:
        pool = _BACKGROUND
        pending = list(_BACKGROUND_FUTURES)
        _BACKGROUND = None
    for future in pending:
        future.cancel()
    if pool is not None:
        pool.shutdown(wait=wait, cancel_futures=True)


def _run_arm():
    """Arm recorded on the run-end marker: reflex when reflex actions are opted in."""
    if OBSERVE_ONLY:
        return "off"
    live_reflex = REFLEX_ENABLED and os.getenv("REFLEX_DRY_RUN", "1") == "0"
    return "reflex" if live_reflex else "on"


def _submit_proposals(state: "PollResult", gaps) -> None:
    """Queue a capability proposal for every gap the board cannot act on."""
    if _capability_store is None:
        return
    if getattr(state, "proposed_evidence", None) is None:
        state.proposed_evidence = set()
    pending = _capability_store.list_proposals()
    proposed = {p.evidence for p in pending} | \
        set(getattr(state, "proposed_evidence", ()) or ())
    for gap in gaps or []:
        if gap.get("action"):
            continue                      # a capability already covers it
        evidence = str(gap.get("evidence") or "")
        if not evidence or evidence in proposed:
            continue
        state.proposed_evidence.add(evidence)
        submit_background(_propose_capability, gap)


def _propose_capability(gap) -> None:
    """Ask the LLM for one recipe and park it in capabilities/pending/."""
    ok, detail, _path = _capability_store.propose(
        gap,
        registry=capability_registry.get_default(),
        # False (not None) means "no LLM": None would build the configured one
        # here, which is not what a test or an offline deploy wants.
        generate=_tasks._default_generate() or False,
    )
    if ok:
        logger.info("Capability proposed: %s", detail)
    else:
        logger.debug("No capability proposed for %s: %s",
                     gap.get("evidence"), detail)


def _counselor_enabled(observe_only):
    """Counselor turns are adviser behavior and never run in observe-only mode."""
    return COUNSELOR_MODE in ("counselor", "direct_control") and adviser_acts(observe_only)


def _run_counselor_llm(client: SmartRimClient, status_now, conditions, alerts, day_label):
    """Run the counselor LLM in the background. Returns the response."""
    if _counselor_llm is None:
        return None
    try:
        game_state = _counselor.game_state() if _counselor is not None else {}
        if COUNSELOR_MODE == "direct_control":
            return _counselor_llm.direct_control_mode(game_state)
        else:
            return _counselor_llm.counselor_mode(game_state)
    except Exception as e:
        logger.error(f"counselor LLM error: {e}")
        return None


def _apply_counselor_llm(client: SmartRimClient, future, day_label, status_now):
    """Apply the finished counselor LLM turn: say recommendations or execute actions."""
    try:
        response = future.result()
        if response is None:
            return
        if OBSERVE_ONLY:
            logger.info("Counselor result suppressed in observe-only mode")
            return

        # Say the reasoning and recommendations in-game
        msg = f"Counselor ({COUNSELOR_MODE}): {response.reasoning}"
        if response.warnings:
            msg += " | Warnings: " + "; ".join(response.warnings)
        if response.recommendations:
            if COUNSELOR_MODE == "direct_control":
                actions_str = "; ".join(f"{r.get('tool', '?')}" for r in response.recommendations[:3])
                msg += f" | Applying: {actions_str}"
                # Execute through the same registry and safety gates as every
                # other autonomous write path.
                results = _counselor_llm.execute_direct_actions(
                    response.recommendations,
                    client=client,
                    registry=capability_registry.get_default(),
                    observe_only=OBSERVE_ONLY,
                    current_day=day_label,
                )
                for r in results:
                    status = "OK" if r["success"] else "FAILED"
                    logger.info(f"Counselor action {status}: {r['tool']} -> {r['result']}")
            else:
                actions_str = "; ".join(f"{r.get('action', '?')}" for r in response.recommendations[:3])
                msg += f" | Advice: {actions_str}"

        # Log to advice log and push with a stable shared advice_id
        from smartrim import advice_log
        days_now = status_now.get("daysPassed") if isinstance(status_now, dict) else None
        advice_id = advice_log.new_advice_id()
        _say_visible(client, msg, source="counselor", advice_id=advice_id)
        advice_log.log_advice(
            run_id=RUN_ID,
            snapshot_day=day_label or "unknown",
            days_passed=days_now,
            trigger="counselor",
            severity="info",
            situation=response.reasoning,
            actions=[{"rank": i+1, "action": r.get("action", r.get("tool", "")), "rationale": r.get("rationale", "")}
                     for i, r in enumerate(response.recommendations)],
            linked_lessons=[],
            auto_paused=False,
            advice_id=advice_id,
        )
        top_action = response.recommendations[0].get("action", response.recommendations[0].get("tool", "Review advice")) if response.recommendations else "Review advice"
        _create_advice_candidate(
            client,
            advice_id=advice_id,
            title=top_action,
            detail=response.reasoning or msg,
            category="counselor",
            severity="info",
            source="counselor",
            evidence={"day": day_label, "days_passed": days_now},
        )
    except Exception as e:
        logger.error(f"counselor apply failed: {e}")


def _create_advice_candidate(
    client: SmartRimClient,
    *,
    advice_id: str,
    title: str,
    detail: str = "",
    category: str = "other",
    severity: str = "warning",
    source: str = "counselor",
    ttl_seconds: int = 180,
    evidence: dict[str, Any] | None = None,
) -> dict[str, Any] | None:
    """Best-effort: create a yellow candidate task for player triage."""
    if OBSERVE_ONLY:
        return None
    try:
        add = getattr(client, "add_player_task", None)
        if add is None:
            return None
        from datetime import UTC, datetime, timedelta

        now = datetime.now(UTC)
        task = {
            "id": f"task-{advice_id}",
            "adviceId": advice_id,
            "title": (title or "Counselor advice")[:180],
            "category": category,
            "tier": "urgent" if severity == "urgent" else "normal",
            "status": "candidate",
            "state": "candidate",
            "evidence": json.dumps(evidence, ensure_ascii=False) if isinstance(evidence, dict) else str(evidence or ""),
            "action": "",
            "rationale": (detail or "")[:500],
            "source": source,
            "ttlSeconds": max(0, int(ttl_seconds)),
            "expiresAt": (now + timedelta(seconds=max(0, int(ttl_seconds)))).isoformat() if ttl_seconds > 0 else "",
            "reportedToTasklist": False,
            "createdAt": now.isoformat(),
            "updatedAt": now.isoformat(),
        }
        result = add(task)
        if isinstance(result, dict):
            err = str(result.get("error") or "").lower()
            if result.get("added") is False and ("already exists" in err or "idempotent" in err):
                return result  # dedupe: candidate already present
            if result.get("idempotent"):
                return result
        return result
    except Exception as e:
        logger.debug("candidate task create failed: %s", e)
        return None


def _create_planner_candidates(client: SmartRimClient, board, *, day_label: str | None = None, limit: int = 2) -> int:
    """Create yellow counselor candidates for top open planner advice tasks.

    Dedupe is by deterministic task ID (`task-plan-{task.id}`) so repeated polls
    do not spam. Only advice-like/open tasks are surfaced; executed tasks are skipped.
    """
    if OBSERVE_ONLY or _tasks is None:
        return 0
    created = 0
    try:
        ranked = _tasks.rank(board, limit=max(limit * 3, limit))
    except Exception:
        ranked = list(board)[: max(limit * 3, limit)]
    for task in ranked:
        if created >= limit:
            break
        try:
            status = str(getattr(task, "status", "") or "")
            executed = bool(getattr(task, "executed", False))
            if status != "open" or executed:
                continue
            task_id = str(getattr(task, "id", "") or "")
            title = str(getattr(task, "title", "") or "").strip()
            if not task_id or not title:
                continue
            advice_id = f"plan-{task_id}"
            evidence = getattr(task, "evidence", "") or ""
            rationale = str(getattr(task, "rationale", "") or "")
            detail = rationale or evidence or "Planner suggestion"
            res = _create_advice_candidate(
                client,
                advice_id=advice_id,
                title=title,
                detail=detail,
                category=str(getattr(task, "category", "other") or "other"),
                severity="urgent" if str(getattr(task, "tier", "")).lower() == "urgent" else "warning",
                source="planner",
                evidence={"day": day_label, "task_id": task_id, "action": str(getattr(task, "action", "") or ""), "evidence": evidence},
            )
            if isinstance(res, dict) and res.get("added") is True:
                created += 1
        except Exception as e:
            logger.debug("planner candidate create failed: %s", e)
    return created


def _create_snapshot_diff_candidates(
    client: SmartRimClient,
    prev: dict[str, Any] | None,
    curr: dict[str, Any] | None,
    *,
    day_label: str | None = None,
    state: "PollResult | None" = None,
) -> int:
    """Generate low-noise yellow candidates from day-over-day snapshot diffs."""
    if OBSERVE_ONLY or not isinstance(prev, dict) or not isinstance(curr, dict):
        return 0
    cooldowns = state.candidate_cooldowns if state is not None else None
    if cooldowns is None and state is not None:
        state.candidate_cooldowns = {}
        cooldowns = state.candidate_cooldowns
    now = time.monotonic()
    cooldown_s = 1800.0

    def _num(d, k):
        v = d.get(k)
        try:
            return float(v)
        except (TypeError, ValueError):
            return None

    signals: list[dict[str, Any]] = []
    prev_food = _num(prev, "food_days")
    curr_food = _num(curr, "food_days")
    if prev_food is not None and curr_food is not None and (prev_food - curr_food) >= 1.0 and curr_food <= 5.0:
        signals.append({
            "key": "food_drop",
            "title": f"Food runway dropped to {curr_food:.1f} days",
            "detail": f"Food runway fell from {prev_food:.1f}d to {curr_food:.1f}d. Check meals/cooking/farming.",
            "category": "food",
            "severity": "urgent" if curr_food < 2.0 else "warning",
            "evidence": {"prev_food_days": prev_food, "curr_food_days": curr_food},
        })

    prev_col = _num(prev, "colonist_count")
    curr_col = _num(curr, "colonist_count")
    if prev_col is not None and curr_col is not None and curr_col < prev_col:
        signals.append({
            "key": "colonist_loss",
            "title": f"Colonist count dropped to {int(curr_col)}",
            "detail": f"Colonist count fell from {int(prev_col)} to {int(curr_col)}. Check injuries/deaths.",
            "category": "health",
            "severity": "urgent",
            "evidence": {"prev_colonist_count": prev_col, "curr_colonist_count": curr_col},
        })

    prev_mood = _num(prev, "min_mood")
    curr_mood = _num(curr, "min_mood")
    if prev_mood is not None and curr_mood is not None and (prev_mood - curr_mood) >= 15.0 and curr_mood <= 35.0:
        signals.append({
            "key": "mood_crash",
            "title": f"Minimum mood dropped to {curr_mood:.0f}%",
            "detail": f"Minimum mood fell from {prev_mood:.0f}% to {curr_mood:.0f}%. Risk of breaks.",
            "category": "mood",
            "severity": "warning",
            "evidence": {"prev_min_mood": prev_mood, "curr_min_mood": curr_mood},
        })

    created = 0
    for sig in signals:
        key = str(sig["key"])
        if isinstance(cooldowns, dict):
            last = cooldowns.get(key)
            if last is not None and (now - last) < cooldown_s:
                continue
        advice_id = f"diff-{key}-{str(day_label or 'day').replace('/', '-').replace(' ', '_')}"
        res = _create_advice_candidate(
            client,
            advice_id=advice_id,
            title=sig["title"],
            detail=sig["detail"],
            category=sig["category"],
            severity=sig["severity"],
            source="monitor",
            evidence={"day": day_label, **(sig.get("evidence") or {})},
        )
        if isinstance(res, dict) and res.get("added") is not False and not str(res.get("error") or ""):
            if isinstance(cooldowns, dict):
                cooldowns[key] = now
            if res.get("added") is True:
                created += 1
    return created


def _say_visible(client: SmartRimClient, text: str, source: str = "monitor",
                 advice_id: str | None = None) -> dict[str, Any]:
    """Show advice in-game without overlapping the colonist bar.

    Observe-only mode emits no advice at all. Adviser mode pushes to the
    Counselor Advice Window (counselor.advice.push) for a readable, non-blocking
    history. We intentionally avoid the top-left Messages.Message "say" channel
    because it overlaps colonist portraits.
    """
    if OBSERVE_ONLY:
        return {"shown": False, "reason": "observe_only"}
    if not advice_id:
        from smartrim import advice_log
        advice_id = advice_log.new_advice_id()
    result: dict[str, Any] = {"shown": False, "advice_id": advice_id, "channel": "advice_window"}
    with contextlib.suppress(Exception):
        push_result = client.push_advice(text, source=source, advice_id=advice_id)  # best-effort
        if isinstance(push_result, dict):
            result["push"] = push_result
            result["shown"] = bool(push_result.get("pushed", True))
        else:
            result["shown"] = push_result is not False
    return result


# Advice rows from the last daily status that was actually shown in game. The
# say runs off the poll loop (a slow LLM would block it), so it appends here and
# the next planner turn drains the buffer - one writer for the board either way.
_ADVICE_ROWS: list[dict] = []


def _record_advice_rows(rows) -> int:
    """Keep the advice rows the player can see, for the planner to act on."""
    if not rows:
        return 0
    _ADVICE_ROWS.append({"rows": [dict(row) for row in rows]})
    return len(rows)


def _drain_advice_rows() -> list[dict]:
    """Take the pending advice rows (the board owns them after this)."""
    rows: list[dict] = []
    for entry in _ADVICE_ROWS:
        rows.extend(entry.get("rows") or [])
    _ADVICE_ROWS.clear()
    return rows


def _say_daily_message(client: SmartRimClient, conditions: dict[str, Any], slot: str | None = None) -> bool:
    """Display a daily status + advice message via the in-game say command."""
    if OBSERVE_ONLY:
        return False
    if _say_daily is None:
        return False
    try:
        hour = conditions.get("hour", 0) if isinstance(conditions, dict) else 0
        if slot is None:
            slot = "morning" if (isinstance(hour, int) and hour < 12) else "evening"
        use_llm = bool(globals().get("SAY_DAILY_USE_LLM", SAY_DAILY_USE_LLM))
        # Fetch supporting data from the provided client (may be a test double)
        # instead of the module-level SmartRim client, so this works without a live server.
        status = client.call_tool("get_status")
        alerts = client.call_tool("get_alerts")
        research = client.call_tool("get_research")
        resources = client.call_tool("get_resources")
        colonists = client.call_tool("list_colonists")
        message, _ = _say_daily.build_message(
            slot,
            use_llm=use_llm,
            conditions=conditions,
            status=status,
            alerts=alerts,
            research=research,
            resources=resources,
            colonists_param=colonists.get("colonists", []) if isinstance(colonists, dict) else [],
        )
        result = _say_visible(client, message)
        if isinstance(result, dict) and result.get("shown"):
            logger.info(f"Daily say ({slot}, hour {hour}): displayed {result.get('chars', 0)} chars")
            # Every line the player just read is also work the board must be able
            # to carry out: keep the rows so the planner turn can attach the
            # capability that performs them ("advice shown, nothing happens" is
            # the whole reason this wiring exists).
            _record_advice_rows(
                _say_daily.advice_rows(
                    slot,
                    use_llm=use_llm,
                    conditions=conditions,
                    status=status,
                    alerts=alerts,
                    research=research,
                    resources=resources,
                    colonists_param=colonists.get("colonists", [])
                    if isinstance(colonists, dict) else [],
                )
            )
            return True
        else:
            logger.warning(f"Daily say ({slot}): not shown: {result}")
            return False
    except (SmartRimError, OSError, ValueError, TypeError, KeyError, AttributeError, json.JSONDecodeError, RuntimeError) as e:
        logger.error(f"Daily say error: {e}")
        return False


# --- Phase 4 planner: the task board ----------------------------------------
#
# Two halves, deliberately split:
#
# * ``reflect`` (the LLM turn) runs **off** the poll loop through
#   ``submit_background`` — a slow provider must never delay the reflex. It only
#   computes; it never touches the board.
# * applying the result runs **in** the loop on the next poll, so the main loop
#   stays the single writer to ``tasks.json``.
#
# The Phase 5 tail of the loop hangs off the same split: a gap the board cannot
# fix (no recipe, no tool) is turned into a *proposal* off the loop, parked in
# ``memory/capabilities/pending/`` for a human. Proposing never runs anything.

try:
    from smartrim import capability_store as _capability_store
except ImportError:  # pragma: no cover - ships with the package
    _capability_store = None


def _planner_run_id():
    """The run the planner's artifacts belong to (never the sentinel).

    ``None`` when no run is known: falling back to RUN_ID yields the
    "current-run" sentinel, which advice_log then tries to open as a path.
    """
    return config.resolve_run_id()


def _planner_alert_signature(alerts):
    return tuple(sorted(
        (str(alert.get("type") or ""), str(alert.get("category") or ""),
         re.sub(r"\d+(?:\.\d+)?", "#", str(alert.get("message") or "").lower()))
        for alert in (alerts or []) if isinstance(alert, dict)
    ))


def _planner_inputs(client: SmartRimClient, status_now, conditions, alerts, day_label):
    """Everything ``reflect`` needs, gathered in the loop (the cheap part).

    Only what a consumer reads: ``reflect`` takes summary/alerts/lessons/board/
    gaps/vocabulary, and ``_apply_planner`` re-reads vocabulary and gaps. The
    ranked-advice list used to be computed here (a lesson-store query) and
    dropped on the floor, along with ``day`` and ``survey``.
    """
    summary, _situation_now, _actions, _linked = _advice_context(
        client, status_now, conditions, alerts)
    game_state = _counselor.game_state() if _counselor is not None else {}
    lessons = _situation.load_lessons() if _situation else []
    vocabulary = _tasks.action_vocabulary(capability_registry.get_default())
    signatures = _tasks.action_signatures(capability_registry.get_default())
    build_defs = _tasks.build_defs(client)
    projects = _tasks.research_projects(client)
    survey = _survey.latest_survey() if _survey is not None else None
    gaps = _tasks.collect_gaps(summary, game_state, survey=survey)
    board = _tasks.load_board()
    # The advice the player was just shown, drained into this turn: a displayed
    # line the board cannot carry out is the one thing the project exists to fix.
    advice = _drain_advice_rows()
    return {
        "summary": summary,
        "alerts": alerts,
        "lessons": lessons,
        "board": board,
        "gaps": gaps,
        "advice": advice,
        "vocabulary": vocabulary,
        "signatures": signatures,
        "build_defs": build_defs,
        "research_projects": projects,
        "alert_signature": _planner_alert_signature(alerts),
        "gap_keys": _tasks.gap_keys(gaps),
        # Re-read against *this* survey, not whatever is newest later: the
        # day-roll survey is written off the loop and can land mid-turn, and
        # comparing the two would discard a valid plan for evidence that did
        # not change.
        "survey": survey,
    }


def _submit_planner(state: "PollResult") -> None:
    """Queue a reflect turn if one is not already running."""
    if _tasks is None or state.planner_future is not None:
        return
    pending = getattr(state, "planner_inputs", None)
    if pending is None:
        return
    if pending.get("vocabulary") is None:
        return
    state.planner_future = submit_background(
        _tasks.reflect,
        pending["summary"],
        pending["alerts"],
        pending["lessons"],
        pending["board"],
        pending["gaps"],
        pending["vocabulary"],
        action_signatures=pending.get("signatures"),
        build_defs=pending.get("build_defs"),
        research_projects=pending.get("research_projects"),
        advice=pending.get("advice"),
    )


def _apply_planner(client: SmartRimClient, state: "PollResult", day_label, days_now,
                   status_now=None, conditions=None, alerts=None) -> None:
    """Apply a finished reflect turn: merge, auto-resolve, expire, dispatch, say."""
    if _tasks is None or state.planner_future is None or not state.planner_future.done():
        return
    future = state.planner_future
    state.planner_future = None
    pending = getattr(state, "planner_inputs", None) or {}
    try:
        result = future.result()
    except Exception as e:  # a dead LLM turn must not stop the loop
        logger.error(f"planner turn failed: {e}")
        return
    if status_now is not None and alerts is not None and pending.get("gap_keys") is not None:
        current_summary, _situation_now, _actions, _linked = _advice_context(
            client, status_now, conditions or {}, alerts)
        game_state = _counselor.game_state() if _counselor is not None else {}
        current_gaps = _tasks.collect_gaps(
            current_summary, game_state, survey=pending.get("survey"),
        )
        if (_tasks.gap_keys(current_gaps) != set(pending.get("gap_keys") or ()) or
                _planner_alert_signature(alerts) != pending.get("alert_signature")):
            logger.info("Planner result discarded: colony evidence changed during the LLM turn")
            state.planner_inputs = None
            return
    vocabulary = pending.get("vocabulary") or set()
    gaps = pending.get("gaps") or []
    board, stats = _tasks.apply_plan(
        _tasks.load_board(), result, day=day_label, days_passed=days_now,
        known_actions=vocabulary, gaps=gaps,
    )
    _tasks.expire_stale(board, current_days_passed=days_now)
    # The board's back half: a finished task feeds the advice log once, and a
    # helped/failed verdict moves the lessons it was ranked from. Runs before
    # dispatch so its outcome_logged flags are durable no matter what happens
    # to the writes that follow.
    logged = _tasks.close_board_outcomes(board, run_id=_planner_run_id(),
                                        day=day_label)
    for row in logged:
        logger.info("Task outcome: %s -> %s (%s)", row["task_id"],
                    row["verdict"], row["note"])
    logger.info(
        "Planner board: %s (source=%s, errors=%s)",
        _tasks.board_summary(board), stats.get("source"),
        len(stats.get("errors") or []),
    )
    # Dispatch is an intervention, so observe-only never does it; the gate below
    # is the same kill-switch + dry-run pair the reflex layer uses.
    try:
        if adviser_acts(OBSERVE_ONLY):
            _tasks.dispatch_plan(board, client=client,
                                 registry=capability_registry.get_default(),
                                 current_day=day_label)
    except Exception as e:  # a failed write must not cost the board its state
        logger.error("planner dispatch failed: %s", e)
    finally:
        # Saved *after* dispatch, never before: dispatch_plan mutates the board
        # it is handed (task.executed, retry_count, status). A mutation that
        # never reaches the file leaves the next poll to reload the
        # pre-dispatch board, so task_verdict credits nobody and the retry cap
        # resets every turn.
        _tasks.save_board(board)
        # Push task board to mod UI (best-effort)
        try:
            task_dicts = [t.to_dict() if hasattr(t, "to_dict") else t for t in _tasks.rank(board, limit=30)]
            client.push_tasks(task_dicts, plan=_tasks.plan_text(board))
        except Exception:
            pass
    # Surface top planner advice as yellow candidates for player triage (deduped).
    try:
        _create_planner_candidates(client, board, day_label=day_label, limit=2)
    except Exception as e:
        logger.debug("planner candidate surfacing failed: %s", e)

    # Phase 5: a gap with no action has no capability, so ask for one - off the
    # loop, once per gap, and never for a gap we already have a proposal for.
    if _capability_store is not None:
        try:
            _submit_proposals(state, gaps)
        except (OSError, ValueError, TypeError, KeyError,
                json.JSONDecodeError, RuntimeError) as e:
            logger.debug(f"capability proposal error: {e}")
    # Say the plan on a day-roll or when the top task changes — never per poll.
    top = _tasks.top_task(board)
    top_id = top.id if top is not None else None
    day_rolled = day_label != state.last_plan_say_day
    if top_id and (top_id != state.last_plan_top or day_rolled):
        _say_visible(client, _tasks.plan_text(board))
    state.last_plan_top = top_id
    state.last_plan_say_day = day_label


def _run_survey(client: SmartRimClient) -> dict | None:
    """Collect and persist one colony survey. Never raises.

    The survey belongs to observation, so it runs in every mode - including
    observe-only, the arm that exists to watch rather than act. A survey reads
    the game and writes only to ``runtime/``, which is not an intervention.
    """
    if _survey is None:
        return None
    try:
        survey = _survey.build_survey(client)
        if not survey.get("available"):
            logger.info("Survey skipped: %s", survey.get("reason") or "no data")
            return None
        path = _survey.save_survey(survey)
        logger.info("Survey written: %s (%s)", path, _survey.survey_summary(survey))
        return survey
    except (SmartRimError, OSError, ValueError, TypeError, KeyError,
            AttributeError, json.JSONDecodeError) as e:
        logger.error("survey failed: %s", e)
        return None


def _log_scheduled(client, status_now, conditions, alerts, day_label):
    from smartrim import advice_log
    _, _, actions, linked = _advice_context(client, status_now, conditions, alerts)
    days_now = status_now.get("daysPassed") if isinstance(status_now, dict) else None
    advice_log.log_advice(
        run_id=RUN_ID,
        snapshot_day=day_label or "unknown",
        days_passed=days_now,
        trigger="scheduled",
        severity="info",
        situation=f"Daily assessment for {day_label}",
        actions=actions,
        linked_lessons=linked,
        auto_paused=False,
    )


def _auto_event_cause(urgent):
    """Best-effort incident cause from the alerts behind an urgent advice record."""
    try:
        from smartrim.event_cause import derive_event_cause

        return derive_event_cause(urgent)
    except Exception as e:  # tagging must never block advice logging
        logger.debug(f"event_cause derivation failed: {e}")
        return None


def _log_urgent(client, status_now, conditions, alerts, urgent, day_label, advice_id=None):
    from smartrim import advice_log
    situation = "; ".join(a.get("message", "") for a in urgent)
    # Do not re-log an identical urgent situation that is still open for this run
    # (monitor restarts used to duplicate advice records and auto-pause counts).
    try:
        existing_id = advice_log.find_open_duplicate(RUN_ID, situation)
        if existing_id:
            return None
    except (OSError, json.JSONDecodeError, ValueError, TypeError, KeyError) as e:
        logger.debug("find_open_duplicate failed: %s", e)
    _, _, actions, linked = _advice_context(client, status_now, conditions, alerts)
    days_now = status_now.get("daysPassed") if isinstance(status_now, dict) else None
    advice_log.log_advice(
        run_id=RUN_ID,
        snapshot_day=day_label or "unknown",
        days_passed=days_now,
        trigger="reflex",
        severity="urgent",
        situation=situation,
        actions=actions if actions else [{
            "rank": 1,
            "action": "Pause game and assess",
            "rationale": "Reflex check triggered urgent alert",
        }],
        risks=[{"label": a.get("message", ""), "severity": "urgent"} for a in urgent],
        linked_lessons=linked,
        reflex_name=",".join(sorted({a.get("category", "") for a in urgent})),
        auto_paused=not REFLEX_ENABLED,
        event_cause=_auto_event_cause(urgent),
        advice_id=advice_id,
    )
    return situation


@dataclass
class PollResult:
    """Mutable state carried across poll iterations."""
    last_day: str | None = None
    snapshotted_day: str | None = None
    last_say_day: str | None = None
    last_say_hour: int | None = None
    consecutive_errors: int = 0
    poll_count: int = 0
    urgent_alerts: int = 0
    auto_pauses: int = 0
    reflex_snapshots: int = 0
    run_ended: bool = False
    last_sig: Any | None = None
    # Phase 4 planner: the in-flight reflect turn and the inputs it was built
    # from. The board itself is read from disk when the result is applied, so
    # this stays small enough to keep in memory between polls.
    planner_future: Any | None = None
    planner_inputs: Any | None = None
    last_plan_top: str | None = None
    last_plan_say_day: str | None = None
    # Phase 5: gap evidence keys this process already asked for a capability
    # proposal about (the pending/ directory is the durable half of that).
    proposed_evidence: set | None = None
    # Phase 1: snapshot-diff candidate generation (low-noise, cooldowned).
    last_snapshot_summary: dict[str, Any] | None = None
    candidate_cooldowns: dict[str, float] | None = None
    # Phase 2: per-task cooldown so a flapping detector cannot re-prompt every poll.
    verify_cooldowns: dict[str, float] | None = None


def _as_float(value: Any) -> float | None:
    try:
        return float(value) if value is not None else None
    except (TypeError, ValueError):
        return None


def _as_timestamp(value: Any) -> float | None:
    """Best-effort epoch seconds for a snapshot's ISO timestamp."""
    if not value:
        return None
    try:
        dt = datetime.fromisoformat(str(value).replace("Z", "+00:00"))
    except (TypeError, ValueError):
        return None
    try:
        return dt.timestamp()
    except (OSError, OverflowError, ValueError):
        return None


def _latest_snapshot_summary() -> dict[str, Any]:
    """Read the newest snapshot's summary (best-effort; {} when unavailable).

    Snapshot filenames are not chronological: ``day-9th of Jugust`` sorts after
    ``day-10th of Jugust``, so picking by name returns stale data after day 9.
    Select by the snapshot's own progression (``summary.days_passed``) then its
    timestamp, and fall back to file mtime for unparsable files.
    """
    try:
        run_id = RUN_ID if RUN_ID != UNSET_RUN_ID else config.resolve_run_id()
        snap_dir = config.snapshots_dir(run_id) if run_id else None
        if not snap_dir or not os.path.isdir(snap_dir):
            return {}
        best_summary: dict[str, Any] = {}
        best_key: tuple[float, float, float] | None = None
        for name in os.listdir(snap_dir):
            if not (name.startswith("day-") and name.endswith(".json")):
                continue
            path = os.path.join(snap_dir, name)
            try:
                with open(path, encoding="utf-8") as fh:
                    data = json.load(fh)
            except (OSError, ValueError, TypeError, json.JSONDecodeError):
                continue
            if not isinstance(data, dict):
                continue
            summary = data.get("summary")
            if not isinstance(summary, dict):
                summary = {}
            days = _as_float(summary.get("days_passed", summary.get("daysPassed")))
            stamp = _as_timestamp(data.get("timestamp"))
            try:
                mtime = os.path.getmtime(path)
            except OSError:
                mtime = 0.0
            key = (
                days if days is not None else float("-inf"),
                stamp if stamp is not None else float("-inf"),
                mtime,
            )
            if best_key is None or key > best_key:
                best_key = key
                best_summary = summary
        return best_summary
    except (OSError, ValueError, TypeError, json.JSONDecodeError):
        return {}


def _parse_task_ts(task: dict[str, Any]) -> datetime | None:
    raw = task.get("acceptedAt") or task.get("accepted_at") or task.get("createdAt") or task.get("created_at")
    if not raw:
        return None
    try:
        dt = datetime.fromisoformat(str(raw).replace("Z", "+00:00"))
        if dt.tzinfo is not None:
            dt = dt.astimezone().replace(tzinfo=None)
        return dt
    except (TypeError, ValueError):
        return None


def _audited_player_task_update(
    client: SmartRimClient,
    task_id: str,
    patch: dict[str, Any],
    *,
    actor: str = "resolution_detector",
) -> Any:
    """Write a player task and record the attempt in the audit ledger.

    The task RPCs are not part of the capability catalog yet, so this cannot go
    through ``registry.dispatch``; it writes to the same ``actions.jsonl`` ledger
    the registry uses so no game write is invisible (full registry routing is
    tracked as P1-18).
    """
    from smartrim import action_audit

    result: Any = None
    error: str | None = None
    try:
        result = client.update_player_task(task_id, patch)
        return result
    except Exception as exc:
        error = str(exc)
        raise
    finally:
        action_audit.record_action(
            tool="tasks.player.update",
            arguments={"id": task_id, "patch": patch},
            result={"error": error} if error is not None else result,
            actor=actor,
            policy="write",
            executed=error is None,
        )


def _maybe_mark_verify_pending(
    client: SmartRimClient,
    conditions: dict[str, Any] | None = None,
    state: PollResult | None = None,
) -> None:
    """Best-effort Phase 2 resolution detection (opt-in via RESOLUTION_DETECTOR=1)."""
    if os.getenv("RESOLUTION_DETECTOR", "0").strip().lower() not in {"1", "true", "yes", "on"}:
        return
    # Observe-only must never mutate the game, even for a state-only task write.
    if OBSERVE_ONLY:
        return
    try:
        from smartrim import resolution_detector
        list_tasks = getattr(client, "list_player_tasks", None)
        updater = getattr(client, "update_player_task", None)
        if list_tasks is None or updater is None:
            return
        payload = list_tasks("active")
        tasks = payload.get("tasks") if isinstance(payload, dict) else None
        if not isinstance(tasks, list) or not tasks:
            return

        # Only consider tasks that have been active long enough to avoid instant prompts.
        min_age_s = float(os.getenv("RESOLUTION_MIN_AGE_SECONDS", "900"))
        cooldown_s = float(os.getenv("RESOLUTION_COOLDOWN_SECONDS", "900"))
        now = datetime.now()
        cooldowns = state.verify_cooldowns if state is not None else None
        if cooldowns is None:
            cooldowns = {}
            if state is not None:
                state.verify_cooldowns = cooldowns
        now_mono = time.monotonic()
        now_epoch = now.timestamp()
        eligible = []
        for task in tasks:
            if not isinstance(task, dict):
                continue
            task_id = str(task.get("id") or "").strip()
            if task_id and cooldowns.get(task_id, 0.0) > now_mono:
                continue  # still cooling down from the last prompt
            # A snoozed task ("Later") carries a future ExpiresAt; leave it alone.
            snoozed_until = _as_timestamp(task.get("expiresAt") or task.get("expires_at"))
            if snoozed_until is not None and snoozed_until > now_epoch:
                continue
            ts = _parse_task_ts(task)
            if ts is None:
                continue  # conservative: no timestamp, no prompt
            if (now - ts).total_seconds() >= min_age_s:
                eligible.append(task)
        if not eligible:
            return

        alerts_payload = client.call_tool("get_alerts")
        active_alerts = alerts_payload.get("activeAlerts") if isinstance(alerts_payload, dict) else []
        if not isinstance(active_alerts, list):
            active_alerts = []

        summary = _latest_snapshot_summary()
        proposals = resolution_detector.detect_verify_pending(
            eligible,
            conditions=conditions or {},
            alerts=active_alerts,
            summary=summary,
        )
        for proposal in proposals[:10]:
            task_id = str(proposal.get("id") or "").strip()
            if not task_id:
                continue
            if cooldowns.get(task_id, 0.0) > now_mono:
                continue
            try:
                _audited_player_task_update(client, task_id, {
                    "state": "verify_pending",
                    "evidence": proposal.get("evidence", ""),
                })
                cooldowns[task_id] = now_mono + cooldown_s
            except Exception as e:
                logger.debug("verify_pending update failed for %s: %s", task_id, e)
    except Exception as e:
        logger.debug("verify_pending detection failed: %s", e)


def _drain_task_lifecycle_events(client: SmartRimClient) -> None:
    """Drain mod task lifecycle events and persist them to lifecycle_log (best-effort)."""
    try:
        from smartrim import advice_log, lifecycle_log
        drain = getattr(client, "drain_task_events", None)
        if drain is None:
            return
        payload = drain(100)
        events = payload.get("events") if isinstance(payload, dict) else None
        if not isinstance(events, list):
            return
        for evt in events:
            if not isinstance(evt, dict):
                continue
            event_type = str(evt.get("eventType") or evt.get("event_type") or "advice.state_changed")
            advice_id = str(evt.get("adviceId") or evt.get("advice_id") or evt.get("taskId") or evt.get("task_id") or "unknown")
            state_name = str(evt.get("state") or "candidate")
            reported_to = ["debrief_metadata"]
            if evt.get("reportedToTasklist") or evt.get("reported_to_tasklist"):
                reported_to.append("game_ui.tasklist")
            # Best-effort projection into advice_log for debrief metadata.
            projected_advice = False
            if advice_id and advice_id != "unknown":
                try:
                    rating = str(evt.get("rating") or "").strip().lower() or None
                    if state_name in {"active", "resolved", "dismissed", "expired", "verify_pending", "unrelated"}:
                        if rating and hasattr(advice_log, "set_fact_check"):
                            projected_advice = bool(advice_log.set_fact_check(
                                advice_id,
                                rating,
                                task_id=evt.get("taskId") or evt.get("task_id"),
                                state=state_name,
                                evidence=evt.get("resolutionEvidence") or evt.get("resolution_evidence"),
                                outcome_note=f"task_state:{state_name}",
                            ))
                        else:
                            projected_advice = bool(advice_log.update_outcome(advice_id, state_name, outcome_note=f"task_state:{state_name}"))
                except Exception:
                    projected_advice = False
            if projected_advice:
                reported_to.append("advice_log")
            lifecycle_log.log_event(
                event_type=event_type,
                advice_id=advice_id,
                task_id=evt.get("taskId") or evt.get("task_id"),
                run_id=config.resolve_run_id(),
                state=state_name,
                previous_state=evt.get("previousState") or evt.get("previous_state"),
                actor=evt.get("actor"),
                source=evt.get("source"),
                category=evt.get("category"),
                severity=evt.get("severity"),
                title=evt.get("title"),
                detail=evt.get("detail"),
                reported_to=reported_to,
            )
    except Exception as e:
        logger.debug("task lifecycle drain failed: %s", e)


def poll_once(client: SmartRimClient, state: PollResult) -> PollResult:
    """Perform one monitoring iteration. Mutates and returns ``state``."""
    global RUN_ID
    if RUN_ID == UNSET_RUN_ID:
        resolved = config.resolve_run_id()
        if resolved:
            RUN_ID = resolved
            config.RUN_ID = resolved
            if _REFLEX_ACTOR is not None:
                _REFLEX_ACTOR.rebind_run(resolved)
    # Ensure runtime directories exist so alert/snapshot writes never fail
    # on a fresh checkout (everything under runtime/ is disposable).
    ensure_dirs()
    try:
        conditions = client.call_tool("get_conditions")
        if not conditions or not isinstance(conditions, dict) or conditions.get("error"):
            state.consecutive_errors += 1
            if state.consecutive_errors >= 5:
                alert_dir = config.alerts_dir(RUN_ID, create=True)
                if alert_dir:
                    with open(os.path.join(alert_dir, "current.json"), "w") as f:
                        json.dump([{"type": "urgent", "category": "system", "message": f"SmartRim mod unreachable for {state.consecutive_errors} polls", "timestamp": datetime.now().isoformat()}], f, indent=2)
            return state

        state.consecutive_errors = 0
        _drain_task_lifecycle_events(client)
        _maybe_mark_verify_pending(client, conditions, state)
        status_now = client.call_tool("get_status")
        days_now = status_now.get("daysPassed") if isinstance(status_now, dict) else None
        if run_length_reached(days_now) and not state.run_ended:
            marker = write_run_end(
                client, RUN_ID, days_now, observe_only=OBSERVE_ONLY,
                urgent_alerts=state.urgent_alerts, auto_pauses=state.auto_pauses,
                stop_reason="run_length", reflex_snapshots=state.reflex_snapshots,
                arm=_run_arm(),
            )
            logger.info(f"RUN COMPLETE at {days_now} days (limit {RUN_DAYS}). Marker: {marker}")
            state.run_ended = True
            return state

        current_day = conditions.get("date")
        current_hour = conditions.get("hour", 0) if isinstance(conditions, dict) else 0
        day_rolled = False

        # Daily say: display status + advice at configured hours (default 6am and 6pm).
        # Display is observational (not an intervention), so it runs in every mode.
        try:
            if isinstance(current_hour, int) and current_hour in SAY_DAILY_HOURS:
                say_key = (current_day, current_hour)
                if say_key != (state.last_say_day, state.last_say_hour):
                    slot = "morning" if current_hour < 12 else "evening"
                    submit_background(_say_daily_message, client, conditions, slot=slot)
                    state.last_say_day = current_day
                    state.last_say_hour = current_hour
        except (SmartRimError, OSError, ValueError, TypeError, KeyError, AttributeError, json.JSONDecodeError, RuntimeError) as e:
            logger.error(f"Daily say check error: {e}")

        if current_day is not None and (state.last_day is None or current_day != state.last_day) and state.snapshotted_day != current_day:
            path = write_snapshot(client, current_day)
            logger.info(f"Snapshot written: {path}")
            state.snapshotted_day = current_day
            day_rolled = True
            closed_summary = None
            try:
                with open(path, encoding="utf-8") as fh:
                    closed = json.load(fh)
                closed_summary = closed.get("summary") if isinstance(closed, dict) else None
            except (OSError, json.JSONDecodeError, ValueError, TypeError) as e:
                logger.debug(f"snapshot read failed: {e}")
            if adviser_acts(OBSERVE_ONLY):
                try:
                    from smartrim import outcomes
                    outcomes.close_outcomes(closed_summary or {}, run_id=RUN_ID)
                    if close_action_outcomes is not None:
                        try:
                            close_action_outcomes(closed_summary or {}, run_id=RUN_ID)
                        except (OSError, json.JSONDecodeError, ValueError, TypeError, KeyError) as e:
                            logger.error(f"reflex outcome close error: {e}")
                except (OSError, json.JSONDecodeError, ValueError, TypeError, KeyError) as e:
                    logger.error(f"outcome close error: {e}")
            try:
                _create_snapshot_diff_candidates(
                    client,
                    state.last_snapshot_summary,
                    closed_summary if isinstance(closed_summary, dict) else None,
                    day_label=str(current_day),
                    state=state,
                )
            except Exception as e:
                logger.debug(f"snapshot-diff candidate error: {e}")
            if isinstance(closed_summary, dict):
                state.last_snapshot_summary = closed_summary
        if current_day is not None:
            state.last_day = current_day

        state.poll_count += 1
        alerts = run_reflex_checks(client)

        # Planner, half one: apply a reflect turn the background pool finished.
        if TASK_BOARD and _tasks is not None:
            try:
                _apply_planner(client, state, current_day, days_now,
                               status_now, conditions, alerts)
            except (OSError, ValueError, TypeError, KeyError,
                    json.JSONDecodeError, RuntimeError) as e:
                logger.error(f"planner apply error: {e}")

        alert_dir = config.alerts_dir(RUN_ID, create=True)
        if alert_dir:
            with open(os.path.join(alert_dir, "current.json"), "w") as f:
                json.dump(alerts, f, indent=2)

        # Verbose in-game "thinking": say the situation + ranked actions every
        # poll so the player sees the sidecar's reasoning and what it would do.
        # Read-only (no pause), so it runs in every mode. Off by default, and
        # superseded by the planner's board + plan say when TASK_BOARD is on.
        if SAY_THOUGHTS and not (TASK_BOARD and _tasks is not None):
            try:
                _say_thoughts(client, status_now, conditions, alerts, current_day)
            except (SmartRimError, OSError, ValueError, TypeError, KeyError,
                    AttributeError, json.JSONDecodeError, RuntimeError) as e:
                logger.debug(f"say_thoughts error: {e}")

        # Reflex first: act on this poll's alerts before the LLM-backed advice
        # work below, which can take minutes with a slow provider. Reflex acts
        # on any new alert signature, not only "urgent" ones: actions have their
        # own alert_match and preconditions.
        if alerts and _REFLEX_ACTOR is not None and adviser_acts(OBSERVE_ONLY):
            try:
                _snap_summary, situation, _, _ = _advice_context(
                    client, status_now, conditions, alerts)
                game_state = _counselor.game_state() if _counselor is not None else {}
                _REFLEX_ACTOR.evaluate(alerts, situation, game_state,
                                       current_day=current_day)
            except (SmartRimError, OSError, ValueError, TypeError, KeyError,
                    AttributeError, json.JSONDecodeError) as e:
                logger.error(f"reflex actor error: {e}")

        if day_rolled and adviser_acts(OBSERVE_ONLY):
            submit_background(_log_scheduled, client, status_now, conditions, alerts, current_day)
        if day_rolled and _survey is not None:
            # One survey per day: read-heavy, so off the loop; observation, so
            # every mode - the day roll is when the base is most likely to have
            # changed and when an operator most wants to see what it believes.
            submit_background(_run_survey, client)

        # Planner, half two: gather the inputs in the loop and queue the LLM turn
        # off it. Cadence rather than every poll: the board is durable, so the
        # value is in the refresh, not the frequency.
        if TASK_BOARD and _tasks is not None:
            try:
                if state.planner_future is None and (
                    state.poll_count % max(1, PLANNER_EVERY_POLLS) == 0
                ):
                    state.planner_inputs = _planner_inputs(
                        client, status_now, conditions, alerts, current_day)
                    _submit_planner(state)
            except (SmartRimError, OSError, ValueError, TypeError, KeyError,
                    AttributeError, json.JSONDecodeError, RuntimeError) as e:
                logger.debug(f"planner submit error: {e}")

        # Counselor LLM: run off the poll loop at configured cadence.
        # Only runs when COUNSELOR_MODE is "counselor" or "direct_control".
        if _counselor_enabled(OBSERVE_ONLY) and _counselor_llm is not None:
            global _counselor_future, _counselor_last_poll
            try:
                if _counselor_future is None and (
                    state.poll_count - _counselor_last_poll >= max(1, COUNSELOR_EVERY_POLLS)
                ):
                    _counselor_last_poll = state.poll_count
                    _counselor_future = submit_background(_run_counselor_llm, client, status_now, conditions, alerts, current_day)
            except (SmartRimError, OSError, ValueError, TypeError, KeyError,
                    AttributeError, json.JSONDecodeError, RuntimeError) as e:
                logger.debug(f"counselor submit error: {e}")

        # Apply finished counselor LLM turn
        if _counselor_enabled(OBSERVE_ONLY) and _counselor_llm is not None and _counselor_future is not None:
            try:
                if _counselor_future.done():
                    _apply_counselor_llm(client, _counselor_future, current_day, status_now)
                    _counselor_future = None
            except Exception as e:
                logger.error(f"counselor apply error: {e}")
                _counselor_future = None

        urgent = [a for a in alerts if a.get("type") == "urgent"]
        _sig = tuple(sorted((a.get("type"), a.get("category"), a.get("message")) for a in alerts))
        if _sig != state.last_sig:
            state.last_sig = _sig
            _save_last_sig(_sig)
            if urgent:
                state.urgent_alerts += 1
                logger.warning(f"{len(alerts)} alert(s) ({len(urgent)} urgent)")
                # Display the urgent situation in-game via say (all modes).
                from smartrim import advice_log as _advice_log
                urgent_advice_id = _advice_log.new_advice_id()
                try:
                    msg = "URGENT: " + "; ".join(a.get("message", "") for a in urgent)
                    if adviser_acts(OBSERVE_ONLY):
                        try:
                            _, _, actions, _ = _advice_context(client, status_now, conditions, alerts)
                            if actions:
                                msg += " | Advice: " + "; ".join(ac.get("action", "") for ac in actions)
                        except (OSError, ValueError, TypeError, KeyError, AttributeError, json.JSONDecodeError):
                            pass
                    _say_visible(client, msg, advice_id=urgent_advice_id)
                    _create_advice_candidate(
                        client,
                        advice_id=urgent_advice_id,
                        title=(urgent[0].get("message", "Urgent alert") if urgent else "Urgent alert"),
                        detail=msg,
                        category=str(urgent[0].get("category", "urgent")) if urgent else "urgent",
                        severity="urgent",
                        source="monitor",
                        evidence={"day": current_day, "alerts": [a.get("message") for a in urgent[:5]]},
                    )
                except (SmartRimError, OSError, ValueError, TypeError, KeyError, AttributeError, json.JSONDecodeError, RuntimeError) as e:
                    logger.error(f"say urgent error: {e}")
                if adviser_acts(OBSERVE_ONLY):
                    logged = True
                    try:
                        logged = _log_urgent(client, status_now, conditions, alerts, urgent, current_day, advice_id=urgent_advice_id) is not None
                    except (SmartRimError, OSError, ValueError, TypeError, KeyError, AttributeError, json.JSONDecodeError, RuntimeError) as e:
                        logger.error(f"advice log error: {e}")
                    # With reflex enabled the sidecar handles the threat; pausing
                    # repeatedly would freeze the fight it is trying to win.
                    if not REFLEX_ENABLED:
                        try:
                            with capability_registry.action_context("monitor"):
                                pause_result = client.call_tool("set_speed", {"action": "pause"})
                            pause_ok = (
                                isinstance(pause_result, dict)
                                and not pause_result.get("error")
                                and not pause_result.get("dry_run")
                                and pause_result.get("ok", True) is not False
                            )
                            if logged and pause_ok:
                                state.auto_pauses += 1
                        except SmartRimError as e:
                            logger.debug("set_speed pause failed: %s", e)
                try:
                    rpath = write_reflex_snapshot(client)
                    if rpath:
                        state.reflex_snapshots += 1
                        logger.info(f"Reflex snapshot: {rpath}")
                except (SmartRimError, OSError, ValueError, TypeError, KeyError, AttributeError, json.JSONDecodeError) as e:
                    logger.error(f"reflex snapshot error: {e}")
                if any(a.get("category") == "colony_death" for a in alerts) and not state.run_ended:
                    marker = write_run_end(
                        client, RUN_ID, days_now, observe_only=OBSERVE_ONLY,
                        urgent_alerts=state.urgent_alerts, auto_pauses=state.auto_pauses,
                        stop_reason="colony_death", reflex_snapshots=state.reflex_snapshots,
                        arm=_run_arm(),
                    )
                    logger.critical(f"COLONY DEATH. Marker: {marker}")
                    state.run_ended = True
            elif alerts:
                logger.info(f"{len(alerts)} alert(s): " + ", ".join(a.get("message", "") for a in alerts))
            else:
                logger.debug("No alerts.")

    except (SmartRimError, OSError, ValueError, TypeError, KeyError, AttributeError, json.JSONDecodeError, RuntimeError, ImportError) as e:
        state.consecutive_errors += 1
        logger.error(f"Error: {e}")
        if state.consecutive_errors >= 5:
            alert_dir = config.alerts_dir(RUN_ID, create=True)
            if alert_dir:
                with open(os.path.join(alert_dir, "current.json"), "w") as f:
                    json.dump([{"type": "urgent", "category": "system", "message": f"Monitor error: {e}", "timestamp": datetime.now().isoformat()}], f, indent=2)

    return state


def _run_meta_field(run_id: str, field: str):
    """One field from the run's meta.json, or None when it was never written."""
    path = config.run_file("meta.json", run_id)
    if not path or not os.path.exists(path):
        return None
    try:
        with open(path, encoding="utf-8") as f:
            meta = json.load(f)
    except (OSError, json.JSONDecodeError):
        return None
    return meta.get(field) if isinstance(meta, dict) else None


def _write_run_meta(client: SmartRimClient, run_id: str) -> str | None:
    """Record the run's map at startup: biome, name and size.

    Without this, ``summary.biome`` is ``None`` in every snapshot and biome-scoped
    lessons can never match — and the debrief bundle reports ``biome: unknown``
    for a run whose map it could have read in one call. Read-only, and written
    atomically next to the run's other metadata.
    """
    info: dict[str, Any] = {}
    with contextlib.suppress(SmartRimError, OSError, ValueError, TypeError, KeyError,
                             AttributeError):
        info = client.call_tool("get_map", {}) or {}
    size = info.get("sizeX"), info.get("sizeZ")
    payload = {
        "run_id": run_id,
        "created_by": "smartrim.monitor",
        "created_at": datetime.now().isoformat(timespec="seconds"),
        "biome": info.get("biome"),
        "map_name": info.get("name"),
        "map_size": [size[0], size[1]] if all(size) else None,
        # The schema lets an operator add a biome after the fact; the monitor
        # stamping "monitor" here keeps the two from being confused, and lets a
        # manual close_run marker carry the same provenance.
        "biome_source": "monitor" if info.get("biome") else None,
    }
    path = config.run_file("meta.json", run_id, create=True)
    if not path:
        return None
    tmp = path + ".tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(payload, f, indent=1)
    os.replace(tmp, path)
    return path


def _stop_requested() -> bool:
    """True when the operator asked the poll loop to return."""
    return os.path.exists(config.MONITOR_STOP_FILE)


def _consume_stop_request() -> bool:
    """Remove the stop file, reporting whether one was waiting."""
    try:
        os.remove(config.MONITOR_STOP_FILE)
        return True
    except FileNotFoundError:
        return False
    except OSError as e:
        logger.warning(f"Could not remove {config.MONITOR_STOP_FILE}: {e}")
        return True


def _sleep_until_next_poll(seconds: float) -> bool:
    """Sleep ``seconds`` in slices; return True once a stop is requested.

    A plain ``time.sleep(POLL_INTERVAL)`` made `monitor stop` wait a whole poll
    (or fall through to a hard kill) before the loop noticed. Slicing keeps the
    poll cadence identical while a stop lands within a fraction of a second.
    """
    deadline = time.monotonic() + max(0.0, seconds)
    while True:
        if _stop_requested():
            return True
        remaining = deadline - time.monotonic()
        if remaining <= 0:
            return False
        time.sleep(min(STOP_POLL_SECONDS, remaining))


def main() -> None:
    global OBSERVE_ONLY, RUN_ID
    # Configure the root logger before anything else, otherwise every logger.info()
    # below is discarded (no handlers) and the monitor appears silent.
    setup_logging(logging.INFO)
    OBSERVE_ONLY = configure_observe_only()
    # Exclude concurrent monitors before allocating a run id. Two processes that
    # scan the runtime tree first can otherwise reserve the same run-NNN id.
    if not _acquire_lock():
        return
    # A request left behind by a process that died before consuming it belongs
    # to *that* monitor. Discard it before allocating a run, or a fresh start
    # would shut itself down on its first poll.
    if _consume_stop_request():
        logger.info("Discarded a stale stop request from a previous monitor")
    try:
        if RUN_ID == UNSET_RUN_ID:
            RUN_ID = allocate_run_id("obs" if OBSERVE_ONLY else "adv")
            import smartrim.config as _cfg
            _cfg.RUN_ID = RUN_ID
            # The actor is built at import time with the placeholder; give it the real id
            # so the actions audit log and outcome closing agree on the same run.
            if _REFLEX_ACTOR is not None:
                _REFLEX_ACTOR.rebind_run(RUN_ID)
        # Resolved reflex state, spelled out — a stale REFLEX_KILL/DRY_RUN in the
        # launching shell silently overrides .env (dotenv never overrides real env).
        logger.info("Reflex resolved from env: REFLEX_KILL=%s REFLEX_DRY_RUN=%s REFLEX_PAUSE=%s",
                    os.getenv("REFLEX_KILL", "1"), os.getenv("REFLEX_DRY_RUN", "1"), os.getenv("REFLEX_PAUSE", "1"))
        if TASK_BOARD and _tasks is None:  # pragma: no cover - defensive
            logger.warning("TASK_BOARD is on but smartrim.tasks is unavailable; planner disabled")
        else:
            logger.info("Planner task board: TASK_BOARD=%s every %s poll(s)",
                        TASK_BOARD, PLANNER_EVERY_POLLS)
        if COUNSELOR_MODE != "off":
            logger.info("Counselor LLM: mode=%s every %s poll(s)", COUNSELOR_MODE, COUNSELOR_EVERY_POLLS)
        else:
            logger.info("Counselor LLM: disabled")
        write_active_run(RUN_ID, pid=os.getpid(), arm=_run_arm(), observe_only=OBSERVE_ONLY)
        ensure_dirs()
        # Any run left behind without an end.json was abandoned mid-run (game closed,
        # save dropped, monitor stopped). Close it now as inconclusive so it is never
        # mistaken for valid comparison data — but never the run we just allocated.
        if os.getenv("AUTO_CLOSE_ABANDONED", "1") != "0":
            try:
                from smartrim import runmarker

                runmarker.close_abandoned_runs(exclude=RUN_ID,
                                               log=lambda msg: logger.info(msg))
            except Exception as e:  # the sweep must never block the monitor
                logger.error(f"abandoned-run closeout failed: {e}")
        client = SmartRimClient(MOD_URL, delay=MOD_DELAY)
        # Load the client's explicit supported-tool catalog once at startup.
        # Read-only and harmless: it feeds validation and the write-policy gate.
        try:
            capability_registry.bootstrap(client)
        except Exception as e:  # never block the monitor on catalog discovery
            logger.warning(f"capability registry bootstrap failed: {e}")
        # A shipped recipe that names a tool the deployed mod does not answer
        # fails at its first missing step, after the writes before it landed.
        # Say so at startup instead: the log names the recipe and the tool.
        try:
            from smartrim import recipes as _recipes

            registry_now = capability_registry.get_default()
            if registry_now is not None:
                for recipe_id, errors in _recipes.validate_shipped(registry_now).items():
                    for error in errors:
                        logger.warning(f"recipe {recipe_id} cannot run: {error}")
        except Exception as e:  # validation must never block the monitor
            logger.debug(f"recipe validation skipped: {e}")

        # Record the map the run is playing on, so every snapshot's `summary.biome`
        # is populated (biome-scoped lessons can match) and the end marker carries it.
        # One read-only call; a failure degrades lesson scoping, never the run.
        try:
            meta = _write_run_meta(client, RUN_ID)
            if meta:
                logger.info(f"Run meta written: {meta}")
        except (SmartRimError, OSError, ValueError, TypeError, KeyError,
                AttributeError, json.JSONDecodeError) as e:
            logger.debug(f"run meta not written: {e}")

        logger.info(f"Reflex monitor started. Polling every {POLL_INTERVAL}s (PID {os.getpid()}) "
                    f"run={RUN_ID} observe_only={OBSERVE_ONLY}")
        logger.info(f"Runtime: {config.run_dir(RUN_ID)}")

        state = PollResult(last_sig=_load_last_sig())
        while not state.run_ended:
            # Check before polling too: a stop requested while the previous poll
            # was running should not cost another full snapshot/LLM cycle.
            if _consume_stop_request():
                logger.info("Stop requested by operator; shutting down")
                break
            state = poll_once(client, state)
            # Optional timelapse capture at configured hours
            try:
                from smartrim.timelapse import capture, should_capture_now
                if adviser_acts(OBSERVE_ONLY) and should_capture_now():
                    logger.info("Timelapse capture triggered")
                    capture_result = capture()
                    logger.info(f"Timelapse capture: {capture_result}")
            except Exception as e:
                logger.debug(f"Timelapse capture failed: {e}")
            if _sleep_until_next_poll(POLL_INTERVAL):
                _consume_stop_request()
                logger.info("Stop requested by operator; shutting down")
                break
    finally:
        shutdown_background()
        clear_active_run(pid=os.getpid())
        _release_lock()


if __name__ == "__main__":
    main()
