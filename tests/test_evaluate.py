import json
import os
import shutil
import tempfile
import unittest

from smartrim import evaluate, monitor, protocol


def _snap(day, days_passed, colonists, mood, alerts, downed=None):
    return {
        "day": day,
        "status": {"daysPassed": days_passed, "colonistCount": colonists, "difficulty": "Adventure story",
                   "storyteller": "Cassandra Classic"},
        "summary": {
            "day": day,
            "colonist_count": colonists,
            "min_mood": mood,
            "downed": downed or [],
            "alerts": alerts,
        },
        "alerts": {"activeAlerts": [{"label": label} for label in alerts]},
    }


class TestEvaluate(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp()
        self.runs = os.path.join(self.tmp, "runs")
        self.snaps = os.path.join(self.tmp, "snapshots")
        self.advice = os.path.join(self.tmp, "advice.jsonl")
        os.makedirs(self.runs)

    def tearDown(self):
        shutil.rmtree(self.tmp, ignore_errors=True)

    def _write_run(self, run_id, arm, days, snaps, advice_rows, urgent=1, pauses=1):
        dest = os.path.join(self.snaps, run_id)
        os.makedirs(dest, exist_ok=True)
        for snap in snaps:
            label = str(snap["day"]).replace("/", "-")
            path = os.path.join(dest, f"day-{label}.json")
            with open(path, "w", encoding="utf-8") as fh:
                json.dump(snap, fh)
        final = os.path.join(dest, f"end-day-{days}.json")
        with open(final, "w", encoding="utf-8") as fh:
            json.dump(snaps[-1], fh)
        marker = {
            "run_id": run_id,
            "arm": arm,
            "observe_only": arm == "off",
            "days_passed": days,
            "urgent_alerts": urgent,
            "auto_pauses": pauses,
            "stop_reason": "run_length",
            "snapshots_dir": dest,
            "final_snapshot": final,
        }
        with open(os.path.join(self.runs, f"{run_id}.end.json"), "w", encoding="utf-8") as fh:
            json.dump(marker, fh)
        with open(self.advice, "a", encoding="utf-8") as fh:
            for row in advice_rows:
                row = dict(row)
                row["run_id"] = run_id
                fh.write(json.dumps(row) + "\n")

    def test_summarize_separates_runs_and_arms(self):
        on_snaps = [
            _snap("2nd of Aprimay, 5500", 1, 3, 60, ["Low food"]),
            _snap("10th of Aprimay, 5500", 10, 2, 40, ["Medicine stock low"]),
        ]
        off_snaps = [
            _snap("4th of Aprimay, 5500", 3, 3, 55, []),
            _snap("10th of Aprimay, 5500", 10, 3, 70, []),
        ]
        self._write_run("run-on", "on", 11, on_snaps, [
            {"status": "helped", "severity": "warning", "auto_paused": False},
            {"status": "failed", "severity": "urgent", "auto_paused": True},
            {"status": "open", "severity": "info", "auto_paused": False},
        ], urgent=2, pauses=1)
        self._write_run("run-off", "off", 11, off_snaps, [], urgent=0, pauses=0)

        on = evaluate.summarize_run("run-on", self.runs, self.advice, self.snaps)
        off = evaluate.summarize_run("run-off", self.runs, self.advice, self.snaps)

        self.assertEqual(on["arm"], "on")
        self.assertEqual(off["arm"], "off")
        self.assertEqual(on["colonists_alive_day10"], 2)
        self.assertEqual(off["colonists_alive_day10"], 3)
        self.assertEqual(on["first_low_food_day"], "2nd of Aprimay, 5500")
        self.assertEqual(on["first_medicine_day"], "10th of Aprimay, 5500")
        self.assertIsNone(off["first_low_food_day"])
        self.assertEqual(on["advice_helped"], 1)
        self.assertEqual(on["advice_failed"], 1)
        self.assertEqual(on["advice_ignored"], 1)
        self.assertEqual(off["advice_helped"], 0)
        self.assertEqual(on["auto_pauses"], 1)
        self.assertEqual(off["auto_pauses"], 0)
        self.assertEqual(on["lowest_mood"], 40)

    def test_medical_treatment_is_not_a_medicine_shortage(self):
        snaps = [_snap("3rd of Aprimay, 5500", 2, 3, 50, ["Medical treatment needed"])]
        self._write_run("run-med", "on", 11, snaps, [], urgent=0, pauses=0)
        row = evaluate.summarize_run("run-med", self.runs, self.advice, self.snaps)
        self.assertIsNone(row["first_medicine_day"])

    def test_compare_is_descriptive_and_flags_small_n(self):
        for i, arm in enumerate(("on", "off", "on")):
            snaps = [_snap("10th of Aprimay, 5500", 10, 3 - i, 50 + i, [])]
            self._write_run(f"r{i}", arm, 11, snaps, [], urgent=i, pauses=1 if arm == "on" else 0)
        rows = [evaluate.summarize_run(f"r{i}", self.runs, self.advice, self.snaps) for i in range(3)]
        summary = evaluate.arm_summary(rows)
        self.assertEqual(summary["on"]["n"], 2)
        self.assertEqual(summary["off"]["n"], 1)
        self.assertNotIn("p_value", summary["on"])
        text = evaluate.format_arm_summary(summary)
        self.assertIn("no significance test", text.lower())
        self.assertIn("fewer than 3 runs", text)
        report = evaluate.render_report(rows)
        self.assertIn("Exit not met", report)

    def test_arm_aliases_and_legacy_id_suffixes_are_normalized(self):
        self.assertEqual(evaluate._arm({"arm": "ADV"}), "on")
        self.assertEqual(evaluate._arm({"arm": "obs"}), "off")
        self.assertEqual(evaluate._arm({}, "run-001-obs-cassandra"), "off")
        self.assertEqual(evaluate._arm({}, "run-001-adv-cassandra"), "on")
        self.assertEqual(evaluate._arm({}, "manual-check"), "unknown")

    def test_non_adviser_arms_never_report_auto_pauses(self):
        snaps = [_snap("10th of Aprimay, 5500", 10, 3, 50, [])]
        advice = [{"status": "open", "severity": "urgent", "auto_paused": True}]
        self._write_run("run-reflex", "reflex", 11, snaps, advice, pauses=99)
        self._write_run("run-001-obs", "off", 11, snaps, advice, pauses=99)

        reflex = evaluate.summarize_run("run-reflex", self.runs, self.advice, self.snaps)
        off = evaluate.summarize_run("run-001-obs", self.runs, self.advice, self.snaps)
        self.assertEqual(reflex["auto_pauses"], 0)
        self.assertEqual(off["auto_pauses"], 0)

    def test_event_metrics_count_onsets_and_include_incident_snapshots(self):
        snaps = [
            _snap("1st of Aprimay, 5500", 0, 3, 50, ["Mental break"], downed=["A"]),
            _snap("2nd of Aprimay, 5500", 1, 3, 50, ["Mental break"], downed=["A"]),
            _snap("3rd of Aprimay, 5500", 2, 3, 50, []),
            _snap("4th of Aprimay, 5500", 3, 3, 50, [], downed=["A"]),
        ]
        self._write_run("run-events", "on", 11, snaps, [])
        incident = _snap("3rd of Aprimay, 5500", 2, 3, 20, ["Berserk"], downed=["B"])
        incident["timestamp"] = "2026-11-05T12:30:00"
        incident_path = os.path.join(self.snaps, "run-events", "reflex-20261105-123000.json")
        with open(incident_path, "w", encoding="utf-8") as fh:
            json.dump(incident, fh)

        row = evaluate.summarize_run("run-events", self.runs, self.advice, self.snaps)
        self.assertEqual(row["downed_events"], 3)  # A twice, plus B's short incident
        self.assertEqual(row["break_events"], 2)  # persistent daily alert counted once
        self.assertEqual(row["lowest_mood"], 20)

    def test_archived_runs_are_discovered_with_their_own_artifacts(self):
        run_id = "run-800-adv"
        snaps = [_snap("10th of Aprimay, 5500", 10, 2, 40, [])]
        advice = [{"status": "helped", "severity": "urgent", "auto_paused": True}]
        self._write_run(run_id, "adv", 11, snaps, advice)
        legacy_marker = os.path.join(self.runs, f"{run_id}.end.json")
        with open(legacy_marker, encoding="utf-8") as fh:
            marker = json.load(fh)
        os.remove(legacy_marker)
        marker["protocol"] = protocol.protocol_fingerprint(
            storyteller="Cassandra Classic", difficulty="Adventure story", run_days=11,
        )

        archived = os.path.join(self.runs, "archive", f"{run_id}-20261125-120000")
        os.makedirs(archived)
        shutil.move(os.path.join(self.snaps, run_id), os.path.join(archived, "snapshots"))
        with open(os.path.join(archived, "advice.jsonl"), "w", encoding="utf-8") as fh:
            fh.write(json.dumps(dict(advice[0], run_id=run_id)) + "\n")
        with open(os.path.join(archived, "end.json"), "w", encoding="utf-8") as fh:
            json.dump(marker, fh)  # deliberately retains the now-stale live paths

        row = evaluate.summarize_run(run_id, self.runs, None)
        self.assertEqual(row["arm"], "on")
        self.assertEqual(row["colonists_alive_day10"], 2)
        self.assertEqual(row["advice_helped"], 1)
        self.assertTrue(row["protocol_ok"])
        rows, excluded = evaluate._rows_from_dir(self.runs, None, None)
        self.assertEqual([item["run_id"] for item in rows], [run_id])
        self.assertEqual(excluded, [])

    def test_legacy_root_marker_uses_the_runs_own_advice_ledger(self):
        run_id = "run-legacy"
        snaps = [_snap("10th of Aprimay, 5500", 10, 3, 50, [])]
        self._write_run(run_id, "on", 11, snaps, [
            {"status": "failed", "severity": "info", "auto_paused": False},
        ])
        run_dir = os.path.join(self.runs, run_id)
        os.makedirs(run_dir)
        with open(os.path.join(run_dir, "advice.jsonl"), "w", encoding="utf-8") as fh:
            fh.write(json.dumps({"run_id": run_id, "status": "helped"}) + "\n")

        row = evaluate.summarize_run(run_id, self.runs, None, self.snaps)
        self.assertEqual(row["advice_helped"], 1)
        self.assertEqual(row["advice_failed"], 0)

    def test_missing_marker_does_not_crash(self):
        row = evaluate.summarize_run("missing", self.runs, self.advice, self.snaps)
        self.assertEqual(row["arm"], "unknown")
        self.assertIsNone(row["days_survived"])
        self.assertFalse(row["has_end_marker"])


class TestObserveOnly(unittest.TestCase):
    def test_flag_parsing(self):
        self.assertTrue(monitor.configure_observe_only(["--observe-only"]))
        self.assertFalse(monitor.configure_observe_only(["--advise"]))
        self.assertFalse(monitor.adviser_acts(True))
        self.assertTrue(monitor.adviser_acts(False))

    def test_end_marker_records_arm(self):
        client = _Client()
        marker = monitor.write_run_end(client, "off-run", 11, observe_only=True, urgent_alerts=2, auto_pauses=0)
        data = json.load(open(marker, encoding="utf-8"))
        self.assertEqual(data["arm"], "off")
        self.assertEqual(data["auto_pauses"], 0)
        self.assertEqual(data["urgent_alerts"], 2)
        self.assertTrue(os.path.exists(data["final_snapshot"]))
        self.assertIn("off-run", data["snapshots_dir"])
        # observe-only runs never pause, even at run end
        self.assertFalse(any(c[0] == "set_speed" for c in client.calls))


class _Client:
    def __init__(self):
        self.calls = []

    def call_tool(self, name, arguments=None):
        self.calls.append((name, arguments))
        if name == "get_status":
            return {"colonistCount": 3, "daysPassed": 11, "difficulty": "Adventure story",
                    "storyteller": "Cassandra Classic"}
        if name == "get_conditions":
            return {"date": "11th of Aprimay, 5500", "hour": 0}
        if name == "list_colonists":
            return {"colonists": []}
        if name == "get_alerts":
            return {"activeAlerts": []}
        return {}


if __name__ == "__main__":
    unittest.main()
