#!/usr/bin/env bash
# SmartRim Sidecar — Monitor Watchdog
# Restarts the monitor with the safety mode recorded for the active run.

set -euo pipefail

repoRoot=$(CDPATH= cd -- "$(dirname -- "$0")" && pwd -P)
cd -- "$repoRoot"
scriptPath=$repoRoot/$(basename -- "$0")

detached=false
printSettings=false
checkInterval=15
while [ "$#" -gt 0 ]; do
    case "$1" in
        --detached)
            detached=true
            shift
            ;;
        --print-restart-settings)
            printSettings=true
            shift
            ;;
        --check-interval)
            if [ "$#" -lt 2 ] || ! [[ "$2" =~ ^[1-9][0-9]*$ ]] || [ "$2" -gt 86400 ]; then
                echo "ERROR: --check-interval requires an integer from 1 to 86400" >&2
                exit 2
            fi
            checkInterval=$2
            shift 2
            ;;
        *)
            echo "ERROR: Unknown argument: $1" >&2
            exit 2
            ;;
    esac
done

controlDir="$repoRoot/runtime/control"
mkdir -p "$controlDir"
stopFile="$controlDir/monitor.watchdog.stop"
logFile="$controlDir/monitor.watchdog.log"
pidFile="$controlDir/monitor.pid"
activeFile="$controlDir/active.json"
export MOD_URL="${MOD_URL:-http://localhost:8788/}"

write_log() {
    local line
    line="$(date '+%Y-%m-%d %H:%M:%S')  $*"
    printf '%s\n' "$line" | tee -a "$logFile"
}

if [ "$detached" = true ]; then
    nohup "$BASH" "$scriptPath" --check-interval "$checkInterval" > "$logFile" 2>&1 &
    echo "Watchdog started (detached). Log: $logFile"
    exit 0
fi

pythonExe=${SMARTRIM_PYTHON:-}
if [ -z "$pythonExe" ]; then
    if [ -f "$repoRoot/.venv/bin/python" ]; then
        pythonExe="$repoRoot/.venv/bin/python"
    elif [ -f "$repoRoot/.venv/Scripts/python.exe" ]; then
        pythonExe="$repoRoot/.venv/Scripts/python.exe"
    else
        pythonExe=$(command -v python3 || command -v python || true)
    fi
fi
if [ -z "$pythonExe" ] || ! command -v "$pythonExe" >/dev/null 2>&1; then
    echo "ERROR: Python 3.11+ was not found. Run ./install.sh first." >&2
    exit 1
fi
srcDir="$repoRoot/src"
export PYTHONPATH="$srcDir${PYTHONPATH:+:$PYTHONPATH}"

# Keep the restart-policy calculation identical to the PowerShell watchdog.
# Only the standard library is used, so safety settings remain inspectable even
# when an optional SmartRim dependency is currently missing.
settingsCode='import json
import os
import re
import sys
mode, path, last_run, last_observe, last_kill, last_dry = sys.argv[1:]
run_re = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._-]*$")
def valid_run(value):
    return bool(value and run_re.fullmatch(value) and not value.endswith((".", " ")) and value != "current-run")
def flag(value):
    if isinstance(value, bool):
        return value
    return str(value).strip().lower() in ("1", "true", "yes", "on")
active = None
malformed = False
if os.path.isfile(path):
    try:
        with open(path, encoding="utf-8") as handle:
            active = json.load(handle)
        if not isinstance(active, dict) or not valid_run(active.get("run_id")):
            malformed = True
    except (OSError, ValueError):
        malformed = True
if malformed:
    if last_run:
        run_id = last_run
        observe = True
        kill = "1"
        dry_run = "1"
    else:
        run_id = ""
        observe = True
        kill = "1"
        dry_run = "1"
elif active is not None:
    run_id = active["run_id"]
    arm = str(active.get("arm") or "").lower()
    if arm in ("off", "obs", "observe", "observe-only", "observe_only"):
        observe = True
    elif "observe_only" in active:
        observe = flag(active["observe_only"])
    elif arm in ("on", "adv", "advice", "adviser", "advisor", "reflex"):
        observe = False
    else:
        observe = True
    kill_value = active.get("reflex_kill")
    dry_run_value = active.get("reflex_dry_run")
    recorded_kill = "" if kill_value is None else str(kill_value)
    recorded_dry_run = "" if dry_run_value is None else str(dry_run_value)
    kill = "0" if arm == "reflex" and recorded_kill in ("", "0") else "1"
    dry_run = recorded_dry_run if recorded_dry_run in ("0", "1") else "1"
