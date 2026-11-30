"""Run-path helpers must reject traversal and symlink escapes."""

import os

import pytest

from smartrim import config


@pytest.mark.parametrize(
    "run_id",
    [
        "../escape",
        "..\\escape",
        ".",
        "..",
        config.UNSET_RUN_ID,
        "C:escape",
        "C:\\escape",
        "/absolute",
        "run\\nested",
        "--not-a-run",
    ],
)
def test_run_dir_rejects_unsafe_ids(run_id):
    with pytest.raises(ValueError):
        config.run_dir(run_id)


@pytest.mark.parametrize("name", ["../escape", "..\\escape", "/absolute", ".", ".."])
def test_run_file_and_subdir_reject_unsafe_components(name):
    with pytest.raises(ValueError):
        config.run_file(name, "run-001-adv")
    with pytest.raises(ValueError):
        config.run_subdir(name, "run-001-adv")


def test_run_paths_are_created_only_inside_runtime(monkeypatch, tmp_path):
    runtime = tmp_path / "isolated-runtime"
    monkeypatch.setattr(config, "RUNTIME_DIR", str(runtime))

    snapshots = config.snapshots_dir("run-001-adv", create=True)
    advice = config.advice_file("run-001-adv", create=True)

    assert os.path.commonpath([str(runtime), snapshots]) == str(runtime)
    assert os.path.commonpath([str(runtime), advice]) == str(runtime)
    assert os.path.isdir(snapshots)
    assert not os.path.exists(advice)


def test_run_path_rejects_a_symlink_that_leaves_runtime(monkeypatch, tmp_path):
    runtime = tmp_path / "isolated-runtime"
    outside = tmp_path / "outside"
    runtime.mkdir()
    outside.mkdir()
    monkeypatch.setattr(config, "RUNTIME_DIR", str(runtime))
    try:
        (runtime / "run-link").symlink_to(outside, target_is_directory=True)
    except OSError as exc:
        pytest.skip(f"symlinks unavailable: {exc}")

    with pytest.raises(ValueError):
        config.run_dir("run-link")
    with pytest.raises(ValueError):
        config.snapshots_dir("run-link", create=True)
