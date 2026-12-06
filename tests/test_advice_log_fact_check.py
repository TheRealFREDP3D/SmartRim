from smartrim import advice_log, config


def test_set_fact_check_stores_rating_and_signal(tmp_path, monkeypatch):
    run_id = "run-factcheck"
    (tmp_path / "runtime" / run_id).mkdir(parents=True)
    monkeypatch.setattr(config, "RUNTIME_DIR", str(tmp_path / "runtime"))
    monkeypatch.setattr(config, "RUN_ID", run_id)
    monkeypatch.setattr(advice_log, "ADVICE_DIR", None)
    monkeypatch.setattr(advice_log, "ADVICE_FILE", None)

    advice_id = advice_log.log_advice(
        run_id=run_id,
        snapshot_day="Day 1",
        trigger="counselor",
        severity="warning",
        situation="Low food",
        actions=[{"action": "Cook meals", "rationale": "Need food"}],
        advice_id="adv-fc-1",
    )

    ok = advice_log.set_fact_check(
        advice_id,
        "yes",
        note="helped",
        task_id="task-1",
        evidence={"foodDays": 3.2},
    )
    assert ok is True

    rec = advice_log.find_advice_by_id("adv-fc-1")
    assert rec is not None
    assert rec["status"] == "resolved"
    assert rec["rating"] == "yes"
    assert rec["outcome_signal"] == "positive"
    assert rec["task_id"] == "task-1"
    assert rec["resolution_evidence"]["foodDays"] == 3.2
