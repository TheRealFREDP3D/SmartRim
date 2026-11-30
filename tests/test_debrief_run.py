"""Prose debriefs and run archival must stay scoped to the requested run."""

import json
import os
from unittest import mock

from smartrim import advice_log, config, debrief


def _snapshot():
    return {
        "day": "1st of Aprimay, 5500",
        "conditions": {"date": "1st of Aprimay, 5500", "hour": 6},
        "status": {"colonistCount": 1},
        "colonists": {"colonists": [{"name": "A", "health": 100, "mood": 50}]},
        "summary": {"colonist_count": 1, "min_mood": 50},
        "alerts": {"activeAlerts": []},
        "resources": {"resources": []},
    }


def _write_advice(run_id, advice_id, situation):
    path = config.advice_file(run_id, create=True)
    with open(path, "w", encoding="utf-8") as fh:
        fh.write(json.dumps({
            "advice_id": advice_id, "run_id": run_id, "trigger": "scheduled",
            "severity": "info", "status": "open", "situation": situation,
        }) + "\n")
    return path


def test_generate_debrief_reads_requested_ledger_not_active_override(tmp_path):
    requested = "run-requested"
    other = "run-other"
    snapshots = config.snapshots_dir(requested, create=True)
    with open(os.path.join(snapshots, "day-1.json"), "w", encoding="utf-8") as fh:
        json.dump(_snapshot(), fh)
    _write_advice(requested, "adv-requested", "requested situation")
    other_path = _write_advice(other, "adv-other", "other situation")
    output = str(tmp_path / "debriefs")

    with mock.patch.object(advice_log, "ADVICE_FILE", other_path):
        path = debrief.generate_debrief(snapshots, output, requested)

    text = open(path, encoding="utf-8").read()
    assert "adv-requested" in text
    assert "requested situation" in text
    assert "adv-other" not in text
    assert "other situation" not in text


def test_archive_repoints_marker_paths_to_the_archived_snapshots():
    run_id = "run-850-adv"
    run_dir = config.run_dir(run_id)
    snapshots = config.snapshots_dir(run_id, create=True)
    final = os.path.join(snapshots, "end-day-11.json")
    with open(final, "w", encoding="utf-8") as fh:
        json.dump(_snapshot(), fh)
    marker_path = config.run_file("end.json", run_id, create=True)
    with open(marker_path, "w", encoding="utf-8") as fh:
        json.dump({
            "run_id": run_id,
            "stop_reason": "run_length",
            "snapshots_dir": snapshots,
            "final_snapshot": final,
        }, fh)

    archived = debrief.archive_runtime_artifacts(run_id)

    assert not os.path.exists(run_dir)
    with open(os.path.join(archived, "end.json"), encoding="utf-8") as fh:
        marker = json.load(fh)
    assert marker["snapshots_dir"] == os.path.join(archived, "snapshots")
    assert marker["final_snapshot"] == os.path.join(archived, "snapshots", "end-day-11.json")
    assert os.path.isfile(marker["final_snapshot"])
