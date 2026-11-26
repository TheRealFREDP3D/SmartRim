#!/bin/bash
# SmartRim Sidecar — Reflex Monitor Launcher
# Adviser on (default): ./start-monitor.sh
# Adviser off:          ./start-monitor.sh --observe-only
# Bypass pre-check:     ./start-monitor.sh --force

set -euo pipefail

repoRoot=$(CDPATH= cd -- "$(dirname -- "$0")" && pwd -P)
cd -- "$repoRoot"

force=false
observe_only=false
mcpUrl=""
monitorArgs=()
while [ "$#" -gt 0 ]; do
    case "$1" in
        --force)
            force=true
            shift
            ;;
        --observe-only)
            observe_only=true
            shift
            ;;
        --mcp-url)
            if [ "$#" -lt 2 ]; then
                echo "ERROR: --mcp-url requires a URL" >&2
                exit 2
            fi
            mcpUrl=$2
            shift 2
            ;;
        --)
            shift
            monitorArgs+=("$@")
            break
            ;;
        *)
            echo "ERROR: Unknown argument: $1" >&2
            echo "Usage: $0 [--force] [--observe-only] [--mcp-url URL] [-- MONITOR_ARGS...]" >&2
            exit 2
            ;;
    esac
done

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
if ! "$pythonExe" -c "import sys; raise SystemExit(0 if sys.version_info >= (3, 11) else 1)"; then
    echo "ERROR: Python 3.11+ is required to run SmartRim." >&2
    exit 1
fi

srcDir="$repoRoot/src"
export PYTHONPATH="$srcDir${PYTHONPATH:+:$PYTHONPATH}"
if ! "$pythonExe" -c "import smartrim.monitor" >/dev/null 2>&1; then
    echo "ERROR: SmartRim monitor dependencies are missing. Run ./install.sh first." >&2
    exit 1
fi

mcpUrlFromEnvironment=false
if [ -n "${MCP_URL:-}" ]; then
    mcpUrlFromEnvironment=true
    if [ -z "$mcpUrl" ]; then mcpUrl=$MCP_URL; fi
fi
if [ -n "$mcpUrl" ]; then
    export MCP_URL="$mcpUrl"
    preflightTarget=$mcpUrl
else
    # An unset URL lets smartrim.config/.env choose the upstream. The code default
    # is IPv4 loopback; no server is started here and proxies are disabled below.
    preflightTarget=""
fi

controlDir="$repoRoot/runtime/control"
mkdir -p "$controlDir"
logFile="$controlDir/monitor.log"
errorLogFile="$controlDir/monitor.err.log"
pidFile="$controlDir/monitor.pid"
startupLock="$controlDir/monitor.startup.lock"
lockOwnerFile="$startupLock/owner.pid"

if [ -f "$logFile" ]; then
    size=$(stat -f%z "$logFile" 2>/dev/null || stat -c%s "$logFile" 2>/dev/null || echo 0)
    if [ "$size" -gt 5242880 ]; then
        archive="$controlDir/monitor.$(date +%Y%m%d-%H%M%S).log"
        mv "$logFile" "$archive"
        echo "Rotated oversized log to $archive"
    fi
fi

clear_stale_startup_lock() {
    [ -d "$startupLock" ] || return 1
    ownerPid=""
    if [ -f "$lockOwnerFile" ]; then ownerPid=$(cat "$lockOwnerFile" 2>/dev/null || true); fi
    if [[ "$ownerPid" =~ ^[1-9][0-9]*$ ]] && kill -0 "$ownerPid" 2>/dev/null; then
        return 1
    fi
    modified=$(stat -f%m "$startupLock" 2>/dev/null || stat -c%Y "$startupLock" 2>/dev/null || echo 0)
    age=$(( $(date +%s) - modified ))
    [ "$age" -ge 30 ] || return 1
    # Rename first so two launchers cannot both delete a newly acquired lock.
    quarantine="$startupLock.stale.$$.$RANDOM"
    if mv "$startupLock" "$quarantine" 2>/dev/null; then
        rm -rf "$quarantine"
        return 0
    fi
    return 1
}

startupLockOwned=false
cleanup_startup_lock() {
    if [ "$startupLockOwned" = true ] && [ -f "$lockOwnerFile" ]; then
        ownerPid=$(cat "$lockOwnerFile" 2>/dev/null || true)
        if [ "$ownerPid" = "$$" ]; then rm -rf "$startupLock"; fi
    fi
}
trap cleanup_startup_lock EXIT
trap 'exit 129' HUP
trap 'exit 130' INT
trap 'exit 143' TERM

if mkdir "$startupLock" 2>/dev/null; then
    if ! printf '%s\n' "$$" > "$lockOwnerFile"; then
        rm -rf "$startupLock"
        echo "ERROR: Could not record startup-lock owner" >&2
        exit 1
    fi
    startupLockOwned=true
