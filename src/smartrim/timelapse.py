"""Timelapse capture for SmartRim.

Takes in-game screenshots at configured hours (default 6am and 6pm) and compiles
them into an animated GIF so the colony's growth can be reviewed as a timelapse.

Usage:
    python -m smartrim.timelapse capture [--run-id ID]   # take one screenshot now
    python -m smartrim.timelapse build [--run-id ID]     # compile GIF
    python -m smartrim.timelapse list [--run-id ID]      # list captures
    python -m smartrim.timelapse status                  # show config
"""

import argparse
import contextlib
import json
import ntpath
import os
import re
import shutil
from collections import Counter
from datetime import datetime

try:
    from smartrim import config
    from smartrim.config import UNSET_RUN_ID, resolve_run_id
except ImportError:  # pragma: no cover - direct execution fallback
    config = None
    UNSET_RUN_ID = "current-run"

    def resolve_run_id():
        env_id = os.getenv("RUN_ID", "").strip()
        return env_id if env_id and env_id != UNSET_RUN_ID else None


# Optional override for tests/tooling; None means runtime/<run_id>/timelapse.
TIMELAPSE_DIR: str | None = None
TIMELAPSE_HOURS = [int(h.strip()) for h in os.getenv("TIMELAPSE_HOURS", "6,18").split(",") if h.strip().isdigit()]
TIMELAPSE_ENABLED = os.getenv("TIMELAPSE_ENABLED", "1") == "1"

_CAPTURE_LABEL_MAX = 100
_SCREENSHOT_DIALOG_TYPES = frozenset({"Dialog_SaveFileList_Save"})
_WINDOWS_RESERVED_NAMES = frozenset(
    {"con", "prn", "aux", "nul", "clock$", "conin$", "conout$"}
    | {f"com{i}" for i in range(1, 10)}
    | {f"lpt{i}" for i in range(1, 10)}
)


def _resolve_run(run_id=None):
    """Concrete run id for an operation, or None when no run is known.

    The ``current-run`` sentinel is never used as a directory name.
    """
    rid = str(run_id or resolve_run_id() or "").strip()
    return None if not rid or rid == UNSET_RUN_ID else rid


def _run_dir(run_id=None, create=True):
    """Return (dir, run_id). Only creates the directory when ``create`` is True.

    Reading timelapse state must never create ``runtime/<run>/timelapse`` — that
    used to leave an empty ``current-run`` folder just by opening the TUI tab.
    """
    rid = _resolve_run(run_id)
    if rid is None:
        return None, None
    if TIMELAPSE_DIR:
        d = os.path.join(TIMELAPSE_DIR, rid)
        if create:
            os.makedirs(d, exist_ok=True)
    elif config is not None:
        d = config.timelapse_dir(rid, create=create)
    else:  # pragma: no cover
        return None, None
    return d, rid


def _index_path(run_id=None, create=False):
    d, _ = _run_dir(run_id, create=create)
    return os.path.join(d, "index.json") if d else None


def _load_index(run_id=None):
    p = _index_path(run_id)
    if p and os.path.exists(p):
        try:
            with open(p, encoding="utf-8") as f:
                entries = json.load(f)
            return entries if isinstance(entries, list) else []
        except (OSError, json.JSONDecodeError):
            return []
    return []


def _write_index_unlocked(path, entries):
    from smartrim.action_controls import atomic_write_text

    atomic_write_text(path, json.dumps(entries, indent=2) + "\n")


def _save_index(entries, run_id=None):
    """Atomically publish a complete index under a cross-process lock."""
    from smartrim.file_lock import exclusive_lock

    p = _index_path(run_id, create=True)
    if p is None:
        raise ValueError("no active run to save captures for")
    os.makedirs(os.path.dirname(p), exist_ok=True)
    with exclusive_lock(p + ".lock", timeout=5):
        _write_index_unlocked(p, entries)


