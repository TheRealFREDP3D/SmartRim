"""The dashboard's capability-surface loaders and its promote/reject path.

``data.py`` is UI-framework-free, so these tests exercise it directly and keep
the Streamlit surface thin: the tab's job is to render what these loaders return
and to call the same promote/reject functions the CLI calls.
"""


import json

import pytest

from smartrim import capability_store, config, data, recipes, tasks
from smartrim.registry import CapabilityRegistry

PROPOSAL = """version: 1
proposed_by: planner
proposed_at: '2026-11-07T00:00:00.000000'
rationale: smoke
evidence: gap:no_meditation
id: ensure-meditation-spot
description: Build a meditation spot beside the beds.
policy: dry-run
tools: [list_things, list_colonists, list_zones, build]
guards:
  - count(colonists()) > 0
steps:
  - set: c = center()
  - if: c == null
    then:
      - fail: cannot locate the colony centre
  - call: build
    args:
      def: MeditationSpot
      x: "${c.x + 1}"
      z: "${c.z + 1}"
      stuff: WoodLog
"""


@pytest.fixture()
def store(tmp_path, monkeypatch):
    pending = tmp_path / "pending"
    rejected = tmp_path / "rejected"
    recipe_dir = tmp_path / "recipes"
    for path in (pending, rejected, recipe_dir):
        path.mkdir()
    monkeypatch.setattr(config, "CAPABILITY_PENDING_DIR", str(pending))
    monkeypatch.setattr(config, "CAPABILITY_REJECTED_DIR", str(rejected))
    monkeypatch.setattr(config, "RECIPES_DIR", str(recipe_dir))
    return {"pending": pending, "rejected": rejected, "recipes": recipe_dir}


def _catalog_registry():
    tools = [
        {"name": "list_things", "inputSchema": {"type": "object", "properties": {
            "category": {"type": "string", "enum": ["all", "building"]}}}},
        {"name": "list_colonists", "inputSchema": {"type": "object", "properties": {}}},
        {"name": "list_zones", "inputSchema": {"type": "object", "properties": {}}},
        {"name": "add_bill", "inputSchema": {"type": "object", "properties": {}}},
        {"name": "build", "inputSchema": {"type": "object", "properties": {
            "def": {}, "x": {}, "z": {}, "stuff": {}}}},
        {"name": "save_game", "inputSchema": {"type": "object", "properties": {}}},
    ]
    return CapabilityRegistry(tools=tools, policy={"allow": ["build", "add_bill"],
                                                  "forbid": ["save_game"]})


def _write(path, text):
    path.write_text(text, encoding="utf-8")
    return str(path)


class TestRegistryLoader:
    def test_degrades_without_a_server_or_cache(self, monkeypatch):
        monkeypatch.setattr(data, "SmartRimClient", None)
        monkeypatch.setattr(CapabilityRegistry, "load_cache", classmethod(lambda cls, **kw: None))
        payload = data.load_capability_registry()
        assert payload["available"] is False
        assert payload["tools"] == []
        assert payload["counts"] == {}

    def test_the_capability_page_sees_the_shipped_policy(self, monkeypatch, tmp_path):
        """The offline fallback used to carry no policy overlay, so the dashboard
        labelled every write tool 'dry-run' and nothing 'forbid'."""
        monkeypatch.setattr(data, "SmartRimClient", None)   # force the cache path
        cache = tmp_path / "catalog.json"
        reg = CapabilityRegistry(
            tools=[{"name": "say", "description": "Say.", "inputSchema": {}},
                   {"name": "save_game", "description": "Save.", "inputSchema": {}}],
            policy={"allow": ["say"], "forbid": ["save_game"]},
            cache_path=str(cache))
        reg.save_cache()
        monkeypatch.setattr(config, "CATALOG_CACHE_FILE", str(cache))
        payload = data.load_capability_registry()
        policies = {t["name"]: t["policy"] for t in payload["tools"]}
        assert policies["say"] == "allow"
        assert policies["save_game"] == "forbid"
        assert payload["counts"]["forbid"] == 1


