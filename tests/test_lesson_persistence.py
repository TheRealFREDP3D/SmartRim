"""Focused persistence and promotion regression tests for task #6."""

import contextlib
import json
import multiprocessing
import sqlite3
import threading
from concurrent.futures import ThreadPoolExecutor

import pytest

from smartrim import data, lesson_store, promote
from smartrim.lesson_store import JsonlLessonStore, SqliteLessonStore


def _lesson(lesson_id: str, *, title: str | None = None) -> dict:
    return {
        "id": lesson_id,
        "title": title or f"Lesson {lesson_id}",
        "trigger": {
            "phases": ["early_survival"],
            "threats": [],
            "resources": [],
            "difficulty": [],
            "storyteller": [],
            "biome": [],
        },
        "recommendation": "Build a food reserve.",
        "rationale": "A buffer prevents early starvation.",
        "source": ["test-run"],
        "confidence": 0.5,
        "status": "active",
        "tags": ["food"],
        "times_applied": 0,
        "times_helped": 0,
        "times_failed": 0,
        "source_runs": ["test-run"],
        "last_updated": "2026-11-25",
    }


def _write_jsonl(path, records) -> None:
    path.write_text(
        "".join(json.dumps(record) + "\n" for record in records),
        encoding="utf-8",
    )


def _read_jsonl(path) -> list[dict]:
    return [
        json.loads(line)
        for line in path.read_text(encoding="utf-8").splitlines()
        if line.strip()
    ]


def _append_worker(path: str, start: int, count: int) -> None:
    store = JsonlLessonStore(path)
    for number in range(start, start + count):
        store.append(_lesson(f"L-{number:04d}"))


def test_unknown_provenance_survives_lesson_edits(tmp_path, monkeypatch):
    path = tmp_path / "lessons.jsonl"
    record = _lesson("L-0001")
    record["cause_chain"] = ["Low food", "No freezer"]
    record["wiki_pages_used"] = ["wiki:Food"]
    record["provenance"] = {"observer": "debrief-llm", "evidence_ids": ["e-7"]}
    record["trigger"]["custom_scope"] = {"source": "future-schema"}
    _write_jsonl(path, [record])
    monkeypatch.setattr(data.config, "CONTROL_DIR", str(tmp_path / "control"))

    ok, detail = lesson_store.update_lesson(
        "L-0001",
        {"title": "Keep a food buffer", "threats": "low_food"},
        path=str(path),
    )

    assert ok, detail
    saved = _read_jsonl(path)[0]
    assert saved["cause_chain"] == record["cause_chain"]
    assert saved["wiki_pages_used"] == record["wiki_pages_used"]
    assert saved["provenance"] == record["provenance"]
    assert saved["trigger"]["custom_scope"] == {"source": "future-schema"}
    reloaded = JsonlLessonStore(str(path)).load_all()[0].to_dict()
    assert reloaded["provenance"] == record["provenance"]


def test_jsonl_replace_failure_leaves_the_original_complete(tmp_path, monkeypatch):
    path = tmp_path / "lessons.jsonl"
    original = json.dumps(_lesson("L-0001")) + "\n"
    path.write_text(original, encoding="utf-8")

    def fail_replace(_src, _dst):
        raise OSError("simulated replace failure")

    monkeypatch.setattr(lesson_store.os, "replace", fail_replace)
    with pytest.raises(OSError, match="simulated replace failure"):
        JsonlLessonStore(str(path)).save_all([_lesson("L-0002")])

    assert path.read_text(encoding="utf-8") == original
    assert not list(tmp_path.glob(".*.tmp")), "failed writes must clean up temp files"


