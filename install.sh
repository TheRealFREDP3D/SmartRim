#!/bin/bash
# SmartRim Sidecar — Installer

set -euo pipefail

repoRoot=$(CDPATH= cd -- "$(dirname -- "$0")" && pwd -P)
cd -- "$repoRoot"

echo "=== SmartRim Installer ==="

# Always resolve the venv and install target relative to this script, not the caller's cwd.
if [ -f "$repoRoot/.venv/bin/python" ]; then
    pythonExe="$repoRoot/.venv/bin/python"
elif [ -f "$repoRoot/.venv/Scripts/python.exe" ]; then
    pythonExe="$repoRoot/.venv/Scripts/python.exe"
else
    echo "No project venv found. Creating one..."
    pythonCmd=$(command -v python3 || command -v python || true)
    if [ -z "$pythonCmd" ]; then
        echo "ERROR: Python not found. Install Python 3.11+ from python.org" >&2
        exit 1
    fi
    "$pythonCmd" -m venv "$repoRoot/.venv"
    if [ -f "$repoRoot/.venv/bin/python" ]; then
        pythonExe="$repoRoot/.venv/bin/python"
    elif [ -f "$repoRoot/.venv/Scripts/python.exe" ]; then
        pythonExe="$repoRoot/.venv/Scripts/python.exe"
    else
        echo "ERROR: Failed to locate Python in created venv" >&2
        exit 1
    fi
    echo "Created virtual environment at .venv"
fi

if ! "$pythonExe" -c "import sys; raise SystemExit(0 if sys.version_info >= (3, 11) else 1)"; then
    echo "ERROR: Python 3.11+ is required" >&2
    exit 1
fi
version=$("$pythonExe" --version 2>&1)
echo "Found: $version"

echo ""
echo "Installing dependencies..."
"$pythonExe" -m pip install -e ".[dev]" "$@"

controlDir="$repoRoot/runtime/control"
if [ ! -d "$controlDir" ]; then
    mkdir -p "$controlDir"
    echo "Created: runtime/control"
fi

echo ""
echo "=== Install complete ==="
echo "Run smartrim monitor start to start the reflex monitor"
