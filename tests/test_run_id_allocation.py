"""Run-id allocation must count every place a run can live.

Archiving a run *moves* it out of ``runtime/`` into ``runtime/archive/``. The
allocator scanned only the live tree, so once the newest run was archived its
number was reissued and a second colony wrote its artifacts under an id that
already belonged to a finished run - two colonies sharing one run id, which
``evaluate compare`` cannot tell apart. Found live: run-017 completed, was
archived, and the next colony was allocated ``run-017-adv``.
"""

from smartrim import config


def _make_runs(root, *numbers):
    root.mkdir(parents=True, exist_ok=True)
    for n in numbers:
        (root / f"run-{n:03d}-adv").mkdir(parents=True, exist_ok=True)


def _fresh_runtime(tmp_path):
    runtime = tmp_path / "runtime"
    runtime.mkdir(parents=True, exist_ok=True)
    return runtime
    runtime.mkdir(parents=True, exist_ok=True)
    return runtime


def test_counts_only_the_live_tree(monkeypatch, tmp_path):
    runtime = _fresh_runtime(tmp_path)
    monkeypatch.setattr(config, "RUNTIME_DIR", str(runtime))
    _make_runs(runtime, 1, 2, 3)
    assert config.allocate_run_id("adv") == "run-004-adv"
    assert config.allocate_run_id("obs") == "run-004-obs"


def test_archived_runs_still_count(monkeypatch, tmp_path):
    """The regression: 1..3 live, 4 and 5 archived by name."""
    runtime = _fresh_runtime(tmp_path)
    (runtime / "archive").mkdir(parents=True)
    monkeypatch.setattr(config, "RUNTIME_DIR", str(runtime))
    _make_runs(runtime, 1, 2, 3)
    _make_runs(runtime / "archive", 4, 5)
    assert config.allocate_run_id("adv") == "run-006-adv"


def test_archive_name_with_a_timestamp_counts(monkeypatch, tmp_path):
    """The archived dir is ``run-017-adv-<stamp>``, so a plain name match on
    the directory is not enough - the id has to be parsed out of it."""
    runtime = _fresh_runtime(tmp_path)
    archive = runtime / "archive"
    archive.mkdir(parents=True)
    monkeypatch.setattr(config, "RUNTIME_DIR", str(runtime))
    _make_runs(runtime, 1, 2)
    (archive / "run-017-adv-20261107-185814").mkdir()
    assert config.allocate_run_id("adv") == "run-018-adv"


def test_a_missing_archive_dir_is_tolerated(monkeypatch, tmp_path):
    runtime = _fresh_runtime(tmp_path)
    monkeypatch.setattr(config, "RUNTIME_DIR", str(runtime))
    _make_runs(runtime, 7)
    assert config.allocate_run_id("adv") == "run-008-adv"


def test_no_runs_anywhere_starts_at_one(monkeypatch, tmp_path):
    runtime = _fresh_runtime(tmp_path)
    monkeypatch.setattr(config, "RUNTIME_DIR", str(runtime))
    monkeypatch.setattr(config, "BASE_DIR", str(tmp_path))
    assert config.allocate_run_id("adv") == "run-001-adv"


def test_the_highest_number_wins_not_the_last_listed(monkeypatch, tmp_path):
    runtime = _fresh_runtime(tmp_path)
    (runtime / "archive").mkdir(parents=True)
    monkeypatch.setattr(config, "RUNTIME_DIR", str(runtime))
    _make_runs(runtime, 1, 2)
    # A much older run archived later must not lower the next id.
    _make_runs(runtime / "archive", 30, 3)
    assert config.allocate_run_id("adv") == "run-031-adv"


def test_current_run_timestamps_and_unanchored_names_do_not_consume_numbers(monkeypatch, tmp_path):
    runtime = _fresh_runtime(tmp_path)
    monkeypatch.setattr(config, "RUNTIME_DIR", str(runtime))
    monkeypatch.setattr(config, "BASE_DIR", str(tmp_path))
    _make_runs(runtime, 2)
    (runtime / "current-run-20261125-103011").mkdir()
    (runtime / "archive").mkdir()
    (runtime / "archive" / "current-run-20261126-120000").mkdir()
    (runtime / "notrun-999-adv").mkdir()
    (runtime / "run-17oops").mkdir()
    legacy = tmp_path / "memory" / "runs"
    legacy.mkdir(parents=True)
    (legacy / "current-run-20261127-080000").mkdir()

    assert config.allocate_run_id("adv") == "run-003-adv"


def test_latest_run_ignores_current_run_timestamp_directories(monkeypatch, tmp_path):
    runtime = _fresh_runtime(tmp_path)
    monkeypatch.setattr(config, "RUNTIME_DIR", str(runtime))
    canonical = runtime / "run-001-adv"
    canonical.mkdir()
    (canonical / "end.json").write_text("{}", encoding="utf-8")
    timestamped = runtime / "current-run-20261125-103011"
    timestamped.mkdir()
    (timestamped / "end.json").write_text("{}", encoding="utf-8")

    assert config.latest_run_id() == "run-001-adv"
