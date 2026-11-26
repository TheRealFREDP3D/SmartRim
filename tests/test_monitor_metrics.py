"""Run-arm and auto-pause metrics must describe actual behavior."""

from smartrim import advice_log, monitor


def test_run_arm_requires_live_reflex_execution(monkeypatch):
    monkeypatch.setattr(monitor, "OBSERVE_ONLY", False)
    monkeypatch.setattr(monitor, "REFLEX_ENABLED", True)
    monkeypatch.setenv("REFLEX_DRY_RUN", "1")
    assert monitor._run_arm() == "on"
    monkeypatch.setenv("REFLEX_DRY_RUN", "0")
    assert monitor._run_arm() == "reflex"
    monkeypatch.setattr(monitor, "OBSERVE_ONLY", True)
    assert monitor._run_arm() == "off"


def test_urgent_advice_ledger_metadata_matches_reflex_mode(tmp_path, monkeypatch):
    ledger = tmp_path / "advice.jsonl"
    monkeypatch.setattr(advice_log, "ADVICE_FILE", str(ledger))
    monkeypatch.setattr(monitor, "RUN_ID", "run-metrics")
    monkeypatch.setattr(monitor, "_advice_context", lambda *a, **k: ({}, {}, [], []))
    urgent = [{"category": "raid", "message": "Raid incoming"}]

    monkeypatch.setattr(monitor, "REFLEX_ENABLED", True)
    monitor._log_urgent(None, {}, {}, urgent, urgent, "day-1")
    assert advice_log.read_advice(run_id="run-metrics")[-1]["auto_paused"] is False

    monkeypatch.setattr(monitor, "REFLEX_ENABLED", False)
    urgent = [{"category": "fire", "message": "Fire broke out"}]
    monitor._log_urgent(None, {}, {}, urgent, urgent, "day-1")
    assert advice_log.read_advice(run_id="run-metrics")[-1]["auto_paused"] is True