elif clear_stale_startup_lock && mkdir "$startupLock" 2>/dev/null; then
    if ! printf '%s\n' "$$" > "$lockOwnerFile"; then
        rm -rf "$startupLock"
        echo "ERROR: Could not record startup-lock owner" >&2
        exit 1
    fi
    startupLockOwned=true
else
    echo "Another startup is in progress, or the startup lock is not stale yet." >&2
    echo "Lock: $startupLock" >&2
    exit 1
fi

command_is_monitor() {
    local command
    command=$(ps -p "$1" -o command= 2>/dev/null || true)
    printf '%s\n' "$command" | grep -Eq '(^|[[:space:]])-m[[:space:]]+("?smartrim\.monitor"?)([[:space:]]|$)' || return 1
    # Do not mistake arguments/data after `python -c` for module invocation.
    case "$command" in *" -c "*) return 1 ;; esac
    return 0
}

remove_pid_if_matches() {
    if [ -f "$pidFile" ]; then
        currentPid=$(cat "$pidFile" 2>/dev/null || true)
        if [ "$currentPid" = "$1" ]; then rm -f "$pidFile"; fi
    fi
}

if [ -f "$pidFile" ]; then
    oldPid=$(cat "$pidFile" 2>/dev/null || true)
    if [[ "$oldPid" =~ ^[1-9][0-9]*$ ]] && command_is_monitor "$oldPid"; then
        echo "Monitor is already running (PID $oldPid)"
        echo "View log: $logFile"
        exit 0
    fi
    # Empty, malformed, dead, and reused-by-another-process PID files are stale.
    remove_pid_if_matches "$oldPid"
fi

echo -n "Checking MCP connectivity... "
preflightCode='import sys
from urllib.parse import urlsplit
from urllib.request import ProxyHandler, Request, build_opener
from smartrim import config
url = sys.argv[1] or config.MCP_URL
parts = urlsplit(url)
if parts.scheme not in ("http", "https") or not parts.hostname or parts.username:
    raise SystemExit("MCP_URL must be an absolute HTTP(S) URL without embedded credentials")
payload = b"{\"jsonrpc\":\"2.0\",\"id\":1,\"method\":\"tools/list\",\"params\":{}}"
request = Request(url, data=payload, headers={"Content-Type": "application/json"}, method="POST")
try:
    with build_opener(ProxyHandler({})).open(request, timeout=2) as response:
        response.read(1024)
except Exception as exc:
    print(f"MCP endpoint {url} is unreachable: {exc}", file=sys.stderr)
    raise SystemExit(1)'
if "$pythonExe" -c "$preflightCode" "$preflightTarget" >/dev/null 2>&1; then
    echo "[OK]"
else
    echo "[OFFLINE]"
    echo ""
    echo "RimWorld MCP Server Not Reachable"
    echo "Ensure RimWorld is running, the RimMolt mod is active on port 8787, and a colony is loaded."
    if [ "$force" = false ]; then
        read -r -p "Start monitor anyway (it will retry every 30s)? (y/N) " reply
        if [[ ! "$reply" =~ ^[Yy]$ ]]; then
            echo "Startup aborted. Start RimWorld and try again."
            exit 1
        fi
    else
        echo "[--force specified: proceeding with monitor startup]"
    fi
fi

pyArgs=("-u" "-m" "smartrim.monitor")
if [ "$observe_only" = true ]; then
    export OBSERVE_ONLY="1"
    pyArgs+=("--observe-only")
    echo "Starting reflex monitor (adviser OFF: observe only, no pause, no advice)..."
else
    export OBSERVE_ONLY="0"
    echo "Starting reflex monitor (adviser ON)..."
fi
if [ "${#monitorArgs[@]}" -gt 0 ]; then pyArgs+=("${monitorArgs[@]}"); fi

nohup "$pythonExe" "${pyArgs[@]}" > "$logFile" 2> "$errorLogFile" &
childPid=$!
sleep 0.5

if ! kill -0 "$childPid" 2>/dev/null; then
    echo "ERROR: Monitor failed to start (exited immediately)." >&2
    if [ -s "$errorLogFile" ]; then cat "$errorLogFile" >&2; fi
    remove_pid_if_matches "$childPid"
    exit 1
fi

# The Python process is the monitor itself. Seed the pointer only if the module
# has not written it yet; never overwrite another process's pointer.
if [ ! -e "$pidFile" ]; then
    tempPidFile="$pidFile.$$.tmp"
    printf '%s\n' "$childPid" > "$tempPidFile"
    mv -f "$tempPidFile" "$pidFile"
fi

echo "Monitor started (PID $childPid). Runtime: runtime/<run-id>/"
echo "Log: $logFile"
echo "Stop with: ./stop-monitor.sh"