else:
    run_id = os.getenv("RUN_ID", "")
    if not valid_run(run_id):
        run_id = ""
    observe = flag(os.getenv("OBSERVE_ONLY", "0"))
    kill = os.getenv("REFLEX_KILL", "1")
    dry_run = os.getenv("REFLEX_DRY_RUN", "1")
    if kill not in ("0", "1"):
        kill = "1"
    if dry_run not in ("0", "1"):
        dry_run = "1"
arguments = ["-u", "-m", "smartrim.monitor", "--observe-only" if observe else "--advise"]
settings = {"RunId": run_id, "ObserveOnly": observe, "ReflexKill": kill,
            "ReflexDryRun": dry_run, "Arguments": arguments}
if mode == "json":
    print(json.dumps(settings))
else:
    print(run_id)
    print("1" if observe else "0")
    print(kill)
    print(dry_run)'

if [ "$printSettings" = true ]; then
    "$pythonExe" -c "$settingsCode" json "$activeFile" "" "" "" ""
    exit 0
fi

command_is_monitor() {
    local command
    command=$(ps -p "$1" -o command= 2>/dev/null || true)
    printf '%s\n' "$command" | grep -Eq '(^|[[:space:]])-m[[:space:]]+("?smartrim\.monitor"?)([[:space:]]|$)' || return 1
    case "$command" in *" -c "*) return 1 ;; esac
    return 0
}

remove_pid_if_matches() {
    if [ -f "$pidFile" ]; then
        currentPid=$(cat "$pidFile" 2>/dev/null || true)
        if [ "$currentPid" = "$1" ]; then rm -f "$pidFile"; fi
    fi
}

get_repo_monitor_pid() {
    if [ ! -f "$pidFile" ]; then return 1; fi
    local candidate currentPid
    candidate=$(cat "$pidFile" 2>/dev/null || true)
    if [[ "$candidate" =~ ^[1-9][0-9]*$ ]] && command_is_monitor "$candidate"; then
        printf '%s\n' "$candidate"
        return 0
    fi
    remove_pid_if_matches "$candidate"
    return 1
}

rm -f "$stopFile"
write_log "Watchdog started. RUN_ID=${RUN_ID:-}"
lastRunId=""
lastObserve=""
lastKill=""
lastDryRun=""

while true; do
    if [ -f "$stopFile" ]; then
        write_log "Stop file found. Exiting."
        rm -f "$stopFile"
        break
    fi

    settingsOutput=$("$pythonExe" -c "$settingsCode" lines "$activeFile" \
        "$lastRunId" "$lastObserve" "$lastKill" "$lastDryRun")
    runId=$(printf '%s\n' "$settingsOutput" | sed -n '1p')
    observeOnly=$(printf '%s\n' "$settingsOutput" | sed -n '2p')
    reflexKill=$(printf '%s\n' "$settingsOutput" | sed -n '3p')
    reflexDryRun=$(printf '%s\n' "$settingsOutput" | sed -n '4p')
    lastRunId=$runId
    lastObserve=$observeOnly
    lastKill=$reflexKill
    lastDryRun=$reflexDryRun

    if [ -n "$runId" ]; then export RUN_ID="$runId"; else unset RUN_ID; fi
    export OBSERVE_ONLY="$observeOnly"
    export REFLEX_KILL="$reflexKill"
    export REFLEX_DRY_RUN="$reflexDryRun"

    if [ -n "$runId" ] && [ -f "$repoRoot/runtime/$runId/end.json" ]; then
        write_log "Run-end marker present for $runId. Exiting."
        break
    fi

    if ! monitorPid=$(get_repo_monitor_pid); then
        write_log "Monitor not running. Restarting run=${runId:-<auto>} observe_only=$observeOnly arm_kill=$reflexKill dry_run=$reflexDryRun"
        if ! "$pythonExe" -c "import smartrim.monitor" >/dev/null 2>&1; then
            write_log "Monitor restart skipped: SmartRim monitor dependencies are missing."
        else
            monitorArgs=("-u" "-m" "smartrim.monitor")
            if [ "$observeOnly" = "1" ]; then
                monitorArgs+=("--observe-only")
            else
                monitorArgs+=("--advise")
            fi
            nohup "$pythonExe" "${monitorArgs[@]}" > "$controlDir/monitor.log" \
                2> "$controlDir/monitor.err.log" &
            childPid=$!
            sleep 5
            if kill -0 "$childPid" 2>/dev/null && command_is_monitor "$childPid"; then
                if [ ! -e "$pidFile" ]; then
                    printf '%s\n' "$childPid" > "$pidFile"
                fi
                write_log "Monitor restarted (PID $childPid)."
            else
                write_log "Monitor restart FAILED. Will retry."
                remove_pid_if_matches "$childPid"
            fi
        fi
    fi

    sleep "$checkInterval"
done
