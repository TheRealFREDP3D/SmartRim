from smartrim import config, lifecycle_log


def test_lifecycle_log_round_trip(tmp_path, monkeypatch):
    run_id = "run-999-adv"
    run_dir = tmp_path / "runtime" / run_id
    run_dir.mkdir(parents=True)
    monkeypatch.setattr(config, "RUNTIME_DIR", str(tmp_path / "runtime"))
    monkeypatch.setattr(config, "RUN_ID", run_id)

    ev = lifecycle_log.log_event(
        event_type="advice.candidate",
        advice_id="adv-1",
        task_id="task-1",
        run_id=run_id,
        state="candidate",
        actor="counselor",
        source="counselor",
        title="Build beds",
        reported_to=["game_ui.tasklist"],
    )
    assert ev is not None
    events = lifecycle_log.read_events(run_id=run_id)
    assert len(events) == 1
    assert events[0]["event_type"] == "advice.candidate"
    assert events[0]["advice_id"] == "adv-1"
    assert events[0]["state"] == "candidate"
