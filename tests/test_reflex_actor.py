"""Tests for the Layer 2 reflex actor (smartrim/reflex_actor.py)."""

import json
import os
import shutil
import tempfile
import unittest
from datetime import datetime, timedelta
from typing import ClassVar

from smartrim.reflex_actor import (
    ReflexAction,
    ReflexActor,
    close_action_outcomes,
    load_reflex_actions,
)
from smartrim.reflex_preconditions import (
    PRECONDITIONS,
    has_downed_colonist,
    has_fire_alert,
    has_food_alert,
    has_raid_alert,
    has_research_idle_alert,
    has_shooter_above_5,
    has_unassigned_colonist,
    has_wounded_colonist,
    none_drafted,
)


def _write(path, data):
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, "w", encoding="utf-8") as f:
        if isinstance(data, str):
            f.write(data)
        else:
            json.dump(data, f)


# Infrastructure that already exists, so evaluate() does not synthesize the
# "no beds / no walls / no stockpile / no power" gap alerts. Tests that use
# this keep their focus on the alert they actually care about.
_INFRA_PRESENT = {
    "beds": [{"id": 1}],
    "walls": [{"id": 2}],
    "zones": [{"kind": "stockpile", "id": 3}],
    "power": {"grids": [{"id": 4}]},
}


class _FakeCounselor:
    """Records calls instead of hitting the game transport."""

    def __init__(self):
        self.calls = []
        self.zone_list = []
        self.zones_error = None          # set to a string to simulate list_zones failure
        self.food_zone_created = True
        self.start_food_zone_result = None    # tuple override, e.g. (True, "growing zone created")
        self.cooler_result = None            # tuple override for place_freezer_cooler
        self.cooler_result_default = (True, "cooler already in the freezer room")
        self.bed_pairs = []                  # [(colonist, bed_id)] for assign_beds
        self.assign_bed_result = True
        self.weapons = []                    # ground weapons for the equip reflex
        self.pawn_weapons = {}               # id -> weapon label (None = unarmed)
        self.research_project_set = True

    def say(self, message):
        self.calls.append(("say", message))
        return {"shown": True}

    def draft(self, colonists):
        self.calls.append(("draft", colonists if isinstance(colonists, list) else [colonists]))
        return {"drafted": True}

    def designate(self, *a, **kw):
        self.calls.append(("designate", a, kw))
        return {"designated": True}

    def assign(self, *a, **kw):
        self.calls.append(("assign", a, kw))
        return {"assigned": True}

    def order(self, colonist, target_id, command=None):
        self.calls.append(("order", colonist, target_id, command))
        return {"ordered": True}

    def set_priority(self, colonist, work_type, priority):
        self.calls.append(("set_priority", colonist, work_type, priority))
        return {"ok": True}

    def zones(self):
        self.calls.append(("zones",))
        if self.zones_error:
            return {"error": self.zones_error}
        return {"zones": self.zone_list}

    def place_freezer_cooler(self, label="freezer"):
        self.calls.append(("place_freezer_cooler", label))
        if self.cooler_result is not None:
            return self.cooler_result
        return self.cooler_result_default

    def unassigned_colonists_ready_for_beds(self):
        self.calls.append(("unassigned_colonists_ready_for_beds",))
        return list(self.bed_pairs)

    def assign_bed(self, bed_id, pawn_id):
        self.calls.append(("assign_bed", bed_id, pawn_id))
        return self.assign_bed_result

    def pawn_weapon(self, pawn_id):
        self.calls.append(("pawn_weapon", pawn_id))
        return self.pawn_weapons.get(str(pawn_id))

    def ground_weapons(self, *a, **kw):
        self.calls.append(("ground_weapons",))
        return list(self.weapons)

    def equip_weapon(self, pawn_id, item):
        self.calls.append(("equip_weapon", pawn_id, item))
        return {"equipped": True}

    def start_food_zone(self):
        self.calls.append(("start_food_zone",))
        if self.start_food_zone_result is not None:
            return self.start_food_zone_result
        return self.food_zone_created

    def ensure_research_project(self):
        self.calls.append(("ensure_research_project",))
        return self.research_project_set


class _Env:
    def __init__(self):
        self.saved = {k: os.environ.get(k) for k in
                      ("REFLEX_KILL", "REFLEX_DRY_RUN", "REFLEX_PAUSE", "RUN_ID")}

    def set(self, **kw):
        for k, v in kw.items():
            if v is None:
                os.environ.pop(k, None)
            else:
                os.environ[k] = v

    def restore(self):
        for k, v in self.saved.items():
            if v is None:
                os.environ.pop(k, None)
            else:
                os.environ[k] = v


class TestReflexWhitelist(unittest.TestCase):
    def test_loads_every_action_live(self):
        actions = {a.id: a for a in load_reflex_actions()}
        self.assertEqual(len(actions), 15)
        ids = set(actions)
        self.assertEqual(ids, {"draft-and-focus-fire", "designate-firefighting",
                               "assign-beds-to-unassigned", "ensure-beds",
                               "ensure-beds-when-short", "idle-ensure-food-supply",
                               "ensure-walls", "ensure-stockpile", "ensure-power",
                               "equip-unarmed-combatant", "rescue-downed",
                               "prioritize-treatment", "ensure-food-supply",
                               "ensure-work-types", "set-research-project"})
        # The operator asked for an autonomous run: no reflex may be a dry run.
        for action in actions.values():
            self.assertFalse(action.dry_run, action.id)
        raid = {"label": "Raid incoming!", "category": "game_alert", "message": "Raid incoming!"}
        fire = {"label": "Fire!", "category": "game_alert", "message": "A fire has broken out"}
        idle = {"label": "1 colonist idle", "category": "idle_colonist", "message": "1 colonist idle"}
        sys_alert = {"label": "Low food", "category": "food_low", "message": "Low food"}
        food = {"label": "Food stock low (12 units)", "category": "food_low", "message": "Food stock low"}
        self.assertTrue(actions["draft-and-focus-fire"].matches(raid))
        self.assertFalse(actions["draft-and-focus-fire"].matches(fire))
        self.assertTrue(actions["designate-firefighting"].matches(fire))
        self.assertTrue(actions["assign-beds-to-unassigned"].matches(idle))
        self.assertFalse(actions["assign-beds-to-unassigned"].matches(sys_alert))
        self.assertFalse(actions["draft-and-focus-fire"].matches(sys_alert))
        self.assertTrue(actions["ensure-food-supply"].matches(food))

    def test_actions_declare_the_tools_they_use(self):
        actions = {a.id: a for a in load_reflex_actions()}
        expected = {
            "draft-and-focus-fire": ["draft", "order_pawn"],
            "designate-firefighting": ["designate"],
            "assign-beds-to-unassigned": ["assign_building"],
            "ensure-beds": ["build"],
            "ensure-beds-when-short": ["build", "list_things", "list_colonists",
                                       "list_zones", "do_thing_action"],
            "idle-ensure-food-supply": ["designate", "set_growing_zone", "add_bill"],
            "ensure-walls": ["build"],
            "ensure-stockpile": ["designate", "build", "list_things",
                                 "list_colonists", "list_architect",
                                 "list_power_grids", "do_thing_action",
                                 "rename_zone", "set_stockpile_filter",
                                 "set_stockpile_priority"],
            "ensure-power": ["list_colonists", "list_power_grids", "list_architect",
                              "list_things", "build", "do_thing_action"],
            "equip-unarmed-combatant": ["list_things", "get_pawn", "manage_gear"],
            "rescue-downed": ["order_pawn"],
            "prioritize-treatment": ["set_work_priority"],
            "ensure-food-supply": ["designate", "set_growing_zone", "add_bill",
                                   "list_zones", "list_colonists", "list_things",
                                   "list_architect", "list_power_grids", "build",
                                   "rename_zone", "set_stockpile_filter",
                                   "set_stockpile_priority"],
            "ensure-work-types": ["list_colonists", "get_pawn", "set_work_priority"],
            "set-research-project": ["set_research"],
        }
        self.assertEqual({aid: action.tools for aid, action in actions.items()}, expected)

    def test_declared_tools_fail_closed_when_unsupported(self):
        from smartrim.game_client import TOOLS
        from smartrim.registry import is_read_only, load_policy

        allow = set(load_policy()["allow"])
        supported = {tool["name"] for tool in TOOLS}
        for action in load_reflex_actions():
            for name in action.tools:
                # Supported tools must be readable or explicitly allowed. Tools
                # outside the adapter catalog must not be policy-allowed, because
                # the adapter rejects them before any game call.
                if name in supported:
                    self.assertTrue(name in allow or is_read_only(name),
                                    f"{action.id} declares supported tool {name}")
                else:
                    self.assertNotIn(name, allow,
                                     f"{action.id} declares unsupported tool {name}")