def test_concurrent_edits_are_one_serialized_read_modify_write(tmp_path, monkeypatch):
    path = tmp_path / "lessons.jsonl"
    _write_jsonl(path, [_lesson("L-0001")])
    monkeypatch.setattr(data.config, "CONTROL_DIR", str(tmp_path / "control"))
    changes = [
        {"title": "Concurrent title"},
        {"recommendation": "Concurrent recommendation"},
        {"rationale": "Concurrent rationale"},
        {"tags": "concurrent"},
        {"confidence": "0.77"},
        {"phases": "stabilization"},
        {"threats": "raid_incoming"},
        {"resources": "food_under_2_days"},
    ]
    barrier = threading.Barrier(len(changes))

    def edit(change):
        barrier.wait(timeout=10)
        return lesson_store.update_lesson("L-0001", change, path=str(path))

    with ThreadPoolExecutor(max_workers=len(changes)) as pool:
        results = list(pool.map(edit, changes))

    assert all(ok for ok, _detail in results), results
    rows = _read_jsonl(path)
    assert len(rows) == 1
    saved = rows[0]
    assert saved["title"] == "Concurrent title"
    assert saved["recommendation"] == "Concurrent recommendation"
    assert saved["rationale"] == "Concurrent rationale"
    assert saved["tags"] == ["concurrent"]
    assert saved["confidence"] == 0.77
    assert saved["trigger"]["phases"] == ["stabilization"]
    assert saved["trigger"]["threats"] == ["raid_incoming"]
    assert saved["trigger"]["resources"] == ["food_under_2_days"]


def test_jsonl_appends_are_serialized_across_processes(tmp_path):
    path = tmp_path / "lessons.jsonl"
    context = multiprocessing.get_context("spawn")
    processes = [
        context.Process(target=_append_worker, args=(str(path), start, 5))
        for start in (1, 11, 21, 31)
    ]
    try:
        for process in processes:
            process.start()
        for process in processes:
            process.join(timeout=30)
        assert all(process.exitcode == 0 for process in processes)
    finally:
        for process in processes:
            if process.is_alive():
                process.terminate()
                process.join(timeout=5)

    rows = _read_jsonl(path)
    assert len(rows) == 20
    assert {row["id"] for row in rows} == {
        f"L-{number:04d}" for number in range(1, 6)
    } | {
        f"L-{number:04d}" for number in range(11, 16)
    } | {
        f"L-{number:04d}" for number in range(21, 26)
    } | {
        f"L-{number:04d}" for number in range(31, 36)
    }


def test_failed_reindex_rolls_back_structured_and_fts_tables(tmp_path):
    jsonl_path = tmp_path / "lessons.jsonl"
    db_path = tmp_path / "lessons.sqlite"
    _write_jsonl(jsonl_path, [_lesson("L-0001", title="Original lesson")])
    store = SqliteLessonStore(db_path=str(db_path), jsonl_path=str(jsonl_path))
    try:
        store.reindex(verbose=False)
        # The duplicate primary key fails after the transactional DELETE and a
        # successful first INSERT, exercising a genuine partial rebuild.
        _write_jsonl(jsonl_path, [_lesson("L-0002"), _lesson("L-0002")])
        with pytest.raises(sqlite3.IntegrityError):
            store.reindex(verbose=False)
    finally:
        store.close()

    with contextlib.closing(sqlite3.connect(db_path)) as conn:
        assert conn.execute("SELECT id FROM lessons").fetchall() == [("L-0001",)]
        assert conn.execute("SELECT lesson_id FROM lesson_fts").fetchall() == [("L-0001",)]


