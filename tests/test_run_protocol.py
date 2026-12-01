import json
import os
import unittest
from unittest.mock import patch

from smartrim import monitor
from smartrim.monitor import run_length_reached


class FakeClient:
    def __init__(self):
        self.calls = []

    def call_tool(self, name, arguments=None):
        self.calls.append((name, arguments))
        if name == "get_status":
            return {"colonistCount": 3, "daysPassed": 10}
        if name == "get_conditions":
            return {"date": "10th of Septober, 5500", "hour": 0}
        if name == "list_colonists":
            return {"colonists": []}
        return {}


class TestRunLength(unittest.TestCase):
    def test_below_limit(self):
        self.assertFalse(run_length_reached(9, 10))

    def test_at_limit(self):
        self.assertTrue(run_length_reached(10, 10))

    def test_above_limit(self):
        self.assertTrue(run_length_reached(11, 10))

    def test_unknown_days_never_ends(self):
        self.assertFalse(run_length_reached(None, 10))

    def test_default_uses_monitor_run_days(self):
        from unittest.mock import patch

        # Exercise the function's default branch, not an explicitly forwarded
        # copy of the configuration value.
        with patch.object(monitor, "RUN_DAYS", 11):
            self.assertFalse(run_length_reached(10))
            self.assertTrue(run_length_reached(11))


class TestRunEndMarker(unittest.TestCase):
    """Runtime paths come from config, which conftest points at a tmp dir."""

    def test_marker_written_and_game_paused(self):
        client = FakeClient()
        marker = monitor.write_run_end(client, "test-run", 10)
        self.assertTrue(os.path.exists(marker))
        self.assertEqual(os.path.basename(marker), "end.json")
        data = json.load(open(marker, encoding="utf-8"))
        self.assertEqual(data["run_id"], "test-run")
        self.assertEqual(data["days_passed"], 10)
        self.assertTrue(os.path.exists(data["final_snapshot"]))
        # The final snapshot is named for the run's end, so it is
        # distinguishable from any other day's snapshot.
        self.assertEqual(os.path.basename(data["final_snapshot"]),
                         "end-day-10.json")
        names = [c[0] for c in client.calls]
        self.assertIn("set_speed", names)
        pause = next(c for c in client.calls if c[0] == "set_speed")
        self.assertEqual(pause[1], {"action": "pause"})

    def test_negative_run_days_normalized_in_end_marker(self):
        client = FakeClient()
        with patch.object(monitor, "RUN_DAYS", -3), patch("smartrim.config.RUN_DAYS", -3):
            marker_path = monitor.write_run_end(client, "test-neg-run", 5)
        data = json.load(open(marker_path, encoding="utf-8"))
        self.assertEqual(data["run_days"], 0)
        self.assertEqual(data["protocol"]["run_days"], 0)


class TestSnapshotRetention(unittest.TestCase):
    def test_prunes_old_daily_snapshots_keeps_reflex_and_end(self):
        class NoDateClient(FakeClient):
            def call_tool(self, name, arguments=None):
                if name == "get_conditions":
                    return {"hour": 0}
                return super().call_tool(name, arguments)

        client = NoDateClient()
        run_id = "test-retention"
        dest = monitor.snapshot_dir_for(run_id)
        os.makedirs(dest, exist_ok=True)
        # Pre-create reflex/end snapshots that must be preserved
        for name in ("reflex-99.json", "end-day-1.json"):
            p = os.path.join(dest, name)
            with open(p, "w", encoding="utf-8") as f:
                json.dump({"x": 1}, f)
            os.utime(p, (1000, 1000))

        with patch("smartrim.config.SNAPSHOT_RETENTION", 2):
            monitor.write_snapshot(client, "1", run_id=run_id)
            os.utime(os.path.join(dest, "day-1.json"), (1001, 1001))
            monitor.write_snapshot(client, "2", run_id=run_id)
            os.utime(os.path.join(dest, "day-2.json"), (1002, 1002))
            monitor.write_snapshot(client, "3", run_id=run_id)
            os.utime(os.path.join(dest, "day-3.json"), (1003, 1003))
            # Force one more prune pass to make ordering deterministic
            monitor._prune_daily_snapshots(dest, prefix="day", filename_stem=None)

        names = sorted(os.listdir(dest))
        self.assertIn("reflex-99.json", names)
        self.assertIn("end-day-1.json", names)
        day_files = [n for n in names if n.startswith("day-") and n.endswith(".json")]
        self.assertEqual(len(day_files), 2)
        self.assertEqual(day_files, ["day-2.json", "day-3.json"])


if __name__ == "__main__":
    unittest.main()