def test_snapshots_sort_by_day_number_not_alphabetically(monkeypatch, tmp_path):
    """A string sort put day-10 before day-9, scrambling the dashboard."""
    snapshots = tmp_path / "snapshots"
    snapshots.mkdir()
    for day in ("9th of Septober, 5500", "10th of Septober, 5500",
                "2nd of Aprimay, 5500"):
        with open(snapshots / f"day-{day}.json", "w", encoding="utf-8") as fh:
            json.dump({"day": day}, fh)
    monkeypatch.setattr(config, "snapshots_dir",
                        lambda run_id=None, create=False: str(snapshots))
    loaded = data.load_run_snapshots("run-sort-test")
    assert [s["day"] for s in loaded] == [
        "2nd of Aprimay, 5500", "9th of Septober, 5500", "10th of Septober, 5500"]


class TestRegistryLoaderContinued:
    def test_uses_the_cache_when_the_server_is_absent(self, monkeypatch, tmp_path):
        registry = _catalog_registry()
        monkeypatch.setattr(data, "SmartRimClient", None)
        monkeypatch.setattr(CapabilityRegistry, "load_cache", classmethod(
            lambda cls, **kw: registry))
        payload = data.load_capability_registry()
        assert payload["available"] is True
        assert len(payload["tools"]) == 6
        assert payload["counts"] == {"read": 3, "allow": 2, "dry-run": 0, "forbid": 1}

    def test_prefers_the_live_server(self, monkeypatch):
        calls = []

        class FakeClient:
            def __init__(self, *a, **kw):
                calls.append("client")

        monkeypatch.setattr(data, "SmartRimClient", FakeClient)
        monkeypatch.setattr("smartrim.registry.bootstrap",
                            lambda client: _catalog_registry())

        payload = data.load_capability_registry()
        assert calls == ["client"], "the live catalog is the preferred source"
        assert payload["counts"]["forbid"] == 1


class TestRecipeAndWhitelistLoaders:
    def test_reads_the_shipped_recipes(self, store):
        _write(store["recipes"] / "demo.yaml",
               "version: 1\nid: demo\npolicy: allow\nguards: []\n"
               "tools: [build]\nsteps:\n  - call: build\n    args: {def: Bed}\n")
        rows = data.load_capability_recipes()
        assert [r["id"] for r in rows] == ["demo"]
        assert rows[0]["policy"] == "allow"
        assert rows[0]["tools"] == ["build"]
        assert rows[0]["steps"] == 1

    def test_reads_the_reflex_whitelist_with_policy_verdicts(self, monkeypatch, tmp_path):
        monkeypatch.setattr(config, "REFLEX_ACTIONS_FILE", _write(
            tmp_path / "reflex.yaml",
            "version: 1\nreflex_actions:\n"
            "  - id: ensure-beds\n    action_type: ensure_beds\n"
            "    alert_match:\n      label_contains: [\"bed\", \"sleep\"]\n"
            "    tools: [build, save_game]\n    dry_run: false\n"
            "  - id: no-tools\n    action_type: noop\n"))
        registry = _catalog_registry()
        monkeypatch.setattr(CapabilityRegistry, "load_cache", classmethod(
            lambda cls, **kw: registry))
        rows = data.load_reflex_whitelist()
        assert [r["id"] for r in rows] == ["ensure-beds", "no-tools"]
        assert rows[0]["verdicts"] == ["build:allow", "save_game:forbid"]
        assert rows[0]["gated"] is True
        assert rows[1]["gated"] is False
        assert rows[0]["alerts"] == ["bed", "sleep"]

    def test_a_missing_whitelist_is_not_an_error(self, monkeypatch, tmp_path):
        monkeypatch.setattr(config, "REFLEX_ACTIONS_FILE", str(tmp_path / "nope.yaml"))
        assert data.load_reflex_whitelist() == []


