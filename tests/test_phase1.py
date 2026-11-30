import json
import os
import shutil
import tempfile
import unittest
from unittest import mock

from smartrim import monitor
from smartrim.debrief import generate_debrief
from smartrim.monitor import PollResult, normalize_snapshot, poll_once, run_reflex_checks


class FakeClient:
    """Replays a recorded snapshot for every tool call."""

    def __init__(self, snapshot):
        self.snapshot = snapshot
        self.calls = []
        self.detailed_calls = []

    def call_tool(self, name, arguments=None):
        self.calls.append(name)
        self.detailed_calls.append((name, arguments or {}))
        if name == "get_status":
            return self.snapshot.get("status", {})
        if name == "get_conditions":
            return self.snapshot.get("conditions", {})
        if name == "list_colonists":
            return self.snapshot.get("colonists", {})
        if name == "get_resources":
            return self.snapshot.get("resources", {})
        if name == "get_research":
            return self.snapshot.get("research", {})
        if name == "get_alerts":
            return self.snapshot.get("alerts", {})
        if name == "list_things":
            return {"things": []}
        if name == "list_wildlife":
            return {"animals": []}
        if name == "set_speed":
            return {"ok": True}
        return {}


class TestReflexChecks(unittest.TestCase):
    def setUp(self):
        path = os.path.join(os.path.dirname(__file__), "fixtures", "snapshot_day13.json")
        self.snapshot = json.load(open(path))
        self.client = FakeClient(self.snapshot)

    def test_enemies_label_is_urgent(self):
        # "Enemies" is what RimWorld actually shows for a raid; "enemy" did not match.
        self.assertTrue(monitor._is_urgent_label("Enemies"))
        self.assertTrue(monitor._is_urgent_label("Raid incoming"))
        self.assertFalse(monitor._is_urgent_label("Need batteries"))

    def test_run_reflex_checks_returns_list(self):
        alerts = run_reflex_checks(self.client)
        self.assertIsInstance(alerts, list)

    def test_low_food_alert_present(self):
        # The Session 5 final state had "Low food" alert
        alerts = run_reflex_checks(self.client)
        cats = [a.get("category") for a in alerts]
        # Either game_alert or food_low should fire
        self.assertTrue(
            "low_food" in cats or "game_alert" in cats or "food_low" in cats,
            f"Expected a food-related alert, got {cats}",
        )

    def test_no_crash_on_empty_snapshot(self):
        empty = {"status": {}, "conditions": {}, "colonists": {}, "resources": {}, "alerts": {}}
        client = FakeClient(empty)
        alerts = run_reflex_checks(client)
        self.assertIsInstance(alerts, list)

    def test_raw_ingredients_are_not_food(self):
        """run-005 starved with a full pantry: 100 rice is not 100 meals.

        The reflex check counted rice/corn/potato/berry/meat into the meal
        total, while normalize_snapshot in the same module refused to — so the
        monitor reported plenty of food and starvation at the same time.
        """
        only_raw = {
            "status": {"colonistCount": 2, "daysPassed": 3, "loaded": True},
            "conditions": {"date": "3rd of Aprimay, 5500", "hour": 6},
            "colonists": {"colonists": []},
            "resources": {"resources": [
                {"defName": "RawRice", "count": 400},
                {"defName": "RawPotatoes", "count": 200},
                {"defName": "Meat", "count": 50},
            ]},
        }
        alerts = run_reflex_checks(FakeClient(only_raw))
        cats = [a.get("category") for a in alerts]
        self.assertIn("food_low", cats, f"raw stock must not read as meals: {alerts}")

        meals = {
            "status": {"colonistCount": 2, "daysPassed": 3, "loaded": True},
            "conditions": {"date": "3rd of Aprimay, 5500", "hour": 6},
            "colonists": {"colonists": []},
            "resources": {"resources": [
                {"defName": "MealSimple", "count": 40},
                {"defName": "RawRice", "count": 400},
            ]},
        }
        alerts = run_reflex_checks(FakeClient(meals))
        self.assertNotIn("food_low", [a.get("category") for a in alerts])

    def test_ready_to_eat_food_counts_only_meals(self):
        counts = monitor._ready_to_eat_food({
            "MealSimple": 12, "MealFine": 3, "Pemmican": 5,
            "Kibble": 7, "PackagedSurvivalMeal": 2, "NutrientPaste": 4,
            "RawRice": 400, "Meat": 50, "WoodLog": 900, "junk": "x",
        })
        self.assertEqual(counts, 12 + 3 + 5 + 7 + 2 + 4)


class TestNormalizeSnapshot(unittest.TestCase):
    def test_normalize_adds_summary(self):
        path = os.path.join(os.path.dirname(__file__), "fixtures", "snapshot_day13.json")
        snapshot = json.load(open(path))
        out = normalize_snapshot(snapshot)
        self.assertIn("summary", out)
        self.assertIsInstance(out["summary"], dict)

    def test_food_days_counts_meals_not_raw_units(self):
        snapshot = {
            "status": {"colonistCount": 2, "daysPassed": 1},
            "conditions": {},
            "colonists": {"colonists": []},
            "resources": {"resources": [
                {"defName": "RawRice", "label": "rice", "count": 100},
                {"defName": "MealSimple", "label": "simple meal", "count": 4},
            ]},
            "alerts": {},
        }
        out = normalize_snapshot(snapshot)
        # 4 meals / (2 colonists * 2 meals per day) = 1.0 day
        self.assertEqual(out["summary"]["food_days"], 1.0)