def _append_index_entry(entry, run_id=None):
    """Serialize the complete read/append/replace cycle for one capture."""
    from smartrim.file_lock import exclusive_lock

    p = _index_path(run_id, create=True)
    if p is None:
        raise ValueError("no active run to save captures for")
    os.makedirs(os.path.dirname(p), exist_ok=True)
    with exclusive_lock(p + ".lock", timeout=5):
        entries = _load_index(run_id)
        entries.append(entry)
        _write_index_unlocked(p, entries)


def _is_reserved_windows_name(name):
    stem = name.split(".", 1)[0].rstrip(" .").casefold()
    return stem in _WINDOWS_RESERVED_NAMES


def _sanitize_capture_label(label, timestamp):
    """Return one safe ASCII filename stem, rejecting path/device names."""
    if label is None or label == "":
        label = timestamp.strftime("capture-%Y%m%d-%H%M%S")
    if not isinstance(label, str):
        raise ValueError("capture label must be a string")
    if not label.strip():
        raise ValueError("capture label must not be empty")
    if any(ord(char) < 32 or ord(char) == 127 for char in label):
        raise ValueError("capture label must not contain control characters")
    if (
        "/" in label
        or "\\" in label
        or label in {".", ".."}
        or ntpath.isabs(label)
        or ntpath.splitdrive(label)[0]
    ):
        raise ValueError("capture label must be a single filename component")
    if _is_reserved_windows_name(label):
        raise ValueError("capture label uses a reserved filename")

    stem = re.sub(r"[^A-Za-z0-9._-]+", "-", label).strip(" .-_")
    stem = stem[:_CAPTURE_LABEL_MAX].rstrip(" .-_")
    if not stem:
        raise ValueError("capture label has no safe filename characters")
    if _is_reserved_windows_name(stem):
        raise ValueError("capture label uses a reserved filename")
    return stem


def _reserve_capture_path(dest_dir, stem):
    """Reserve a collision-free destination without overwriting an existing file."""
    suffix = 0
    while True:
        name = f"{stem}.png" if suffix == 0 else f"{stem}-{suffix}.png"
        dest = os.path.join(dest_dir, name)
        try:
            with open(dest, "xb"):
                pass
        except FileExistsError:
            suffix += 1
            continue
        return dest


def _tool_failed(result):
    return isinstance(result, dict) and bool(
        result.get("error") or result.get("ok") is False or result.get("success") is False
    )


def _tool_succeeded(result):
    return isinstance(result, dict) and not _tool_failed(result) and not result.get("dry_run")


def _tool_error(result, fallback):
    if isinstance(result, dict):
        return str(result.get("error") or result.get("message") or result.get("reason") or fallback)
    return fallback


def _status_speed(status):
    if "timeSpeed" in status:
        return status.get("timeSpeed")
    return status.get("speed")


def _status_paused(status):
    paused = status.get("paused")
    if isinstance(paused, bool):
        return paused
    speed = _status_speed(status)
    if isinstance(speed, str) and speed.strip().casefold() == "paused":
        return True
    if isinstance(speed, int) and not isinstance(speed, bool):
        return speed == 0
    if speed is not None:
        return False
    return None


def _snapshot_status(client):
    result = client.call_tool("get_status")
    if not isinstance(result, dict) or _tool_failed(result):
        raise RuntimeError(_tool_error(result, "invalid get_status response"))
    paused = _status_paused(result)
    if paused is None:
        raise RuntimeError("get_status did not report the player's pause state")
    return {
        "paused": paused,
        "speed": _status_speed(result),
        "daysPassed": result.get("daysPassed"),
    }


def _snapshot_windows(client):
    result = client.call_tool("list_windows")
    if not isinstance(result, dict) or _tool_failed(result):
        raise RuntimeError(_tool_error(result, "invalid list_windows response"))
    windows = result.get("windows")
    if not isinstance(windows, list) or any(not isinstance(w, dict) for w in windows):
        raise RuntimeError("list_windows did not report a window list")
    return tuple(dict(window) for window in windows)


def _window_fingerprint(window):
    window_type = window.get("type")
    if not isinstance(window_type, str) or not window_type:
        return None
    for key in ("id", "windowId", "instanceId"):
        if window.get(key) is not None:
            return window_type, key, str(window[key])
    title = window.get("title")
    return window_type, "title", "" if title is None else str(title)