class TestAlertPreconditionWiring(unittest.TestCase):
    """Preconditions must see the alert that triggered the action."""

    def test_monitor_derived_alert_reaches_preconditions(self):
        from smartrim.reflex_actor import _with_alert

        alert = {"type": "warning", "category": "food_low",
                 "message": "Food stock low (13 units)"}
        game_state = {"alerts": [], "colonists": []}
        self.assertFalse(has_food_alert(game_state))
        self.assertTrue(has_food_alert(_with_alert(game_state, alert)))

    def test_with_alert_keeps_existing_alerts(self):
        from smartrim.reflex_actor import _with_alert

        raid = {"label": "Raid incoming!"}
        state = {"alerts": [raid], "colonists": [{"name": "A"}]}
        merged = _with_alert(state, {"message": "Food stock low"})
        self.assertEqual(merged["alerts"][0], raid)
        self.assertEqual(len(merged["alerts"]), 2)
        self.assertEqual(merged["colonists"], state["colonists"])

    def test_with_alert_tolerates_non_dict_state(self):
        from smartrim.reflex_actor import _with_alert

        self.assertEqual(_with_alert(None, {"message": "x"}), {"alerts": [{"message": "x"}]})


class TestRunRebind(unittest.TestCase):
    def test_rebind_run_points_audit_at_new_run(self):
        import smartrim.reflex_actor as ra

        orig = ra._actions_file
        ra._actions_file = lambda: os.path.join("runtime", "run-006-adv", "actions.jsonl")
        try:
            actor = ReflexActor(run_id="current-run")
            self.assertTrue(actor.actions_file.endswith(os.path.join("current-run", "actions.jsonl"))
                            or "run-" in actor.actions_file)
            path = actor.rebind_run("run-006-adv")
            self.assertEqual(actor.run_id, "run-006-adv")
            self.assertEqual(path, os.path.join("runtime", "run-006-adv", "actions.jsonl"))
            self.assertEqual(actor.actions_file, path)
        finally:
            ra._actions_file = orig


class TestAttemptCooldown(unittest.TestCase):
    """Idempotent actions must not repeat their say/audit every poll."""

    def setUp(self):
        import tempfile

        self.tmp = tempfile.mkdtemp()
        self.actions_file = os.path.join(self.tmp, "actions.jsonl")
        self.human_file = os.path.join(self.tmp, "human.json")
        self.lock_file = os.path.join(self.tmp, "reflex.lock")
        self.pause_file = os.path.join(self.tmp, "pause.json")
        self.env = _Env()
        self.env.set(REFLEX_KILL="0", REFLEX_DRY_RUN="0", REFLEX_PAUSE="0")

    def tearDown(self):
        self.env.restore()
        shutil.rmtree(self.tmp, ignore_errors=True)

    def _actor(self):
        return ReflexActor(run_id="run-x", actions_file=self.actions_file,
                           human_action_file=self.human_file, lock_file=self.lock_file,
                           pause_file=self.pause_file, counselor_mod=_FakeCounselor())

    def _cooking_actor(self, counselor):
        """An actor whose recipe runs are faked as no-ops.

        The default recipe runner talks to the live SmartRim mod: without this a
        test that fires a recipe-driven reflex builds things in the *real*
        colony (and a real campfire/shelves make the outcome timing-dependent).
        The fake recipes report a real execution so the cooldown - rather than
        the already-acted dedupe - is what suppresses the repeat.
        """
        return ReflexActor(run_id="run-x", actions_file=self.actions_file,
                           human_action_file=self.human_file, lock_file=self.lock_file,
                           pause_file=self.pause_file, counselor_mod=counselor,
                           recipe_runner=lambda rid: {
                               "ok": True, "executed": True,
                               "detail": f"{rid} applied"})

    def _record(self, alert_id, executed=False, precondition_result=True, seconds_ago=10,
                run_id="run-x"):
        stamp = (datetime.now() - timedelta(seconds=seconds_ago)).isoformat()
        with open(self.actions_file, "a", encoding="utf-8") as f:
            f.write(json.dumps({"timestamp": stamp, "run_id": run_id, "alert_id": alert_id,
                                "action": "ensure_food_supply",
                                "precondition_result": precondition_result,
                                "executed": executed}) + "\n")

    def test_cooldown_matches_volatile_counts(self):
        self._record("food_low|Food stock low (12 units)", executed=True)
        actor = self._actor()
        self.assertTrue(actor._in_cooldown("food_low|Food stock low (17 units)", "ensure_food_supply"))

    def test_cooldown_expires(self):
        self._record("food_low|Food stock low (12 units)", executed=True, seconds_ago=3600)
        actor = self._actor()
        self.assertFalse(actor._in_cooldown("food_low|Food stock low (17 units)", "ensure_food_supply"))

    def test_precondition_failures_do_not_start_a_cooldown(self):
        self._record("food_low|Food stock low (12 units)", precondition_result=False)
        actor = self._actor()
        self.assertFalse(actor._in_cooldown("food_low|Food stock low (17 units)", "ensure_food_supply"))

    def test_refusals_do_not_start_a_cooldown(self):
        self._record("food_low|Food stock low (12 units)", executed=False,
                     precondition_result=None)
        actor = self._actor()
        self.assertFalse(actor._in_cooldown("food_low|Food stock low (12 units)", "ensure_food_supply"))

    def test_cooldown_ignores_another_runs_attempt(self):
        """The ledger is one file per run, but run-002's rows demonstrably name
        run-003: a stale run must not mute this run's first action."""
        self._record("food_low|Food stock low (12 units)", executed=True, run_id="run-other")
        actor = self._actor()
        self.assertFalse(actor._in_cooldown("food_low|Food stock low (12 units)", "ensure_food_supply"))

    def test_an_unknown_precondition_fails_closed(self):
        """A typo in reflex.yaml used to drop the guard (all([]) is True) and
        fire the action with no precondition at all."""
        action = ReflexAction(aid="typo", action_type="ensure_stockpile",
                              dry_run=True, preconditions=["has_no_bedz"])
        actor = self._actor()
        self.assertFalse(actor._preconditions_pass(action, {"alerts": []}))

    def test_a_known_precondition_still_gates(self):
        action = ReflexAction(aid="fine", action_type="ensure_stockpile",
                              dry_run=True, preconditions=["has_no_stockpile"])
        actor = self._actor()
        self.assertTrue(actor._preconditions_pass(
            action, {"zones": [], "alerts": []}))
        self.assertFalse(actor._preconditions_pass(
            action, {"zones": [{"kind": "stockpile"}], "alerts": []}))

    def test_a_non_dict_alert_does_not_abort_the_pass(self):
        """has_unassigned_colonist was the one predicate without an isinstance
        guard; a stray non-dict alert raised out of evaluate() and skipped every
        remaining action for that poll."""
        action = ReflexAction(aid="idle", action_type="assign_beds",
                              dry_run=True,
                              preconditions=["has_unassigned_colonist"])
        actor = self._actor()
        self.assertFalse(actor._preconditions_pass(
            action, {"alerts": ["loose string", None], "colonists": []}))

    def test_cooldown_skips_repeat_say(self):
        counselor = _FakeCounselor()
        counselor.zone_list = [{"id": 1, "kind": "growing", "plant": "Plant_Rice"}]
        counselor.cooking_bill_added = False
        actor = self._cooking_actor(counselor)
        alerts = [{"type": "warning", "category": "food_low",
                   "message": "Food stock low (17 units)"}]
        game_state = {"colonists": [], "alerts": [], **_INFRA_PRESENT}
        first = actor.evaluate(alerts, {}, game_state)
        second = actor.evaluate(alerts, {}, game_state)
        self.assertNotEqual(first[0].get("skipped_reason"), "cooldown")
        self.assertIn(second[0].get("skipped_reason"), ("cooldown", "duplicate"))
        self.assertTrue(actor._in_cooldown(
            "food_low|Food stock low (17 units)", "ensure_food_supply"
        ))
        says = [c for c in counselor.calls if c[0] == "say"]
        self.assertEqual(len(says), 1, "the cooldown must suppress the repeat say")