class TestPollOnce(unittest.TestCase):
    """poll_once writes only into runtime/<run>/ (isolated by conftest)."""

    def setUp(self):
        self._old_run_id = monitor.RUN_ID
        self._old_observe = monitor.OBSERVE_ONLY
        monitor.RUN_ID = "test-poll"
        monitor.OBSERVE_ONLY = True  # no advice logging, no reflex writes

    def tearDown(self):
        monitor.RUN_ID = self._old_run_id
        monitor.OBSERVE_ONLY = self._old_observe

    def _client(self, snapshot):
        return FakeClient(snapshot)

    def _client(self, snapshot):
        return FakeClient(snapshot)

    def test_day_rolled(self):
        snapshot = {
            "status": {"colonistCount": 3, "daysPassed": 2, "loaded": True, "programState": "Playing"},
            "conditions": {"date": "3rd of Aprimay, 5500", "hour": 6},
            "colonists": {"colonists": [{"name": "A", "mood": 80, "health": 100}]},
            "resources": {"resources": []},
            "alerts": {"activeAlerts": []},
            "research": {},
        }
        client = self._client(snapshot)
        state = PollResult(last_day=None, snapshotted_day=None)
        new = poll_once(client, state)
        self.assertEqual(new.snapshotted_day, "3rd of Aprimay, 5500")
        self.assertEqual(new.last_day, "3rd of Aprimay, 5500")
        self.assertFalse(new.run_ended)

    def test_run_length_reached(self):
        snapshot = {
            "status": {"colonistCount": 3, "daysPassed": 11, "loaded": True, "programState": "Playing"},
            "conditions": {"date": "12th of Aprimay, 5500", "hour": 6},
            "colonists": {"colonists": [{"name": "A", "mood": 80, "health": 100}]},
            "resources": {"resources": []},
            "alerts": {"activeAlerts": []},
            "research": {},
        }
        client = self._client(snapshot)
        state = PollResult()
        with mock.patch.object(monitor, "RUN_DAYS", 11):
            new = poll_once(client, state)
        self.assertTrue(new.run_ended)

    def test_urgent_alert_fired(self):
        snapshot = {
            "status": {"colonistCount": 3, "daysPassed": 2, "loaded": True, "programState": "Playing"},
            "conditions": {"date": "3rd of Aprimay, 5500", "hour": 6},
            "colonists": {"colonists": [{"name": "A", "mood": 1, "health": 100, "downed": False}]},
            "resources": {"resources": []},
            "alerts": {"activeAlerts": [{"label": "Raid: enemies"}]},
            "research": {},
        }
        client = self._client(snapshot)
        state = PollResult(last_day="3rd of Aprimay, 5500", snapshotted_day="3rd of Aprimay, 5500")
        new = poll_once(client, state)
        self.assertGreaterEqual(new.urgent_alerts, 1)

    def test_reflex_enabled_skips_auto_pause(self):
        snapshot = {
            "status": {"colonistCount": 3, "daysPassed": 2, "loaded": True, "programState": "Playing"},
            "conditions": {"date": "3rd of Aprimay, 5500", "hour": 6},
            "colonists": {"colonists": [{"name": "A", "mood": 50, "health": 100, "downed": False}]},
            "resources": {"resources": []},
            "alerts": {"activeAlerts": [{"label": "Enemies"}]},
            "research": {},
        }
        client = self._client(snapshot)
        state = PollResult(last_day="3rd of Aprimay, 5500", snapshotted_day="3rd of Aprimay, 5500")
        with mock.patch.object(monitor, "OBSERVE_ONLY", False), \
             mock.patch.object(monitor, "REFLEX_ENABLED", True), \
             mock.patch.object(monitor, "_REFLEX_ACTOR", None):
            poll_once(client, state)
        self.assertNotIn("set_speed", client.calls)
        self.assertEqual(state.auto_pauses, 0)

    def test_reflex_disabled_still_pauses(self):
        snapshot = {
            "status": {"colonistCount": 3, "daysPassed": 2, "loaded": True, "programState": "Playing"},
            "conditions": {"date": "3rd of Aprimay, 5500", "hour": 6},
            "colonists": {"colonists": [{"name": "A", "mood": 50, "health": 100, "downed": False}]},
            "resources": {"resources": []},
            "alerts": {"activeAlerts": [{"label": "Enemies"}]},
            "research": {},
        }
        client = self._client(snapshot)
        state = PollResult(last_day="3rd of Aprimay, 5500", snapshotted_day="3rd of Aprimay, 5500")
        with mock.patch.object(monitor, "OBSERVE_ONLY", False), \
             mock.patch.object(monitor, "REFLEX_ENABLED", False), \
             mock.patch.object(monitor, "_REFLEX_ACTOR", None):
            poll_once(client, state)
        self.assertEqual(
            [call for call in client.detailed_calls if call[0] == "set_speed"],
            [("set_speed", {"action": "pause"})],
        )
        self.assertEqual(state.auto_pauses, 1)

class TestDebrief(unittest.TestCase):
    def test_generate_debrief_with_fixture(self):
        d = tempfile.mkdtemp()
        sdir = os.path.join(d, "snapshots")
        ddir = os.path.join(d, "debriefs")
        os.makedirs(sdir)
        os.makedirs(ddir)
        # copy fixture as a snapshot
        shutil.copy(
            os.path.join(os.path.dirname(__file__), "fixtures", "snapshot_day13.json"),
            os.path.join(sdir, "day-13th of Septober, 5500.json"),
        )
        path = generate_debrief(sdir, ddir, "test-run")
        self.assertTrue(os.path.exists(path))
        content = open(path).read()
        self.assertIn("Debrief: test-run", content)
        self.assertIn("Colony Timeline", content)


if __name__ == "__main__":
    unittest.main()