def test_reindex_readers_keep_the_old_snapshot_until_commit(tmp_path):
    jsonl_path = tmp_path / "lessons.jsonl"
    db_path = tmp_path / "lessons.sqlite"
    _write_jsonl(jsonl_path, [_lesson("L-0001", title="Original lesson")])
    store = SqliteLessonStore(db_path=str(db_path), jsonl_path=str(jsonl_path))
    paused = threading.Event()
    resume = threading.Event()
    observations = []
    errors = []

    def trace(sql):
        if sql.lstrip().startswith("INSERT INTO lessons") and not paused.is_set():
            paused.set()
            if not resume.wait(timeout=10):
                raise TimeoutError("reader did not inspect the uncommitted rebuild")

    def read_old_snapshot():
        try:
            assert paused.wait(timeout=10)
            with contextlib.closing(sqlite3.connect(db_path)) as conn:
                observations.append(conn.execute("SELECT id FROM lessons").fetchall())
                observations.append(
                    conn.execute("SELECT lesson_id FROM lesson_fts").fetchall()
                )
        except BaseException as exc:  # surfaced in the test thread below
            errors.append(exc)
        finally:
            resume.set()

    reader = threading.Thread(target=read_old_snapshot)
    try:
        store.reindex(verbose=False)
        store._get_conn().set_trace_callback(trace)
        _write_jsonl(
            jsonl_path,
            [_lesson(f"L-{number:04d}") for number in range(2, 32)],
        )
        reader.start()
        store.reindex(verbose=False)
        reader.join(timeout=10)
    finally:
        resume.set()
        reader.join(timeout=10)
        store.close()

    assert not reader.is_alive()
    assert not errors
    assert observations == [[("L-0001",)], [("L-0001",)]]
    with contextlib.closing(sqlite3.connect(db_path)) as conn:
        assert conn.execute("SELECT COUNT(*) FROM lessons").fetchone() == (30,)
        assert conn.execute("SELECT COUNT(*) FROM lesson_fts").fetchone() == (30,)


def test_promotion_fallback_is_idempotent_after_a_partial_batch(tmp_path, monkeypatch):
    lessons_file = tmp_path / "lessons.jsonl"
    first = _lesson("L-0001", title="Already persisted lesson")
    second = _lesson("L-0002", title="Remaining lesson")
    _write_jsonl(lessons_file, [first])

    def fail_reindex(_self, verbose=True):
        raise OSError("simulated SQLite sync failure")

    with monkeypatch.context() as scoped:
        scoped.setattr(SqliteLessonStore, "reindex", fail_reindex)
        assert promote.append_lessons_to_store(
            [first, second], lessons_file=str(lessons_file)
        ) is False
        assert promote.append_lessons_to_store(
            [first, second], lessons_file=str(lessons_file)
        ) is False

    assert [row["id"] for row in _read_jsonl(lessons_file)] == ["L-0001", "L-0002"]
    # Once SQLite is available again, the same batch remains idempotent and syncs.
    assert promote.append_lessons_to_store(
        [first, second], lessons_file=str(lessons_file)
    ) is True
    assert [row["id"] for row in _read_jsonl(lessons_file)] == ["L-0001", "L-0002"]
    synced = SqliteLessonStore(
        db_path=str(tmp_path / "lessons.sqlite"),
        jsonl_path=str(lessons_file),
    )
    try:
        assert [lesson.id for lesson in synced.load_all()] == ["L-0001", "L-0002"]
    finally:
        synced.close()


def test_candidate_annotation_is_atomic_and_preserves_non_records(tmp_path, monkeypatch):
    path = tmp_path / "candidates.jsonl"
    candidate = {"id": "C-test-0", "title": "Candidate"}
    original = (
        "# validation comment\n"
        + json.dumps(candidate)
        + "\n"
        + "{malformed json}\n"
    )
    path.write_text(original, encoding="utf-8")

    def fail_replace(_src, _dst):
        raise OSError("simulated replace failure")

    with monkeypatch.context() as scoped:
        scoped.setattr(lesson_store.os, "replace", fail_replace)
        with pytest.raises(OSError, match="simulated replace failure"):
            promote.annotate_candidates_file(str(path), {"C-test-0": "L-0001"})
    assert path.read_text(encoding="utf-8") == original
    assert not list(tmp_path.glob(".*.tmp"))

    promote.annotate_candidates_file(str(path), {"C-test-0": "L-0001"})
    lines = path.read_text(encoding="utf-8").splitlines()
    assert lines[0] == "# validation comment"
    assert json.loads(lines[1])["promoted_as"] == "L-0001"
    assert json.loads(lines[1])["status"] == "promoted"
    assert lines[2] == "{malformed json}"
