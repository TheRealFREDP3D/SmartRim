#!/usr/bin/env bash
# Start the SmartRim TUI

set -euo pipefail

repoRoot=$(CDPATH= cd -- "$(dirname -- "$0")" && pwd -P)
cd -- "$repoRoot"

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

echo "Checking TUI dependencies..."
if ! "$pythonExe" -c "import textual, smartrim.tui.app" >/dev/null 2>&1; then
    echo "ERROR: TUI dependencies are missing. Run python -m pip install -e \".[tui]\"." >&2
    exit 1
fi

echo "Starting SmartRim TUI..."
"$pythonExe" -m smartrim.tui.app "$@"