class TestBoardLoader:
    def test_empty_board(self, monkeypatch):
        monkeypatch.setattr(tasks, "board_file", lambda *a, **kw: None)
        payload = data.load_task_board()
        assert payload["tasks"] == []
        assert payload["plan"] == "Plan: nothing open."

    def test_ranks_and_counts(self, monkeypatch):
        board = [
            tasks.make_task("Build beds", category="infrastructure",
                            evidence="gap:no_beds", tier="high",
                            action="ensure-beds"),
            tasks.make_task("Plan a statue", category="mood",
                            evidence="mood:statue", tier="low"),
        ]
        monkeypatch.setattr(tasks, "load_board", lambda *a, **kw: board)
        payload = data.load_task_board()
        assert payload["tasks"][0]["title"] == "Build beds"
        assert payload["summary"] == {"open": 2, "resolved": 0, "expired": 0}
        assert payload["plan"].startswith("Plan: 1. Build beds")


class TestProposalLoader:
    def test_reports_validity(self, store, monkeypatch):
        monkeypatch.setattr(data, "load_capability_registry", lambda: {"available": False})
        _write(store["pending"] / "ensure-meditation-spot.yaml", PROPOSAL)
        rows = data.load_capability_proposals()
        assert len(rows) == 1
        assert rows[0]["id"] == "ensure-meditation-spot"
        assert rows[0]["ok"] is True and rows[0]["errors"] == []
        assert rows[0]["proposed_by"] == "planner"
        assert rows[0]["rationale"] == "smoke"

    def test_a_broken_proposal_is_reported_not_hidden(self, store):
        _write(store["pending"] / "broken.yaml", "steps: [nope\n")
        rows = data.load_capability_proposals()
        assert rows[0]["ok"] is False and rows[0]["errors"]

    def test_empty_store(self, store):
        assert data.load_capability_proposals() == []


class TestDashboardReviewActions:
    """The dashboard must use the same promote/reject the CLI uses."""

    @pytest.fixture(autouse=True)
    def authorized_mutations(self, monkeypatch):
        from smartrim import dashboard
        from smartrim.dashboard_security import MutationAccess

        monkeypatch.setattr(
            dashboard,
            "_mutation_access",
            lambda: MutationAccess(True, True, True, "test authorization"),
        )

    def test_promote_lands_dry_run(self, store, monkeypatch):
        _write(store["pending"] / "ensure-meditation-spot.yaml", PROPOSAL)
        monkeypatch.setattr(CapabilityRegistry, "load_cache", classmethod(
            lambda cls, **kw: _catalog_registry()))

        from smartrim import dashboard

        ok, detail = dashboard._promote_proposal("ensure-meditation-spot")
        assert ok, detail
        promoted = recipes.load_recipes(str(store["recipes"]))["ensure-meditation-spot"]
        assert promoted.policy == recipes.RECIPE_POLICY_DRY
        assert capability_store.list_proposals() == []

    def test_reject_records_a_reason(self, store):
        _write(store["pending"] / "ensure-meditation-spot.yaml", PROPOSAL)

        from smartrim import dashboard

        ok, detail = dashboard._reject_proposal("ensure-meditation-spot", "not now")
        assert ok, detail
        kept = (store["rejected"] / "ensure-meditation-spot.yaml").read_text(
            encoding="utf-8")
        assert "not now" in kept

    def test_review_failures_do_not_raise(self, store):
        from smartrim import dashboard

        ok, detail = dashboard._promote_proposal("does-not-exist")
        assert ok is False and "no pending proposal" in detail
        ok, detail = dashboard._reject_proposal("does-not-exist", "")
        assert ok is False and "no pending proposal" in detail


class TestBoardAndAuditRoundTrip:
    def test_the_board_file_the_dashboard_reads_is_the_planner_s(self, store):
        """End-to-end: one board file, written by save_board, read by the loader."""
        config.write_active_run("run-dash-capabilities")
        board = [tasks.make_task("Build beds", category="infrastructure",
                                 evidence="gap:no_beds", action="ensure-beds")]
        tasks.save_board(board)
        payload = data.load_task_board()
        assert [t["id"] for t in payload["tasks"]] == [t.id for t in board]
        assert payload["summary"]["open"] == 1
