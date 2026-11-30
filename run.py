#!/usr/bin/env python3
"""Single-script SmartRim launcher.

Usage:
    python run.py                  # launch TUI
    python run.py monitor start    # start monitor
    python run.py session status   # session/run status
    python run.py --help
"""

from __future__ import annotations

import os
import sys
from pathlib import Path


def _bootstrap() -> None:
    root = Path(__file__).resolve().parent
    src = root / "src"
    # Ensure local src/ is importable when running from a checkout without install.
    src_str = str(src)
    if src.exists() and src_str not in sys.path:
        sys.path.insert(0, src_str)
    os.chdir(root)


def main() -> int:
    _bootstrap()
    try:
        from smartrim.app import main as app_main
    except Exception as exc:  # pragma: no cover - bootstrap/import failure
        print(f"Failed to import SmartRim: {exc}", file=sys.stderr)
        print("Tip: run install.ps1/install.sh or `pip install -e .`", file=sys.stderr)
        return 1
    return int(app_main())


if __name__ == "__main__":
    raise SystemExit(main())