def _window_index(window):
    index = window.get("index")
    return index if isinstance(index, int) and not isinstance(index, bool) and index >= 0 else None


def _close_screenshot_dialogs(client, prior_windows=None):
    """Close only newly opened, known screenshot dialogs; never unpause here."""
    if prior_windows is None:
        return []
    prior_fingerprints = [
        fingerprint
        for window in prior_windows
        if (fingerprint := _window_fingerprint(window)) is not None
    ]
    remaining = Counter(prior_fingerprints)
    try:
        current_windows = _snapshot_windows(client)
    except Exception as exc:
        return [f"could not inspect screenshot dialogs: {exc}"]

    matched_positions = set()
    for position, window in enumerate(current_windows):
        fingerprint = _window_fingerprint(window)
        if fingerprint is not None and remaining[fingerprint] > 0:
            remaining[fingerprint] -= 1
            matched_positions.add(position)
    unmatched_prior_types = {
        fingerprint[0] for fingerprint, count in remaining.items() if count > 0
    }

    targets = []
    for position, window in enumerate(current_windows):
        if position in matched_positions:
            continue
        fingerprint = _window_fingerprint(window)
        if fingerprint is None:
            continue
        # Without a stable id, a same-type window whose title changed cannot be
        # proven new. Leave it alone rather than risk closing the player's window.
        if fingerprint[0] in unmatched_prior_types:
            continue
        index = _window_index(window)
        if fingerprint[0] in _SCREENSHOT_DIALOG_TYPES and index is not None:
            targets.append((index, window))

    errors = []
    for index, _window in sorted(targets, key=lambda item: item[0], reverse=True):
        try:
            result = client.call_tool("window_action", {"index": index, "close": True})
        except Exception as exc:
            errors.append(f"could not close screenshot dialog: {exc}")
            continue
        if not _tool_succeeded(result):
            errors.append(
                "could not close screenshot dialog: "
                + _tool_error(result, "window_action did not execute")
            )
    return errors


def _speed_key(speed):
    if isinstance(speed, int) and not isinstance(speed, bool):
        return {0: "paused", 1: "normal", 2: "fast", 3: "superfast", 4: "ultrafast"}.get(
            speed, str(speed)
        )
    return str(speed).strip().casefold() if speed is not None else None


def _restore_time_state(client, prior_status, errors):
    """Restore observed pause/speed changes through the policy-gated speed tool."""
    if prior_status is None:
        return
    current = None
    try:
        result = client.call_tool("get_status")
        if isinstance(result, dict) and not _tool_failed(result):
            paused = _status_paused(result)
            if paused is not None:
                current = {"paused": paused, "speed": _status_speed(result)}
    except Exception:
        pass

    wanted_paused = prior_status["paused"]
    expected_speed = _speed_key(prior_status.get("speed"))
    current_speed = _speed_key(current.get("speed")) if current is not None else None
    speed_changed = (
        expected_speed is not None
        and current_speed is not None
        and expected_speed != current_speed
    )
    # SmartRim exposes only pause/unpause. Re-applying unpause restores its
    # configured (last human-selected) speed if a running capture changed it.
    if (
        current is not None
        and current["paused"] == wanted_paused
        and (wanted_paused or not speed_changed)
    ):
        return
    action = "pause" if wanted_paused else "unpause"
    try:
        result = client.call_tool("set_speed", {"action": action})
    except Exception as exc:
        errors.append(f"could not restore game pause state: {exc}")
        return
    if not _tool_succeeded(result):
        errors.append(
            "could not restore game pause state: "
            + _tool_error(result, "set_speed did not execute")
        )
        return

    if isinstance(result, dict):
        restored_paused = _status_paused(result)
        if restored_paused is not None and restored_paused != wanted_paused:
            errors.append("game pause state did not match the pre-capture state")
        expected_speed = _speed_key(prior_status.get("speed"))
        restored_speed = _speed_key(_status_speed(result))
        if expected_speed is not None and restored_speed not in (None, expected_speed):
            errors.append(
                f"game speed did not match the pre-capture state: {restored_speed}"
            )


