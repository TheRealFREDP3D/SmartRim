"""The board's back half: finished tasks teach lessons, once.

The honesty rule under test: a gap that cleared counts as a win only when the
sidecar actually ran something. And the counters move in exactly one place
(``outcomes.apply_verdict``), whichever layer judged the verdict.
"""

import pytest

from smartrim import advice_log, config, outcomes, tasks
from smartrim.outcomes import apply_verdict, close_outcomes
from smartrim.tasks import close_board_outcomes

LESSON = {
    "id": "L-0099",
    "title": "Build beds early",
    "recommendation": "One bed per colonist before day 5.",
    "rationale": "Sleep and recovery keep colonists productive.",
    "trigger": {"phases": [], "threats": [], "resources": []},
    "source": ["day-1"],
    "confidence": 0.3,
    "times_applied": 0,
    "times_helped": 0,
    "times_failed": 0,
    "status": "active",
}


@pytest.fixture()
def lessons(tmp_path, monkeypatch):
    path = tmp_path / "lessons.jsonl"
    import json

    path.write_text(json.dumps(LESSON) + "\n", encoding="utf-8")
    monkeypatch.setattr(outcomes, "LESSONS_FILE", str(path))
    monkeypatch.setattr(advice_log, "ADVICE_DIR", str(tmp_path))
    monkeypatch.setattr(advice_log, "ADVICE_FILE", str(tmp_path / "advice.jsonl"))
    return path


def _read_lessons(path):
    import json

    return [json.loads(line) for line in path.read_text(encoding="utf-8").splitlines()
            if line.strip()]


def _board(**overrides):
    task = tasks.make_task(
        "Build beds", category="infrastructure", evidence="gap:no_beds",
        action="ensure-beds", lesson_ids=["L-0099"], day="3rd of Aprimay",
        days_passed=3, tier="high")
    for key, value in overrides.items():
        setattr(task, key, value)
    return [task]


def _close(board, **kwargs):
    return tasks.close_board_outcomes(board, **kwargs)


class TestTaskVerdict:
    def test_open_tasks_are_not_judged(self):
        verdict, _ = tasks.task_verdict(_board()[0])
        assert verdict is None

    def test_resolved_after_an_execution_is_helped(self):
        task = _board(status=tasks.STATUS_RESOLVED, executed=True)[0]
        assert tasks.task_verdict(task) == (
            "helped", "gap cleared after the sidecar ran ensure-beds")

    def test_resolved_without_an_execution_is_not_a_win(self):
        """The human or the game fixed it; that is not evidence for a lesson."""
        task = _board(status=tasks.STATUS_RESOLVED)[0]
        verdict, note = tasks.task_verdict(task)
        assert verdict == "expired"
        assert "without a sidecar action" in note

    def test_exhausted_attempts_are_failed(self):
        task = _board(status=tasks.STATUS_EXPIRED,
                      retry_count=tasks.RETRY_CAP, executed=True)[0]
        verdict, note = tasks.task_verdict(task)
        assert verdict == "failed" and f"{tasks.RETRY_CAP} attempt" in note

    def test_unexecuted_retry_exhaustion_is_inconclusive(self):
        task = _board(status=tasks.STATUS_EXPIRED,
                      retry_count=tasks.RETRY_CAP, executed=False)[0]
        verdict, note = tasks.task_verdict(task)
        assert verdict == "expired"
        assert "without an executed sidecar action" in note

    def test_aged_out_is_inconclusive(self):
        task = _board(status=tasks.STATUS_EXPIRED, retry_count=1)[0]
        assert tasks.task_verdict(task)[0] == "expired"