class TestPreconditions(unittest.TestCase):
    COLONISTS: ClassVar[list[dict]] = [
        {"name": "A", "health": 100, "job": "Constructor", "downed": False, "topSkills": ["Shooting 8"]},
        {"name": "B", "health": 100, "job": "Constructor", "downed": False, "topSkills": ["Shooting 6"]},
        {"name": "C", "health": 100, "job": "Constructor", "downed": False, "topSkills": ["Shooting 7"]},
        {"name": "D", "health": 100, "job": "Constructor", "downed": False, "topSkills": ["Shooting 9"]},
        {"name": "E", "health": 100, "job": "Constructor", "downed": False, "topSkills": ["Shooting 10"]},
    ]

    def test_has_raid_alert(self):
        self.assertTrue(has_raid_alert({"alerts": [{"label": "Raid incoming", "category": "game_alert"}]}))
        self.assertTrue(has_raid_alert({"alerts": [{"message": "Enemy detected"}]}))
        self.assertFalse(has_raid_alert({"alerts": [{"label": "Fire!", "category": "game_alert"}]}))
        self.assertFalse(has_raid_alert({"alerts": []}))

    def test_has_food_alert(self):
        self.assertTrue(has_food_alert({"alerts": [{"label": "Food stock low (15 units)"}]}))
        self.assertTrue(has_food_alert({"alerts": [{"message": "Colonists are starving"}]}))
        self.assertTrue(has_food_alert({"alerts": [{"label": "Food shortage"}]}))
        self.assertFalse(has_food_alert({"alerts": [{"label": "Raid incoming"}]}))
        self.assertFalse(has_food_alert({"alerts": []}))

    def test_has_research_idle_alert(self):
        self.assertTrue(has_research_idle_alert({"alerts": [{"label": "Need research project"}]}))
        self.assertFalse(has_research_idle_alert({"alerts": [{"label": "Food stock low"}]}))
        self.assertFalse(has_research_idle_alert({"alerts": []}))

    def test_has_fire_alert(self):
        self.assertTrue(has_fire_alert({"alerts": [{"label": "Fire!"}]}))
        self.assertFalse(has_fire_alert({"alerts": [{"label": "Raid"}]}))
        self.assertFalse(has_fire_alert({"alerts": []}))

    def test_has_shooter_above_5(self):
        gs = {"colonists": list(self.COLONISTS)}
        self.assertTrue(has_shooter_above_5(gs))
        gs["colonists"] = [{"name": "A", "health": 100, "job": "Hunter", "downed": False,
                            "topSkills": ["Shooting 4"]}]
        self.assertFalse(has_shooter_above_5(gs))
        gs["colonists"] = list(self.COLONISTS)
        gs["colonists"][0]["downed"] = True
        self.assertFalse(has_shooter_above_5({"colonists": gs["colonists"][:1]}))
        gs["colonists"] = list(self.COLONISTS)
        gs["colonists"][0]["downed"] = False
        gs["colonists"][0]["job"] = "Sleeping"
        self.assertFalse(has_shooter_above_5({"colonists": gs["colonists"][:1]}))

    def test_none_drafted(self):
        self.assertTrue(none_drafted({"colonists": self.COLONISTS}))
        drafted = [dict(c) for c in self.COLONISTS]
        drafted[0]["drafted"] = True
        self.assertFalse(none_drafted({"colonists": drafted}))

    def test_has_unassigned_colonist(self):
        self.assertTrue(has_unassigned_colonist({"alerts": [{"category": "idle_colonist"}]}))
        self.assertTrue(has_unassigned_colonist({"colonists": [{"name": "A"}]}))
        self.assertFalse(has_unassigned_colonist({"colonists": [{"name": "A", "bed_id": "bed-1"}]}))
        self.assertFalse(has_unassigned_colonist({"colonists": [], "alerts": []}))

    def test_precondition_registry(self):
        self.assertEqual(set(PRECONDITIONS), {
            "has_raid_alert", "has_fire_alert", "has_unassigned_colonist",
            "has_shooter_above_5", "none_drafted",
            "has_wounded_colonist", "has_downed_colonist", "has_food_alert",
            "has_research_idle_alert", "has_unarmed_combatant",
            "has_no_beds", "has_no_walls", "has_no_stockpile", "has_no_power",
        })

    def test_infra_gap_preconditions(self):
        from smartrim.reflex_preconditions import (
            has_no_beds,
            has_no_power,
            has_no_stockpile,
            has_no_walls,
        )

        empty = {}
        self.assertTrue(has_no_beds(empty))
        self.assertTrue(has_no_walls(empty))
        self.assertTrue(has_no_stockpile(empty))
        self.assertTrue(has_no_power(empty))
        full = {
            "beds": [{"id": 1}],
            "walls": [{"id": 2}],
            "zones": [{"kind": "stockpile", "id": 3}],
            "power": {"grids": [{"id": 4}]},
        }
        self.assertFalse(has_no_beds(full))
        self.assertFalse(has_no_walls(full))
        self.assertFalse(has_no_stockpile(full))
        self.assertFalse(has_no_power(full))

    def test_infra_gap_preconditions_read_the_real_payload_shapes(self):
        """The reflexes and survey_._power must agree on one payload shape."""
        from smartrim.reflex_preconditions import (
            has_no_beds,
            has_no_power,
            has_no_walls,
        )

        live_power = {"loaded": True, "nets": [{"id": 1, "gainWatts": 720}]}
        self.assertFalse(has_no_power({"power": live_power}))
        # A colony with a bed and a wall is not a "no beds"/"no walls" colony,
        # whatever shape the buildings list arrives in.
        built = {
            "beds": [{"label": "double bed", "defName": "DoubleBed"}],
            "walls": [{"label": "wall", "defName": "Wall"}],
        }
        self.assertFalse(has_no_beds(built))
        self.assertFalse(has_no_walls(built))

    def test_a_failed_read_is_not_a_gap(self):
        """Main menu, loading screen, frozen game: the tools answer
        "No colony is currently loaded", which is not "no beds on the map"."""
        from smartrim.reflex_preconditions import (
            has_no_beds,
            has_no_power,
            has_no_stockpile,
            has_no_walls,
        )

        main_menu = {
            "beds": [], "walls": [], "zones": [],
            "power": {"ok": False, "message": "No colony is currently loaded."},
            "sections_ok": {"beds": False, "walls": False,
                            "zones": False, "power": False},
        }
        self.assertFalse(has_no_beds(main_menu))
        self.assertFalse(has_no_walls(main_menu))
        self.assertFalse(has_no_stockpile(main_menu))
        self.assertFalse(has_no_power(main_menu))
        # Without the readability signal (a hand-built state) the old
        # behaviour stands: an empty section is a gap.
        empty = {}
        self.assertTrue(has_no_beds(empty))
        self.assertTrue(has_no_power(empty))

    def test_has_downed_colonist(self):
        self.assertTrue(has_downed_colonist({"colonists": [{"downed": True}]}))
        self.assertFalse(has_downed_colonist({"colonists": [{"downed": False}]}))

    def test_has_wounded_colonist(self):
        self.assertTrue(has_wounded_colonist({"colonists": [{"health": 80}]}))
        self.assertFalse(has_wounded_colonist({"colonists": [{"health": 100}]}))
        self.assertFalse(has_wounded_colonist({"colonists": [{"health": 50, "downed": True}]}))


