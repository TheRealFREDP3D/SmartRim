#!/bin/bash
# SmartRim Sidecar — Stop Monitor

set -euo pipefail

repoRoot=$(CDPATH= cd -- "$(dirname -- "$0")" && pwd -P)
cd -- "$repoRoot"
pidFile="$repoRoot/runtime/control/monitor.pid"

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

if [ ! -f "$pidFile" ]; then
    echo "Monitor is not running (no PID file)"
    exit 0
fi

pid=$(cat "$pidFile" 2>/dev/null || true)
if [ -z "$pid" ]; then
    echo "Monitor is not running (empty PID file)"
    remove_pid_if_matches ""
    exit 0
fi
if ! [[ "$pid" =~ ^[1-9][0-9]*$ ]]; then
    echo "ERROR: Invalid PID in PID file: $pid" >&2
    remove_pid_if_matches "$pid"
    exit 1
fi

if ! command_is_monitor "$pid"; then
    if kill -0 "$pid" 2>/dev/null; then
        echo "ERROR: PID $pid exists but is not a SmartRim monitor; leaving it running" >&2
        remove_pid_if_matches "$pid"
        exit 1
    fi
    echo "Monitor is not running (stale PID file)"
    remove_pid_if_matches "$pid"
    exit 0
fi

echo "Stopping monitor (PID $pid)..."
kill "$pid"
for _ in {1..20}; do
    if ! kill -0 "$pid" 2>/dev/null; then
        remove_pid_if_matches "$pid"
        echo "Monitor stopped"
        exit 0
    fi
    sleep 0.25
done

# Re-check identity before force-killing in case the original PID was reused.
if ! command_is_monitor "$pid"; then
    echo "ERROR: PID $pid no longer identifies the monitor; leaving it running" >&2
    exit 1
fi
kill -9 "$pid" 2>/dev/null || true
remove_pid_if_matches "$pid"
echo "Monitor force-stopped"