class TestCloseBoardOutcomes:
    def test_a_helped_task_teaches_its_lessons(self, lessons):
        board = _board(status=tasks.STATUS_RESOLVED, executed=True)
        logged = close_board_outcomes(board, run_id="run-x", day="day 3")

        assert [(row["verdict"], row["task_id"]) for row in logged] == [
            ("helped", board[0].id)]
        lesson = _read_lessons(lessons)[0]
        assert lesson["times_helped"] == 1
        assert lesson["times_applied"] == 1
        assert lesson["confidence"] == 0.4
        assert "run-x" in lesson["source_runs"]

    def test_a_failed_task_docks_confidence(self, lessons):
        board = _board(status=tasks.STATUS_EXPIRED, retry_count=tasks.RETRY_CAP,
                       executed=True)
        close_board_outcomes(board, run_id="run-x")
        lesson = _read_lessons(lessons)[0]
        assert lesson["times_failed"] == 1
        assert lesson["confidence"] == 0.15

    def test_three_failures_flag_the_lesson_for_review(self, lessons):
        for i in range(3):
            board = _board(status=tasks.STATUS_EXPIRED,
                           retry_count=tasks.RETRY_CAP, executed=True)
            close_board_outcomes(board, run_id=f"run-{i}")
        lesson = _read_lessons(lessons)[0]
        assert lesson["times_failed"] == 3
        assert lesson["status"] == "needs_review"

    def test_inconclusive_verdicts_never_touch_a_lesson(self, lessons):
        board = _board(status=tasks.STATUS_RESOLVED)          # nobody acted
        logged = close_board_outcomes(board, run_id="run-x")
        assert logged[0]["verdict"] == "expired"
        lesson = _read_lessons(lessons)[0]
        assert lesson["times_applied"] == 0 and lesson["confidence"] == 0.3

    def test_unexecuted_retry_exhaustion_does_not_teach_failure(self, lessons):
        board = _board(status=tasks.STATUS_EXPIRED,
                       retry_count=tasks.RETRY_CAP, executed=False)
        logged = close_board_outcomes(board, run_id="run-x")
        assert logged[0]["verdict"] == "expired"
        lesson = _read_lessons(lessons)[0]
        assert lesson["times_applied"] == 0 and lesson["times_failed"] == 0
        record = advice_log.read_advice(run_id="run-x")[0]
        assert record["status"] == "expired"
        assert record["linked_lessons"] == ["L-0099"]

    def test_it_runs_once_per_task(self, lessons):
        board = _board(status=tasks.STATUS_RESOLVED, executed=True)
        first = close_board_outcomes(board, run_id="run-x")
        second = close_board_outcomes(board, run_id="run-x")
        assert len(first) == 1 and second == []
        lesson = _read_lessons(lessons)[0]
        assert lesson["times_helped"] == 1, "a task must not be counted twice"

    def test_open_tasks_are_skipped(self, lessons):
        assert close_board_outcomes(_board(), run_id="run-x") == []
        assert _read_lessons(lessons)[0]["times_applied"] == 0

    def test_every_verdict_lands_in_the_advice_log(self, lessons):
        board = _board(status=tasks.STATUS_RESOLVED, executed=True)
        close_board_outcomes(board, run_id="run-x", day="day 3")
        records = advice_log.read_advice(run_id="run-x")
        assert len(records) == 1
        rec = records[0]
        assert rec["trigger"] == "planner"
        assert rec["status"] == "helped"
        assert rec["linked_lessons"] == ["L-0099"]
        assert rec["days_passed"] == 3
        assert rec["snapshot_day"] == "day 3"
        assert "ensure-beds" in str(rec["actions"])

    def test_the_day_roll_close_ignores_pre_decided_records(self, lessons):
        """A board verdict is final: close_outcomes must not re-judge it."""
        board = _board(status=tasks.STATUS_RESOLVED, executed=True)
        close_board_outcomes(board, run_id="run-x", day="day 3")
        before = _read_lessons(lessons)[0]

        close_outcomes({"alerts": [], "days_passed": 4}, run_id="run-x")

        after = _read_lessons(lessons)[0]
        assert after["times_helped"] == before["times_helped"] == 1

    def test_a_task_without_lessons_still_records(self, lessons):
        board = _board(status=tasks.STATUS_RESOLVED, executed=True)
        board[0].lesson_ids = []
        logged = close_board_outcomes(board, run_id="run-x")
        assert logged and logged[0]["verdict"] == "helped"
        assert advice_log.read_advice(run_id="run-x")


class TestVerdictIsOneFunction:
    def test_close_outcomes_and_the_board_agree_on_the_math(self, lessons):
        """Both layers move counters through the same helper."""
        board = _board(status=tasks.STATUS_RESOLVED, executed=True)
        close_board_outcomes(board, run_id="run-x")

        advice_id = advice_log.log_advice(
            run_id="run-y", snapshot_day="day 4", trigger="scheduled",
            severity="info", situation="Food stock low",
            actions=[{"action": "cook", "lesson_id": "L-0099"}],
            linked_lessons=["L-0099"], days_passed=4)
        advice_log.update_outcome(advice_id, "helped", "food days now 6")
        apply_verdict(["L-0099"], "helped", run_id="run-y")

        lesson = _read_lessons(lessons)[0]
        assert lesson["times_helped"] == 2
        assert lesson["times_applied"] == 2
        assert lesson["confidence"] == 0.5        # 0.3 + 0.1 + 0.1
        assert {*lesson["source_runs"]} == {"run-x", "run-y"}

    def test_apply_verdict_ignores_inconclusive_verdicts(self, lessons):
        assert apply_verdict(["L-0099"], "expired", run_id="run-x") is False
        assert _read_lessons(lessons)[0]["times_applied"] == 0

    def test_apply_verdict_ignores_unknown_lessons(self, lessons):
        assert apply_verdict(["L-0000"], "helped", run_id="run-x") is False
        assert _read_lessons(lessons)[0]["times_applied"] == 0


class TestBoardSurvivesTheNewFields:
    def test_a_board_written_before_these_fields_loads(self, monkeypatch, tmp_path):
        """executed/outcome_logged are new: old boards must keep their verdicts."""
        monkeypatch.setattr(config, "RUN_ID", "run-old-board")
        import json

        path = config.run_file(tasks.BOARD_FILE, create=True)
        with open(path, "w", encoding="utf-8") as f:
            json.dump({"tasks": [{
                "id": tasks.evidence_key("infrastructure", "gap:no_beds"),
                "title": "Build beds", "category": "infrastructure",
                "status": "resolved", "evidence": "gap:no_beds",
                "action": "ensure-beds", "lesson_ids": ["L-0099"],
            }]}, f)
        loaded = tasks.load_board()
        assert loaded[0].executed is False      # unknown -> conservative default
        assert loaded[0].outcome_logged is False
        verdict, _ = tasks.task_verdict(loaded[0])
        assert verdict == "expired", "an old resolved task cannot claim a win"
