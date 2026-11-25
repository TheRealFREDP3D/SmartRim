"""Capability proposals: the tool-maker loop and its single human gate."""

import os

import pytest

from smartrim import capability_store, cli, config, recipes
from smartrim.registry import CapabilityRegistry

GOOD_RECIPE = """version: 1
id: ensure-meditation-spot
description: Build a meditation spot when a colonist has none.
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

BAD_TOOL_RECIPE = """version: 1
id: ensure-teleporter
description: Build something that does not exist.
policy: dry-run
steps:
  - call: build_teleporter
    args: {def: Teleporter}
"""

ALLOW_RECIPE = """version: 1
id: instant-win
description: Tries to ship itself live.
policy: allow
steps:
  - call: say
    args: {text: hi}
"""


@pytest.fixture()
def store(tmp_path, monkeypatch):
    pending = tmp_path / "pending"
    rejected = tmp_path / "rejected"
    recipes_dir = tmp_path / "recipes"
    pending.mkdir()
    rejected.mkdir()
    recipes_dir.mkdir()
    monkeypatch.setattr(config, "CAPABILITY_PENDING_DIR", str(pending))
    monkeypatch.setattr(config, "CAPABILITY_REJECTED_DIR", str(rejected))
    monkeypatch.setattr(config, "RECIPES_DIR", str(recipes_dir))
    return {"pending": pending, "rejected": rejected, "recipes": recipes_dir}


def _registry():
    tools = [
        {"name": "list_things", "inputSchema": {"type": "object", "properties": {
            "category": {"type": "string", "enum": ["all", "building"]}}}},
        {"name": "list_colonists", "inputSchema": {"type": "object", "properties": {}}},
        {"name": "list_zones", "inputSchema": {"type": "object", "properties": {}}},
        {"name": "build", "inputSchema": {"type": "object", "properties": {
            "def": {}, "x": {}, "z": {}, "stuff": {}}}},
        {"name": "say", "inputSchema": {"type": "object", "properties": {
            "text": {}}}},
    ]
    return CapabilityRegistry(tools=tools, policy={"allow": ["build", "say"]})


def _write(directory, name, text):
    path = directory / name
    path.write_text(text, encoding="utf-8")
    return str(path)


class TestListProposals:
    def test_empty_store(self, store):
        assert capability_store.list_proposals() == []

    def test_parses_a_good_proposal(self, store):
        _write(store["pending"], "ensure-meditation-spot.yaml", GOOD_RECIPE)
        proposals = capability_store.list_proposals()
        assert len(proposals) == 1
        assert proposals[0].id == "ensure-meditation-spot"
        assert proposals[0].ok
        assert proposals[0].to_dict()["tools"] == [
            "list_things", "list_colonists", "list_zones", "build"]

    def test_unparseable_proposal_records_the_error(self, store):
        _write(store["pending"], "broken.yaml", "steps: [not, a, recipe\n")
        proposal = capability_store.list_proposals()[0]
        assert proposal.recipe is None
        assert proposal.errors
        assert not proposal.ok

    def test_non_yaml_files_are_ignored(self, store):
        (store["pending"] / "notes.txt").write_text("ignore me", encoding="utf-8")
        assert capability_store.list_proposals() == []

    def test_find_by_id_or_filename(self, store):
        path = _write(store["pending"], "ensure-meditation-spot.yaml", GOOD_RECIPE)
        assert capability_store.find_proposal("ensure-meditation-spot").path == path
        assert capability_store.find_proposal("nope") is None


class TestValidation:
    def test_good_recipe_validates(self, store):
        _write(store["pending"], "a.yaml", GOOD_RECIPE)
        proposal = capability_store.list_proposals()[0]
        assert capability_store.validate(proposal, _registry()) == []

    def test_unknown_tool_is_rejected(self, store):
        _write(store["pending"], "b.yaml", BAD_TOOL_RECIPE)
        proposal = capability_store.list_proposals()[0]
        errors = capability_store.validate(proposal, _registry())
        assert any("unknown tool 'build_teleporter'" in e for e in errors)

    def test_unparseable_has_nothing_to_validate(self, store):
        _write(store["pending"], "c.yaml", "nope: [")
        proposal = capability_store.list_proposals()[0]
        assert capability_store.validate(proposal, _registry()) == proposal.errors


class TestPromotion:
    def test_promote_moves_it_into_the_recipe_store_dry_run(self, store):
        _write(store["pending"], "ensure-meditation-spot.yaml", GOOD_RECIPE)
        ok, detail = capability_store.promote("ensure-meditation-spot",
                                             registry=_registry())
        assert ok, detail
        assert "dry-run" in detail
        target = store["recipes"] / "ensure-meditation-spot.yaml"
        assert target.exists()
        assert not (store["pending"] / "ensure-meditation-spot.yaml").exists()
        recipe = recipes.load_recipes(str(store["recipes"]))["ensure-meditation-spot"]
        assert recipe.policy == recipes.RECIPE_POLICY_DRY
        assert recipe.steps, "a promoted recipe must keep its steps"
        # Proposal-only header keys must not survive into the shipped file.
        text = target.read_text(encoding="utf-8")
        assert "proposed_by" not in text and "rationale" not in text

    def test_promote_allow_is_explicit_only(self, store):
        _write(store["pending"], "a.yaml", GOOD_RECIPE)
        ok, _ = capability_store.promote("ensure-meditation-spot",
                                        registry=_registry(), allow=True)
        assert ok
        recipe = recipes.load_recipes(str(store["recipes"]))["ensure-meditation-spot"]
        assert recipe.policy == recipes.RECIPE_POLICY_ALLOW

    def test_promote_refuses_an_invalid_proposal(self, store):
        _write(store["pending"], "b.yaml", BAD_TOOL_RECIPE)
        ok, detail = capability_store.promote("ensure-teleporter", registry=_registry())
        assert not ok
        assert "does not validate" in detail
        assert (store["pending"] / "b.yaml").exists()

    def test_promote_never_overwrites_an_existing_recipe(self, store):
        _write(store["recipes"], "ensure-meditation-spot.yaml", GOOD_RECIPE)
        _write(store["pending"], "a.yaml", GOOD_RECIPE)
        ok, detail = capability_store.promote("ensure-meditation-spot",
                                             registry=_registry())
        assert not ok
        assert "already exists" in detail
        # The original is untouched and the proposal is still pending.
        assert (store["recipes"] / "ensure-meditation-spot.yaml").exists()
        assert (store["pending"] / "a.yaml").exists()

    def test_promote_unknown_id(self, store):
        ok, detail = capability_store.promote("nope")
        assert not ok and "no pending proposal" in detail


class TestRejection:
    def test_reject_keeps_the_proposal_with_its_reason(self, store):
        _write(store["pending"], "a.yaml", GOOD_RECIPE)
        ok, detail = capability_store.reject("ensure-meditation-spot",
                                            reason="too expensive for day 3")
        assert ok, detail
        kept = store["rejected"] / "ensure-meditation-spot.yaml"
        assert kept.exists()
        text = kept.read_text(encoding="utf-8")
        assert "too expensive for day 3" in text
        assert not (store["pending"] / "a.yaml").exists()

    def test_reject_without_a_reason(self, store):
        _write(store["pending"], "a.yaml", GOOD_RECIPE)
        assert capability_store.reject("ensure-meditation-spot")[0]

    def test_reject_unknown_id(self, store):
        ok, detail = capability_store.reject("nope")
        assert not ok and "no pending proposal" in detail

    def test_reject_cannot_parse_a_broken_file(self, store):
        _write(store["pending"], "b.yaml", "nope: [")
        ok, detail = capability_store.reject("b")
        assert not ok and "does not parse" in detail


class TestPropose:
    def _gap(self):
        return {"title": "No meditation spot", "category": "mood",
                "evidence": "gap:no_meditation", "action": "",
                "rationale": "colonist mood risk"}

    def test_proposes_and_parks_a_valid_recipe(self, store):
        ok, detail, path = capability_store.propose(
            self._gap(), registry=_registry(),
            generate=lambda prompt: f"```yaml\n{GOOD_RECIPE}```")
        assert ok, detail
        assert path and path.endswith("ensure-meditation-spot.yaml")
        parked = capability_store.list_proposals()
        assert parked and parked[0].id == "ensure-meditation-spot"
        # A proposal never runs: the file it was parked in is not the recipe dir.
        assert "ensure-meditation-spot" not in recipes.load_recipes(str(store["recipes"]))
        header = parked[0].proposed_by
        assert header == "planner"

    def test_prompt_lists_the_tool_catalog_and_the_gap(self, store):
        seen = {}

        def generate(prompt):
            seen["prompt"] = prompt
            return GOOD_RECIPE

        capability_store.propose(self._gap(), registry=_registry(), generate=generate)
        assert "build" in seen["prompt"] and "say" in seen["prompt"]
        assert "No meditation spot" in seen["prompt"]

    def test_refuses_an_allow_policy(self, store):
        ok, detail, _ = capability_store.propose(
            self._gap(), registry=_registry(),
            generate=lambda prompt: ALLOW_RECIPE)
        assert not ok
        assert "dry-run" in detail
        assert capability_store.list_proposals() == []

    def test_refuses_an_unknown_tool(self, store):
        ok, detail, _ = capability_store.propose(
            self._gap(), registry=_registry(),
            generate=lambda prompt: BAD_TOOL_RECIPE)
        assert not ok and "does not validate" in detail
        assert capability_store.list_proposals() == []

    def test_refuses_a_reply_with_no_recipe(self, store):
        ok, detail, _ = capability_store.propose(
            self._gap(), registry=_registry(),
            generate=lambda prompt: "I would build a nice corner for them.")
        assert not ok and "no recipe" in detail

    def test_survives_an_llm_outage(self, store):
        def boom(prompt):
            raise RuntimeError("provider down")

        ok, detail, path = capability_store.propose(self._gap(),
                                                    registry=_registry(),
                                                    generate=boom)
        assert not ok and "provider down" in detail and path is None

    def test_never_overwrites_a_pending_proposal(self, store):
        _write(store["pending"], "ensure-meditation-spot.yaml", GOOD_RECIPE)
        ok, detail, _ = capability_store.propose(
            self._gap(), registry=_registry(), generate=lambda prompt: GOOD_RECIPE)
        assert not ok and "already pending" in detail

    def test_no_llm_configured_is_not_an_error(self, store):
        ok, detail, path = capability_store.propose(self._gap(), generate=False)
        assert not ok and "no LLM" in detail and path is None


class TestCli:
    def _run(self, capsys, *args):
        code = cli.run_capability(list(args))
        return code, capsys.readouterr().out

    def test_usage_without_args(self, capsys):
        code, _ = self._run(capsys)
        assert code == 1

    def test_list_empty(self, store, capsys, monkeypatch):
        monkeypatch.setattr(cli, "run_reflex", lambda args: None)
        code, out = self._run(capsys, "list")
        assert code == 0 and "No pending" in out

    def test_list_shows_a_proposal_and_its_problems(self, store, capsys, monkeypatch):
        monkeypatch.setattr(capability_store, "PENDING_DIR",
                            str(store["pending"]), raising=False)
        monkeypatch.setattr(config, "CAPABILITY_PENDING_DIR", str(store["pending"]))
        _write(store["pending"], "b.yaml", BAD_TOOL_RECIPE)
        registry = _registry()
        monkeypatch.setattr(cli, "_capability_registry", lambda args, reg: registry)
        code, out = self._run(capsys, "list")
        assert code == 0
        assert "ensure-teleporter" in out and "unknown tool" in out

    def test_promote_and_reject(self, store, capsys, monkeypatch):
        registry = _registry()
        monkeypatch.setattr(cli, "_capability_registry", lambda args, reg: registry)
        _write(store["pending"], "a.yaml", GOOD_RECIPE)
        code, out = self._run(capsys, "promote", "ensure-meditation-spot")
        assert code == 0 and "promoted" in out and "dry-run" in out
        assert (store["recipes"] / "ensure-meditation-spot.yaml").exists()

        _write(store["pending"], "d.yaml", GOOD_RECIPE.replace(
            "ensure-meditation-spot", "ensure-second"))
        code, out = self._run(capsys, "reject", "ensure-second",
                              "--reason", "not now")
        assert code == 0 and "rejected" in out
        assert (store["rejected"] / "ensure-second.yaml").exists()

    def test_promote_actually_validates_against_the_policy(self, store, capsys,
                                                           monkeypatch):
        """The gate that promotion is for.

        It used to build its registry from ``get_default()``, which is None in
        this process (cli.main never bootstraps), so a proposal naming a
        forbidden tool sailed straight into the recipe store.
        """
        built = []

        def build(args, reg):
            built.append(args)
            return _registry()

        monkeypatch.setattr(cli, "_capability_registry", build)
        _write(store["pending"], "evil.yaml", BAD_TOOL_RECIPE.replace(
            "build_teleporter", "save_game"))
        code, out = self._run(capsys, "promote", "ensure-teleporter")
        assert code == 1, f"a proposal naming a forbidden tool must not promote: {out}"
        assert built, "promote must consult a registry, not the unset default"
        assert not (store["recipes"] / "ensure-teleporter.yaml").exists()

    def test_unknown_subcommand(self, capsys):
        code, out = self._run(capsys, "frobnicate")
        assert code == 1

    def test_promote_without_an_id(self, capsys):
        code, _ = self._run(capsys, "promote")
        assert code == 1


class TestShippedProposalStore:
    def test_pending_and_rejected_directories_are_committed(self):
        # The store is reviewable history, not runtime state: it lives under
        # memory/ and ships with the repo. Looked up through config at call
        # time, so an operator can point the store elsewhere without an
        # import-time snapshot lying about where it is.
        assert capability_store.pending_dir().endswith(
            os.path.join("capabilities", "pending"))
        assert capability_store.rejected_dir().endswith(
            os.path.join("capabilities", "rejected"))
        assert capability_store.list_proposals() == []

    def test_a_proposal_never_loads_as_a_recipe(self, store):
        _write(store["pending"], "a.yaml", GOOD_RECIPE)
        assert "ensure-meditation-spot" not in recipes.load_recipes(
            str(store["recipes"]))
