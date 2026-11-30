import json
import os
import unittest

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


if __name__ == "__main__":
    unittest.main()
