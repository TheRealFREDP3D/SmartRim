#!/bin/bash
# Start the SmartRim Dashboard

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

echo "Checking dashboard dependencies..."
if ! "$pythonExe" -c "import importlib.util; names=('streamlit', 'pandas', 'plotly', 'smartrim.dashboard'); missing=[n for n in names if importlib.util.find_spec(n) is None]; raise SystemExit('Missing: ' + ', '.join(missing) if missing else 0)" >/dev/null 2>&1; then
    echo "ERROR: Dashboard dependencies are missing. Run python -m pip install -e \".[dashboard]\"." >&2
    exit 1
fi

dashboardPath="$srcDir/smartrim/dashboard.py"
echo "Launching dashboard at http://127.0.0.1:8501"
"$pythonExe" -m streamlit run "$dashboardPath" --server.address 127.0.0.1 --server.port 8501 "$@"
