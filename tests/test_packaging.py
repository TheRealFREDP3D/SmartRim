"""Packaging metadata and writable-data-root regressions."""

import os
import shutil
import subprocess
import sys
import tomllib
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]


def test_core_dependencies_and_package_assets_are_declared():
    project = tomllib.loads((ROOT / "pyproject.toml").read_text(encoding="utf-8"))
    dependencies = set(project["project"]["dependencies"])
    assert any(item.startswith("requests") for item in dependencies)
    assert any(item.startswith("pydantic") for item in dependencies)
    assert any(item.startswith("tenacity") for item in dependencies)
    assert project["tool"]["setuptools"]["package-data"]["smartrim"] == [
        "assets/icons/*.png"
    ]


def test_randomized_order_and_coverage_floor_are_configured():
    project = tomllib.loads((ROOT / "pyproject.toml").read_text(encoding="utf-8"))
    dev = set(project["project"]["optional-dependencies"]["dev"])
    assert "pytest-randomly" in dev
    assert "pytest-cov" in dev
    assert "--randomly-seed=20261126" in project["tool"]["pytest"]["ini_options"]["addopts"]
    assert project["tool"]["coverage"]["report"]["fail_under"] >= 68
    omit = project["tool"]["coverage"]["run"]["omit"]
    assert any("tui" in pattern for pattern in omit)


def test_smartrim_data_dir_overrides_checkout_root(tmp_path):
    env = dict(os.environ)
    env["SMARTRIM_DATA_DIR"] = str(tmp_path)
    env["PYTHONPATH"] = str(ROOT / "src")
    code = (
        "from smartrim import config; "
        "print(config.BASE_DIR); "
        "print(config.LESSONS_FILE)"
    )
    result = subprocess.run(
        [sys.executable, "-c", code],
        cwd=ROOT,
        env=env,
        check=True,
        capture_output=True,
        text=True,
    )
    base, lessons = result.stdout.strip().splitlines()
    assert Path(base) == tmp_path
    assert Path(lessons) == tmp_path / "memory" / "lessons.jsonl"


def test_schema_lookup_uses_smartrim_data_dir(tmp_path):
    schemas = tmp_path / "schemas"
    schemas.mkdir()
    shutil.copy2(ROOT / "schemas" / "lesson.schema.json", schemas)
    env = dict(os.environ)
    env["SMARTRIM_DATA_DIR"] = str(tmp_path)
    env["PYTHONPATH"] = str(ROOT / "src")
    result = subprocess.run(
        [
            sys.executable,
            "-c",
            (
                "from smartrim.schema_validation import DEFAULT_SCHEMA_DIR; "
                "print(DEFAULT_SCHEMA_DIR)"
            ),
        ],
        cwd=ROOT,
        env=env,
        check=True,
        capture_output=True,
        text=True,
    )
    assert Path(result.stdout.strip()) == schemas