class TestReflexActor(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp()
        self.actions_file = os.path.join(self.tmp, "actions.jsonl")
        self.human_file = os.path.join(self.tmp, "last_human_action.json")
        self.lock_file = os.path.join(self.tmp, "reflex.lock")
        self.pause_file = os.path.join(self.tmp, "reflex_pause.json")
        self.env = _Env()
        self.env.set(RUN_ID="test-run", REFLEX_KILL="1", REFLEX_DRY_RUN="1", REFLEX_PAUSE="0")
        self.actor = ReflexActor(run_id="test-run", actions_file=self.actions_file,
                                 human_action_file=self.human_file, lock_file=self.lock_file,
                                 pause_file=self.pause_file)

    def tearDown(self):
        self.env.restore()
        shutil.rmtree(self.tmp, ignore_errors=True)

    def _read_actions(self):
        if not os.path.exists(self.actions_file):
            return []
        return [json.loads(line) for line in open(self.actions_file, encoding="utf-8") if line.strip()]

    def test_dry_run_writes_audit_and_no_game_calls(self):
        self.env.set(REFLEX_KILL="0", REFLEX_DRY_RUN="1", REFLEX_PAUSE="0")
        counselor = _FakeCounselor()
        actor = ReflexActor(run_id="test-run", actions_file=self.actions_file,
                            human_action_file=self.human_file, lock_file=self.lock_file,
                            pause_file=self.pause_file, counselor_mod=counselor)
        gs = {
            "colonists": [{"name": f"C{i}", "health": 100, "job": "Hunter", "downed": False, "topSkills": ["Shooting 8"]} for i in range(6)],
            "alerts": [{"label": "Raid incoming!", "category": "game_alert", "message": "Raid incoming!"}],
            **_INFRA_PRESENT,
        }
        results = actor.evaluate(gs["alerts"], {}, gs, current_day="10th of Septober, 5500")
        self.assertEqual(len(results), 1)
        r = results[0]
        self.assertIsNone(r["skipped_reason"])
        self.assertTrue(r["precondition_result"])
        self.assertTrue(r["dry_run"])
        self.assertFalse(r["executed"])
        # Dry-run performs no game *writes*; it may still say the intent so the
        # player sees what the sidecar would do (read-only chat).
        writes = [c for c in counselor.calls if c[0] != "say"]
        self.assertEqual(writes, [])
        self.assertTrue(any(c[0] == "say" for c in counselor.calls))
        recs = self._read_actions()
        self.assertEqual(len(recs), 1)
        self.assertEqual(recs[0]["action"], "draft_and_focus_fire")
        self.assertEqual(recs[0]["executed"], False)
        self.assertEqual(recs[0]["dry_run"], True)
        self.assertIsNone(recs[0]["outcome_status"])
        self.assertEqual(recs[0]["run_id"], "test-run")
        self.assertEqual(recs[0]["alert_id"], "game_alert|Raid incoming!")

    def test_kill_switch_disables_all(self):
        self.env.set(REFLEX_KILL="1")
        counselor = _FakeCounselor()
        actor = ReflexActor(run_id="test-run", actions_file=self.actions_file,
                            human_action_file=self.human_file, lock_file=self.lock_file,
                            pause_file=self.pause_file, counselor_mod=counselor)
        gs = {
            "colonists": [{"name": f"C{i}", "health": 100, "job": "Hunter", "downed": False, "topSkills": ["Shooting 8"]} for i in range(6)],
            "alerts": [{"label": "Raid incoming!", "category": "game_alert"}],
            **_INFRA_PRESENT,
        }
        results = actor.evaluate(gs["alerts"], {}, gs)
        self.assertEqual(len(results), 1)
        self.assertEqual(results[0]["skipped_reason"], "kill_switch")
        self.assertEqual(counselor.calls, [])
        # Nothing executed, but the refusal itself is on the record — that is
        # what a reviewer of the safety model needs to see.
        rows = self._read_actions()
        self.assertEqual([r["skipped_reason"] for r in rows], ["kill_switch"])
        self.assertTrue(all(r["executed"] is False for r in rows))
        # ...once, not once per poll.
        actor.evaluate(gs["alerts"], {}, gs)
        self.assertEqual(len(self._read_actions()), 1)

    def test_live_mode_executes_draft_through_real_dispatcher(self):
        from unittest import mock

        from smartrim import config, counselor, game_client, registry

        self.env.set(REFLEX_KILL="0", REFLEX_DRY_RUN="0", REFLEX_PAUSE="0")
        tools = [
            {"name": "say", "inputSchema": {"type": "object", "properties": {
                "text": {"type": "string"}}}},
            {"name": "draft", "inputSchema": {"type": "object", "properties": {
                "action": {"type": "string"}, "ids": {"type": "string"}}}},
            {"name": "order_pawn", "inputSchema": {"type": "object", "properties": {}}},
        ]
        reg = registry.CapabilityRegistry(
            tools=tools, policy={"allow": ["say", "draft", "order_pawn"], "forbid": []}
        )
        raw_calls = []

        def raw_call(_self, name, arguments=None):
            raw_calls.append((name, arguments or {}))
            return {"ok": True}

        actor = ReflexActor(run_id="test-run", actions_file=self.actions_file,
                            human_action_file=self.human_file, lock_file=self.lock_file,
                            pause_file=self.pause_file, counselor_mod=counselor)
        gs = {
            "colonists": [{"id": f"Human{i}", "name": f"C{i}", "health": 100,
                           "job": "Hunter", "downed": False, "topSkills": ["Shooting 8"]}
                          for i in range(6)],
            "alerts": [{"label": "Raid incoming!", "category": "game_alert"}],
            **_INFRA_PRESENT,
        }
        with mock.patch.object(registry, "_DEFAULT", reg), \
                mock.patch.object(game_client.SmartRimClient, "_call_tool_raw", raw_call):
            results = actor.evaluate(gs["alerts"], {}, gs)

        self.assertEqual(len(results), 1)
        self.assertTrue(results[0]["executed"])
        self.assertFalse(results[0]["dry_run"])
        self.assertEqual([name for name, _args in raw_calls], ["say", "draft"])
        draft_args = raw_calls[1][1]
        self.assertEqual(draft_args["action"], "draft")
        self.assertEqual(set(draft_args["ids"].split(",")), {f"Human{i}" for i in range(6)})

        correlation_id = results[0]["correlation_id"]
        central_path = config.actions_file()
        self.assertIsNotNone(central_path)
        with open(central_path, encoding="utf-8") as handle:
            central = [json.loads(line) for line in handle if line.strip()]
        self.assertEqual([(row["tool"], row["actor"]) for row in central],
                         [("say", "reflex"), ("draft", "reflex")])
        self.assertTrue(all(row["correlation_id"] == correlation_id for row in central))
        recs = self._read_actions()
        self.assertEqual(len(recs), 1)
        self.assertTrue(recs[0]["executed"])
        self.assertFalse(recs[0]["dry_run"])

    def _live_actor(self, counselor):
        return ReflexActor(run_id="test-run", actions_file=self.actions_file,
                           human_action_file=self.human_file, lock_file=self.lock_file,
                           pause_file=self.pause_file, counselor_mod=counselor)

    def test_policy_forbidden_tool_skips_action(self):
        from smartrim import registry

        registry._set_default(registry.CapabilityRegistry(policy={"forbid": ["designate"]}))
        try:
            self.env.set(REFLEX_KILL="0", REFLEX_DRY_RUN="0", REFLEX_PAUSE="0")
            counselor = _FakeCounselor()
            actor = self._live_actor(counselor)
            gs = {"colonists": [], **_INFRA_PRESENT,
                  "alerts": [{"label": "Food stock low (5 units)",
                              "category": "food_low", "message": "Food stock low"}]}
            results = [r for r in actor.evaluate(gs["alerts"], {}, gs)
                       if r["action_id"] == "ensure-food-supply"]
            self.assertEqual(len(results), 1)
            self.assertEqual(results[0]["skipped_reason"], "policy_forbidden")
            self.assertIn("designate", results[0]["reason"])
            self.assertEqual(counselor.calls, [])
            recs = self._read_actions()
            self.assertEqual(recs[-1]["skipped_reason"], "policy_forbidden")
            self.assertFalse(recs[-1]["executed"])
        finally:
            registry._set_default(None)

    def test_policy_dry_run_demotes_live_action(self):
        from smartrim import registry

        # No allow list: every write tool is dry-run by policy.
        registry._set_default(registry.CapabilityRegistry(policy={"allow": []}))
        try:
            self.env.set(REFLEX_KILL="0", REFLEX_DRY_RUN="0", REFLEX_PAUSE="0")
            counselor = _FakeCounselor()
            actor = self._live_actor(counselor)
            gs = {"colonists": []}  # no beds -> ensure-beds matches, dry_run false
            results = [r for r in actor.evaluate([], {}, gs)
                       if r["action_id"] == "ensure-beds"]
            self.assertEqual(len(results), 1)
            self.assertTrue(results[0]["dry_run"])
            self.assertFalse(results[0]["executed"])
            self.assertNotIn("build", [c[0] for c in counselor.calls])
        finally:
            registry._set_default(None)

    def test_actions_execute_when_env_is_live(self):
        # The operator asked for an autonomous run: the whitelist must not be
        # dry-run any more, so a live env actually attempts the action.
        self.env.set(REFLEX_KILL="0", REFLEX_DRY_RUN="0", REFLEX_PAUSE="0")
        counselor = _FakeCounselor()
        actor = self._live_actor(counselor)
        gs = {"colonists": [], **_INFRA_PRESENT,
              "alerts": [{"label": "Fire!", "category": "game_alert",
                          "message": "A fire has broken out"}]}
        results = [r for r in actor.evaluate(gs["alerts"], {}, gs)
                   if r["action_id"] == "designate-firefighting"]
        self.assertEqual(len(results), 1)
        self.assertFalse(results[0]["dry_run"])
        # The intent is said to the player either way; the executor still
        # refuses a blind fire designation, so nothing is written to the map.
        self.assertEqual([c[0] for c in counselor.calls], ["say"])
        rows = self._read_actions()
        self.assertFalse(rows[-1]["dry_run"])
        self.assertFalse(rows[-1]["executed"])

    def test_human_action_window_defers(self):
        self.env.set(REFLEX_KILL="0", REFLEX_DRY_RUN="0", REFLEX_PAUSE="0")
        _write(self.human_file, {"action": "build", "timestamp": datetime.now().isoformat()})
        counselor = _FakeCounselor()
        actor = ReflexActor(run_id="test-run", actions_file=self.actions_file,
                            human_action_file=self.human_file, lock_file=self.lock_file,
                            pause_file=self.pause_file, counselor_mod=counselor)
        gs = {
            "colonists": [{"name": f"C{i}", "health": 100, "job": "Hunter", "downed": False, "topSkills": ["Shooting 8"]} for i in range(6)],
            "alerts": [{"label": "Raid incoming!", "category": "game_alert"}],
            **_INFRA_PRESENT,
        }
        results = actor.evaluate(gs["alerts"], {}, gs)
        self.assertEqual(results[0]["skipped_reason"], "human_window")
        self.assertEqual(counselor.calls, [])
        # The deferral is audited once (the human's action is the reason the
        # sidecar stood down), and no execution is recorded.
        rows = self._read_actions()
        self.assertEqual([r["skipped_reason"] for r in rows], ["human_window"])
        self.assertTrue(all(r["executed"] is False for r in rows))

    def test_human_action_window_expired_after_60s(self):
        self.env.set(REFLEX_KILL="0", REFLEX_DRY_RUN="0", REFLEX_PAUSE="0")
        old = (datetime.now() - timedelta(seconds=120)).isoformat()
        _write(self.human_file, {"action": "build", "timestamp": old})
        counselor = _FakeCounselor()
        actor = ReflexActor(run_id="test-run", actions_file=self.actions_file,
                            human_action_file=self.human_file, lock_file=self.lock_file,
                            pause_file=self.pause_file, counselor_mod=counselor)
        gs = {
            "colonists": [{"name": f"C{i}", "health": 100, "job": "Hunter", "downed": False, "topSkills": ["Shooting 8"]} for i in range(6)],
            "alerts": [{"label": "Raid incoming!", "category": "game_alert"}],
            **_INFRA_PRESENT,
        }
        results = actor.evaluate(gs["alerts"], {}, gs)
        self.assertIsNone(results[0]["skipped_reason"])
        self.assertTrue(results[0]["precondition_result"])
        self.assertEqual(counselor.calls[0][0], "say")

    def test_pause_active_for_one_day(self):
        self.env.set(REFLEX_KILL="0", REFLEX_DRY_RUN="0", REFLEX_PAUSE="1")
        day = "10th of Septober, 5500"
        _write(self.pause_file, {"day": day, "set_at": "2026-01-01T00:00:00"})
        counselor = _FakeCounselor()
        actor = ReflexActor(run_id="test-run", actions_file=self.actions_file,
                            human_action_file=self.human_file, lock_file=self.lock_file,
                            pause_file=self.pause_file, counselor_mod=counselor)
        gs = {
            "colonists": [{"name": f"C{i}", "health": 100, "job": "Hunter", "downed": False, "topSkills": ["Shooting 8"]} for i in range(6)],
            "alerts": [{"label": "Raid incoming!", "category": "game_alert"}],
            **_INFRA_PRESENT,
        }
        results = actor.evaluate(gs["alerts"], {}, gs, current_day=day)
        self.assertEqual(results[0]["skipped_reason"], "paused")

    def test_pause_cleared_on_day_roll(self):
        self.env.set(REFLEX_KILL="0", REFLEX_DRY_RUN="0", REFLEX_PAUSE="1")
        _write(self.pause_file, {"day": "9th of Septober, 5500", "set_at": "2026-01-01T00:00:00"})
        counselor = _FakeCounselor()
        actor = ReflexActor(run_id="test-run", actions_file=self.actions_file,
                            human_action_file=self.human_file, lock_file=self.lock_file,
                            pause_file=self.pause_file, counselor_mod=counselor)
        gs = {
            "colonists": [{"name": f"C{i}", "health": 100, "job": "Hunter", "downed": False, "topSkills": ["Shooting 8"]} for i in range(6)],
            "alerts": [{"label": "Raid incoming!", "category": "game_alert"}],
            **_INFRA_PRESENT,
        }
        results = actor.evaluate(gs["alerts"], {}, gs, current_day="10th of Septober, 5500")
        self.assertFalse(os.path.exists(self.pause_file))  # cleared by day roll
        self.assertIsNone(results[0]["skipped_reason"])
        self.assertTrue(results[0]["precondition_result"])

    def test_lock_held_by_another_process_defers(self):
        from smartrim.file_lock import FileLock

        self.env.set(REFLEX_KILL="0", REFLEX_DRY_RUN="0", REFLEX_PAUSE="0")
        held = FileLock(self.lock_file)
        self.assertTrue(held.acquire())
        try:
            counselor = _FakeCounselor()
            actor = ReflexActor(run_id="test-run", actions_file=self.actions_file,
                                human_action_file=self.human_file, lock_file=self.lock_file,
                                pause_file=self.pause_file, counselor_mod=counselor)
            gs = {
                "colonists": [{"name": f"C{i}", "health": 100, "job": "Hunter", "downed": False, "topSkills": ["Shooting 8"]} for i in range(6)],
                "alerts": [{"label": "Raid incoming!", "category": "game_alert"}],
            }
            results = actor.evaluate(gs["alerts"], {}, gs)
            self.assertEqual(results[0]["skipped_reason"], "lock_held")
            self.assertEqual(counselor.calls, [])
        finally:
            held.release()

    def test_dedup_skips_repeat_alert(self):
        self.env.set(REFLEX_KILL="0", REFLEX_DRY_RUN="0", REFLEX_PAUSE="0")
        counselor = _FakeCounselor()
        actor = ReflexActor(run_id="test-run", actions_file=self.actions_file,
                            human_action_file=self.human_file, lock_file=self.lock_file,
                            pause_file=self.pause_file, counselor_mod=counselor)
        gs = {
            "colonists": [{"name": f"C{i}", "health": 100, "job": "Hunter", "downed": False, "topSkills": ["Shooting 8"]} for i in range(6)],
            "alerts": [{"label": "Raid incoming!", "category": "game_alert"}],
            **_INFRA_PRESENT,
        }
        actor.evaluate(gs["alerts"], {}, gs)
        actor.evaluate(gs["alerts"], {}, gs)  # same poll situation again
        executed_rows = [r for r in self._read_actions() if r["executed"]]
        self.assertEqual(len(executed_rows), 1)  # no duplicate action record
        self.assertEqual(counselor.calls[0][0], "say")  # say only once

    def test_resolved_incident_can_fire_again_with_same_alert_id(self):
        self.env.set(REFLEX_KILL="0", REFLEX_DRY_RUN="0", REFLEX_PAUSE="0")
        counselor = _FakeCounselor()
        actor = ReflexActor(run_id="test-run", actions_file=self.actions_file,
                            human_action_file=self.human_file, lock_file=self.lock_file,
                            pause_file=self.pause_file, counselor_mod=counselor)
        gs = {
            "colonists": [{"name": f"C{i}", "health": 100, "job": "Hunter", "downed": False, "topSkills": ["Shooting 8"]} for i in range(6)],
            "alerts": [{"id": "raid-1", "label": "Raid incoming!", "category": "game_alert"}],
            **_INFRA_PRESENT,
        }
        actor.evaluate(gs["alerts"], {}, gs)
        actor.evaluate(gs["alerts"], {}, gs)
        actor.evaluate([], {}, gs)  # incident disappears and is marked resolved
        actor.evaluate(gs["alerts"], {}, gs)  # same id, new incident
        executed_rows = [r for r in self._read_actions() if r.get("executed")]
        self.assertEqual(len(executed_rows), 2)
        self.assertTrue(any(r.get("incident_resolved") for r in self._read_actions()))

    def test_failed_attempt_does_not_block_retry(self):
        self.env.set(REFLEX_KILL="0", REFLEX_DRY_RUN="0", REFLEX_PAUSE="0")
        counselor = _FakeCounselor()
        actor = ReflexActor(run_id="test-run", actions_file=self.actions_file,
                            human_action_file=self.human_file, lock_file=self.lock_file,
                            pause_file=self.pause_file, counselor_mod=counselor)
        gs = {
            "colonists": [{"id": f"Human{i}", "name": f"C{i}", "health": 100, "job": "Hunter",
                           "downed": False, "topSkills": ["Shooting 8"]} for i in range(6)],
            "alerts": [{"label": "Raid incoming!", "category": "game_alert"}],
        }
        # A failed attempt recorded earlier must not suppress this one.
        with open(self.actions_file, "a") as f:
            f.write(json.dumps({"run_id": "test-run", "alert_id": "game_alert|Raid incoming!",
                                "action": "draft_and_focus_fire", "executed": False}) + "\n")
        results = actor.evaluate(gs["alerts"], {}, gs)
        self.assertTrue(results[0]["executed"])

    def test_exec_rescue_downed_orders_rescue(self):
        counselor = _FakeCounselor()
        actor = ReflexActor(run_id="test-run", actions_file=self.actions_file,
                            human_action_file=self.human_file, lock_file=self.lock_file,
                            pause_file=self.pause_file, counselor_mod=counselor)
        gs = {"colonists": [
            {"id": "A", "name": "Able", "downed": False, "job": "Hauling"},
            {"id": "B", "name": "Hurt", "downed": True, "job": "Lying down"},
        ]}
        self.assertTrue(actor._exec_rescue_downed(gs))
        self.assertEqual(counselor.calls[-1][:2], ("order", "A"))
        self.assertEqual(counselor.calls[-1][2], "B")
        self.assertEqual(counselor.calls[-1][3], "Rescue")

    def test_exec_ensure_stockpile_also_builds_the_freezer(self):
        # Storage and the freezer are one reflex: the room goes up on the first
        # pass, and the cooler is placed on a later turn once the walls stand.
        counselor = _FakeCounselor()
        counselor.cooler_result = (True, "cooler placed at (7,4)")
        ran = []

        def runner(recipe_id):
            ran.append(recipe_id)
            return {"ok": True, "executed": True, "detail": f"{recipe_id} done"}

        actor = ReflexActor(run_id="test-run", actions_file=self.actions_file,
                            human_action_file=self.human_file, lock_file=self.lock_file,
                            pause_file=self.pause_file, counselor_mod=counselor,
                            recipe_runner=runner)
        self.assertTrue(actor._exec_ensure_stockpile({}))
        self.assertEqual(ran, ["ensure-stockpile", "ensure-freezer"])
        self.assertIn(("place_freezer_cooler", "freezer"), counselor.calls)

    def test_exec_ensure_stockpile_reports_a_deferred_freezer_quietly(self):
        # "not possible yet" (no cooler research, no power net) is a deferral,
        # not a failure: it must not turn the storage action into an error.
        counselor = _FakeCounselor()
        counselor.cooler_result = (False, "no freezer zone to cool")
        ran = []

        def runner(recipe_id):
            ran.append(recipe_id)
            if recipe_id == "ensure-freezer":
                return {"ok": False, "executed": False,
                        "detail": "freezer not possible yet (needs the cooler and a power net)"}
            return {"ok": True, "executed": True, "detail": "stockpile room built"}

        actor = ReflexActor(run_id="test-run", actions_file=self.actions_file,
                            human_action_file=self.human_file, lock_file=self.lock_file,
                            pause_file=self.pause_file, counselor_mod=counselor,
                            recipe_runner=runner)
        self.assertTrue(actor._exec_ensure_stockpile({}))
        self.assertIsNone(actor.last_error)

    def test_exec_ensure_food_supply_starts_farm_and_cook_bill(self):
        counselor = _FakeCounselor()
        counselor.zone_list = [
            {"id": 1, "kind": "growing", "plant": "Plant_Cotton"},
        ]
        ran = []

        def runner(recipe_id):
            ran.append(recipe_id)
            return {"ok": True, "executed": True, "detail": "bill added"}

        actor = ReflexActor(run_id="test-run", actions_file=self.actions_file,
                            human_action_file=self.human_file, lock_file=self.lock_file,
                            pause_file=self.pause_file, counselor_mod=counselor,
                            recipe_runner=runner)
        self.assertTrue(actor._exec_ensure_food_supply({"colonists": []}))
        names = [call[0] for call in counselor.calls]
        self.assertEqual(names, ["zones", "start_food_zone", "place_freezer_cooler"])
        self.assertEqual(ran, ["ensure-cooking-bill", "ensure-freezer"])

    def test_exec_ensure_food_supply_skips_farm_when_food_crop_exists(self):
        counselor = _FakeCounselor()
        counselor.zone_list = [
            {"id": 1, "kind": "growing", "plant": "Plant_Rice"},
        ]
        ran = []

        def runner(recipe_id):
            ran.append(recipe_id)
            return {"ok": False, "executed": False, "detail": "meal bill already present"}

        actor = ReflexActor(run_id="test-run", actions_file=self.actions_file,
                            human_action_file=self.human_file, lock_file=self.lock_file,
                            pause_file=self.pause_file, counselor_mod=counselor,
                            recipe_runner=runner)
        self.assertFalse(actor._exec_ensure_food_supply({"colonists": []}))
        names = [call[0] for call in counselor.calls]
        self.assertNotIn("start_food_zone", names)
        self.assertEqual(ran, ["ensure-cooking-bill", "ensure-freezer"])

    def test_exec_prioritize_treatment_picks_best_medic(self):
        counselor = _FakeCounselor()
        actor = ReflexActor(run_id="test-run", actions_file=self.actions_file,
                            human_action_file=self.human_file, lock_file=self.lock_file,
                            pause_file=self.pause_file, counselor_mod=counselor)
        gs = {"colonists": [
            {"id": "A", "name": "Medic", "downed": False, "health": 100,
             "topSkills": ["Medicine 9"]},
            {"id": "B", "name": "Patient", "downed": False, "health": 70,
             "topSkills": ["Medicine 2"]},
        ]}
        self.assertTrue(actor._exec_prioritize_treatment(gs))
        self.assertEqual(counselor.calls[-1], ("set_priority", "Medic", "Doctor", 1))

    def test_precondition_failure_audited_no_call(self):
        self.env.set(REFLEX_KILL="0", REFLEX_DRY_RUN="0", REFLEX_PAUSE="0")
        counselor = _FakeCounselor()
        actor = ReflexActor(run_id="test-run", actions_file=self.actions_file,
                            human_action_file=self.human_file, lock_file=self.lock_file,
                            pause_file=self.pause_file, counselor_mod=counselor)
        gs = {
            "colonists": [{"name": "A", "health": 100, "job": "Hunter", "downed": False}],  # < 5 shooters
            "alerts": [{"label": "Raid incoming!", "category": "game_alert"}],
            **_INFRA_PRESENT,
        }
        results = actor.evaluate(gs["alerts"], {}, gs)
        self.assertEqual(results[0]["skipped_reason"], "preconditions")
        self.assertFalse(results[0]["precondition_result"])
        self.assertEqual(counselor.calls, [])
        recs = self._read_actions()
        self.assertEqual(len(recs), 1)
        self.assertEqual(recs[0]["precondition_result"], False)
        self.assertEqual(recs[0]["executed"], False)

    def test_exec_assign_beds_pairs_free_beds_with_unassigned_colonists(self):
        # The alert used to be answered with "assignment is manual": the sidecar
        # read no bed owner. assign_building's own candidate list is that mapping.
        counselor = _FakeCounselor()
        counselor.bed_pairs = [({"id": "Human153", "name": "Hicklin"}, "Bed47228")]
        actor = ReflexActor(run_id="test-run", actions_file=self.actions_file,
                            human_action_file=self.human_file, lock_file=self.lock_file,
                            pause_file=self.pause_file, counselor_mod=counselor)
        self.assertTrue(actor._exec_assign_beds({}))
        self.assertIn(("assign_bed", "Bed47228", "Human153"), counselor.calls)

    def test_exec_assign_beds_reports_when_nothing_can_be_paired(self):
        counselor = _FakeCounselor()
        counselor.bed_pairs = []
        actor = ReflexActor(run_id="test-run", actions_file=self.actions_file,
                            human_action_file=self.human_file, lock_file=self.lock_file,
                            pause_file=self.pause_file, counselor_mod=counselor)
        self.assertFalse(actor._exec_assign_beds({}))
        self.assertIn("no free bed", actor.last_error)

    def test_exec_assign_beds_reports_when_the_game_refuses(self):
        counselor = _FakeCounselor()
        counselor.bed_pairs = [({"id": "Human153", "name": "Hicklin"}, "Bed47228")]
        counselor.assign_bed_result = False
        actor = ReflexActor(run_id="test-run", actions_file=self.actions_file,
                            human_action_file=self.human_file, lock_file=self.lock_file,
                            pause_file=self.pause_file, counselor_mod=counselor)
        self.assertFalse(actor._exec_assign_beds({}))
        self.assertIn("refused", actor.last_error)

    def test_exec_equip_weapon_arms_every_unarmed_fighter(self):
        # One colonist used to be armed and two left bare-handed, while the
        # "Combatant unarmed" alert stayed up.
        counselor = _FakeCounselor()
        counselor.weapons = [{"id": "W1", "def": "Gun_Revolver"},
                              {"id": "W2", "def": "Gun_Pistol"}]
        counselor.pawn_weapons = {"A": None, "B": None}
        actor = ReflexActor(run_id="test-run", actions_file=self.actions_file,
                            human_action_file=self.human_file, lock_file=self.lock_file,
                            pause_file=self.pause_file, counselor_mod=counselor)
        gs = {"colonists": [{"id": "A", "name": "A"}, {"id": "B", "name": "B"}]}
        self.assertTrue(actor._exec_equip_weapon(gs))
        armed = [c for c in counselor.calls if c[0] == "equip_weapon"]
        self.assertEqual(armed, [("equip_weapon", "A", "W1"), ("equip_weapon", "B", "W2")])

    def test_close_action_outcomes_reuses_close_advice(self):
        _write(self.actions_file,
               json.dumps({"run_id": "test-run", "executed": True, "alert_id": "game_alert|Low food alert",
                           "action": "draft_and_focus_fire", "outcome_status": None}) + "\n" +
               json.dumps({"run_id": "test-run", "executed": True, "alert_id": "game_alert|Raid incoming",
                           "action": "draft_and_focus_fire", "outcome_status": None}) + "\n")
        summary = {"food_days": 6.0, "medicine_count": 10, "min_mood": 50, "alerts": []}
        changed = close_action_outcomes(summary, run_id="test-run", actions_file=self.actions_file)
        self.assertTrue(changed)
        recs = self._read_actions()
        food_rec = next(r for r in recs if "food" in r.get("alert_id", ""))
        raid_rec = next(r for r in recs if "Raid" in r.get("alert_id", ""))
        self.assertEqual(food_rec["outcome_status"], "helped")  # food days >= 5 via _close_advice
        self.assertEqual(raid_rec["outcome_status"], "expired")  # no active threat -> expired
        self.assertIsNotNone(food_rec["outcome_check_at"])


class TestEnsureFoodSupply(unittest.TestCase):
    """P2-A: the food reflex must prove itself end-to-end or say exactly why not."""

    def setUp(self):
        import tempfile

        self.tmp = tempfile.mkdtemp()
        self.actions_file = os.path.join(self.tmp, "actions.jsonl")
        self.human_file = os.path.join(self.tmp, "human.json")
        self.lock_file = os.path.join(self.tmp, "reflex.lock")
        self.pause_file = os.path.join(self.tmp, "pause.json")
        self.env = _Env()
        self.env.set(REFLEX_KILL="0", REFLEX_DRY_RUN="0", REFLEX_PAUSE="0")
        self.ran = []
        self.cooking_run = {"ok": True, "executed": True, "detail": "bill added"}
        # The freezer gates itself on the cooler research and a power net, so a
        # colony without those gets this deferral, not a failure.
        self.freezer_run = {"ok": False, "executed": False,
                            "detail": "freezer not possible yet (needs the cooler and a power net)"}

    def tearDown(self):
        self.env.restore()
        shutil.rmtree(self.tmp, ignore_errors=True)

    def _runner(self, recipe_id):
        self.ran.append(recipe_id)
        if recipe_id == "ensure-freezer":
            return dict(self.freezer_run)
        return dict(self.cooking_run)

    def _actor(self, counselor):
        return ReflexActor(run_id="run-food", actions_file=self.actions_file,
                           human_action_file=self.human_file, lock_file=self.lock_file,
                           pause_file=self.pause_file, counselor_mod=counselor,
                           recipe_runner=self._runner)

    def _run_food(self, counselor):
        alerts = [{"type": "warning", "category": "food_low",
                   "message": "Food stock low (13 units)"}]
        game_state = {"alerts": [{"label": "Food stock low (13 units)"}], "colonists": [],
                      **_INFRA_PRESENT}
        return self._actor(counselor).evaluate(alerts, {}, game_state)

    def _audit(self):
        with open(self.actions_file, encoding="utf-8") as fh:
            return [json.loads(line) for line in fh if line.strip()]

    FOOD_ZONE: ClassVar[list[dict]] = [{"id": 7, "kind": "growing", "plant": "Plant_Rice"}]

    def test_existing_zone_and_bill_executes_true(self):
        counselor = _FakeCounselor()
        counselor.zone_list = list(self.FOOD_ZONE)
        self.cooking_run = {"ok": True, "executed": True,
                            "detail": "cook-simple-meal bill added to Stove_Fueled (id 3)"}
        results = self._run_food(counselor)
        self.assertTrue(results[0]["executed"])
        self.assertNotIn("reason", self._audit()[-1])

    def test_existing_zone_bill_already_present_records_reason(self):
        counselor = _FakeCounselor()
        counselor.zone_list = list(self.FOOD_ZONE)
        self.cooking_run = {"ok": False, "executed": False,
                            "detail": "meal bill already present"}
        results = self._run_food(counselor)
        self.assertFalse(results[0]["executed"])
        record = self._audit()[-1]
        self.assertEqual(record["reason"], "food growing zone already present; meal bill already present")

    def test_missing_zone_is_created_and_executes_true(self):
        counselor = _FakeCounselor()
        counselor.start_food_zone_result = (True, "growing zone created")
        self.cooking_run = {"ok": True, "executed": True,
                            "detail": "cook-simple-meal bill added"}
        results = self._run_food(counselor)
        self.assertTrue(results[0]["executed"])
        self.assertIn(("start_food_zone",), counselor.calls)
        self.assertNotIn("reason", self._audit()[-1])

    def test_no_stove_or_campfire_records_reason(self):
        counselor = _FakeCounselor()
        counselor.zone_list = list(self.FOOD_ZONE)
        self.cooking_run = {"ok": False, "executed": False,
                            "detail": "no campfire or stove found"}
        results = self._run_food(counselor)
        self.assertFalse(results[0]["executed"])
        self.assertEqual(self._audit()[-1]["reason"],
                         "food growing zone already present; no campfire or stove found")

    def test_zones_error_records_reason_and_makes_no_writes(self):
        counselor = _FakeCounselor()
        counselor.zones_error = "boom"
        results = self._run_food(counselor)
        self.assertFalse(results[0]["executed"])
        self.assertEqual(self._audit()[-1]["reason"], "list_zones failed: boom")
        self.assertNotIn(("start_food_zone",), counselor.calls)
        self.assertEqual(self.ran, [])

    def test_enemies_alert_matches_draft_and_focus_fire(self):
        actions = {a.id: a for a in load_reflex_actions()}
        enemies = {"label": "Enemies", "category": "game_alert",
                   "message": "Enemies", "type": "urgent"}
        self.assertTrue(actions["draft-and-focus-fire"].matches(enemies))

    def test_has_raid_alert_recognizes_enemies(self):
        self.assertTrue(has_raid_alert({"alerts": [{"message": "Enemies"}]}))
        self.assertTrue(has_raid_alert({"alerts": [{"label": "Enemies", "priority": "Critical"}]}))


if __name__ == "__main__":
    unittest.main()