def _restore_capture_state(client, prior_status, prior_windows):
    """Best-effort cleanup that always attempts both window and time restoration."""
    errors = []
    try:
        errors.extend(_close_screenshot_dialogs(client, prior_windows))
    except Exception as exc:
        errors.append(f"could not restore screenshot windows: {exc}")
    try:
        _restore_time_state(client, prior_status, errors)
    except Exception as exc:
        errors.append(f"could not restore game time state: {exc}")
    return errors


def _with_cleanup_errors(result, errors):
    if errors:
        return {**result, "cleanup_error": "; ".join(dict.fromkeys(errors))}
    return result


def capture(run_id=None, label=None):
    """Take one screenshot now. Returns dict with path or error.

    Captures the region covering all colonists (the base area) with a margin,
    zoomed out enough to see the whole base, without disturbing the player camera.
    """
    ts = datetime.now()
    try:
        stem = _sanitize_capture_label(label, ts)
    except ValueError as exc:
        return {"error": str(exc)}

    dest_dir, rid = _run_dir(run_id, create=True)
    if dest_dir is None:
        return {"error": "no active run: start the monitor or pass --run-id"}

    from smartrim.game_client import SmartRimClient
    client = SmartRimClient(os.getenv("MOD_URL", "http://127.0.0.1:8788/"), delay=0.15)

    # Determine region covering all colonists (base area) with margin.
    try:
        lc = client.call_tool("list_colonists")
        xs, zs = [], []
        for col in (lc.get("colonists") if isinstance(lc, dict) else []) or []:
            try:
                p = client.call_tool("get_pawn", {"id": col["id"]})
                if isinstance(p, dict) and "x" in p and "z" in p:
                    xs.append(p["x"])
                    zs.append(p["z"])
            except Exception:
                pass
        gm = client.call_tool("get_map")
        size_x = gm.get("sizeX", 250) if isinstance(gm, dict) else 250
        size_z = gm.get("sizeZ", 250) if isinstance(gm, dict) else 250
        if xs:
            margin = 35
            x0 = max(0, min(xs) - margin)
            z0 = max(0, min(zs) - margin)
            x1 = min(size_x - 1, max(xs) + margin)
            z1 = min(size_z - 1, max(zs) + margin)
            w = x1 - x0 + 1
            h = z1 - z0 + 1
        else:
            x0 = max(0, size_x // 2 - 60)
            z0 = max(0, size_z // 2 - 60)
            w, h = 120, 120
    except Exception as exc:
        return {"error": str(exc)}

    prior_status = prior_windows = None
    result = None
    cleanup_errors = []
    try:
        status = _snapshot_status(client)
        windows = _snapshot_windows(client)
        prior_status, prior_windows = status, windows
        res = client.call_tool(
            "screenshot",
            {"x": x0, "z": z0, "w": w, "h": h, "include_ui": False},
        )
        if not isinstance(res, dict):
            result = {"error": "screenshot returned an invalid response"}
        elif _tool_failed(res):
            result = dict(res)
            result.setdefault("error", _tool_error(res, "screenshot failed"))
        else:
            src_path = res.get("path")
            if not isinstance(src_path, str) or not os.path.isfile(src_path):
                result = {"error": f"screenshot file not found: {src_path}"}
    except Exception as exc:
        result = {"error": str(exc)}
    finally:
        cleanup_errors = _restore_capture_state(client, prior_status, prior_windows)

    if result is not None:
        return _with_cleanup_errors(result, cleanup_errors)

    dest = None
    try:
        dest = _reserve_capture_path(dest_dir, stem)
        # Resize to a manageable size for timelapse (max 1024px) if Pillow is available.
        try:
            from PIL import Image
            with Image.open(src_path) as im:
                im.thumbnail((1024, 1024))
                im.save(dest)
        except Exception:
            shutil.copy2(src_path, dest)

        # Game day/hour if available; the snapshot is a fallback if status changed.
        day = prior_status.get("daysPassed") if prior_status else None
        hour = None
        try:
            st = client.call_tool("get_status")
            if isinstance(st, dict) and not _tool_failed(st):
                day = st.get("daysPassed")
        except Exception:
            pass
        try:
            cond = client.call_tool("get_conditions")
            if isinstance(cond, dict) and not _tool_failed(cond):
                hour = cond.get("hour")
        except Exception:
            pass

        _append_index_entry(
            {
                "file": os.path.basename(dest),
                "timestamp": ts.isoformat(),
                "day": day,
                "hour": hour,
            },
            rid,
        )
    except Exception as exc:
        if dest is not None:
            with contextlib.suppress(OSError):
                os.remove(dest)
        return _with_cleanup_errors({"error": str(exc)}, cleanup_errors)

    return _with_cleanup_errors(
        {"ok": True, "path": dest, "run_id": rid, "day": day, "hour": hour},
        cleanup_errors,
    )


def list_captures(run_id=None):
    """List captures for a run without creating any directory."""
    d, rid = _run_dir(run_id, create=False)
    if d is None:
        return {"run_id": None, "dir": None, "index": [], "files": []}
    entries = _load_index(rid)
    # also include any png not in index
    files = sorted(f for f in os.listdir(d) if f.lower().endswith(".png")) if os.path.isdir(d) else []
    return {"run_id": rid, "dir": d, "index": entries, "files": files}


def build_gif(run_id=None, output=None, duration=800):
    """Compile captures into an animated GIF. Requires Pillow."""
    try:
        from PIL import Image
    except ImportError:
        return {"error": "Pillow not installed. pip install Pillow"}
    d, _rid = _run_dir(run_id, create=False)
    if d is None:
        return {"error": "no active run: start the monitor or pass --run-id"}
    files = sorted(f for f in os.listdir(d) if f.lower().endswith(".png")) if os.path.isdir(d) else []
    if not files:
        return {"error": "no captures found"}
    images = []
    for f in files:
        try:
            images.append(Image.open(os.path.join(d, f)).convert("RGBA"))
        except Exception:
            continue
    if not images:
        return {"error": "no readable images"}
    out = output or os.path.join(d, "timelapse.gif")
    images[0].save(out, save_all=True, append_images=images[1:], duration=duration, loop=0)
    return {"ok": True, "output": out, "frames": len(images)}


def should_capture_now():
    """Return True if current hour is a configured timelapse hour and not already captured this hour."""
    if not TIMELAPSE_ENABLED:
        return False
    if _resolve_run() is None:
        return False
    now = datetime.now()
    if now.hour not in TIMELAPSE_HOURS:
        return False
    entries = _load_index()
    # check if any capture in same hour today
    for e in entries:
        try:
            ts = datetime.fromisoformat(e.get("timestamp", ""))
            if ts.date() == now.date() and ts.hour == now.hour:
                return False
        except ValueError:
            continue
    return True


def main(argv=None):
    parser = argparse.ArgumentParser(description="SmartRim timelapse")
    sub = parser.add_subparsers(dest="cmd")
    c = sub.add_parser("capture")
    c.add_argument("--run-id", default=None)
    c.add_argument("--label", default=None)
    b = sub.add_parser("build")
    b.add_argument("--run-id", default=None)
    b.add_argument("--output", default=None)
    b.add_argument("--duration", type=int, default=800)
    listp = sub.add_parser("list")
    listp.add_argument("--run-id", default=None)
    sub.add_parser("status")
    args = parser.parse_args(argv)

    if args.cmd == "capture":
        print(json.dumps(capture(args.run_id, args.label), indent=2))
        return 0
    if args.cmd == "build":
        print(json.dumps(build_gif(args.run_id, args.output, args.duration), indent=2))
        return 0
    if args.cmd == "list":
        print(json.dumps(list_captures(args.run_id), indent=2))
        return 0
    if args.cmd == "status":
        print(f"TIMELAPSE_ENABLED={TIMELAPSE_ENABLED}")
        print(f"TIMELAPSE_HOURS={TIMELAPSE_HOURS}")
        print(f"TIMELAPSE_DIR={TIMELAPSE_DIR}")
        return 0
    parser.print_help()
    return 0


if __name__ == "__main__":
    import sys
    sys.exit(main())
