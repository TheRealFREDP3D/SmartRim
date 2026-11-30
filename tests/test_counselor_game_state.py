"""game_state's building read: one legal query, per-def counts, split by label.

``list_things`` has no "bed"/"wall" category (its enum is
all|pawn|building|item|plant|filth|blueprint|frame|construction), and the
server silently ignores an out-of-enum filter. Asking for "bed" therefore
returned the whole map, so has_no_beds/has_no_walls were permanently False
and the ensure-beds / ensure-walls reflexes never once fired in 17 runs.

Two more failures, both live-found, are covered here too: the server's
large-output guard answers with *counts* (`{"items": 500}`, an int) and that
both crashed the label match and read as a successful read.
"""

from smartrim import counselor

# list_things(summary=true) on a real colony: per-def counts, small payload.
_GROUPS = {"groups": [
    {"def": "Wall", "label": "wall", "count": 346},
    {"def": "DoubleBed", "label": "double bed", "count": 1},
    {"def": "WindTurbine", "label": "wooden wind turbine", "count": 4},
]}

# The large-output guard's refusal: counts only, no data.
_REFUSAL = {"largeOutput": True, "chars": 36995, "items": 500,
            "message": "Output is large (36995 chars). Re-call with "
                       "confirm=true to get it anyway, or narrow it."}


def _call_factory(answers=None, recorder=None):
    def call(name, arguments=None):
        if recorder is not None:
            recorder.append(arguments or {})
        return answers.get(name, _GROUPS) if answers is not None else _GROUPS

    return call


def _with(handler):
    original = counselor._call
    counselor._call = handler
    try:
        return counselor.game_state()
    finally:
        counselor._call = original


class TestGameStateBuildings:
    def test_one_legal_building_read(self):
        calls = []
        _with(_call_factory(recorder=calls))
        thing_calls = [a for a in calls if "category" in a]
        assert len(thing_calls) == 1, f"expected one building read: {calls}"
        # "bed"/"wall" are not enum values for category: only legal ones may
        # ever be sent, or the server answers with the entire map.
        assert thing_calls[0]["category"] == "building"
        # summary=true keeps the answer under the large-output guard.
        assert thing_calls[0].get("summary") is True

    def test_beds_and_walls_are_split_by_label(self):
        state = _with(_call_factory())
        assert [b["def"] for b in state["walls"]] == ["Wall"]
        assert [b["def"] for b in state["beds"]] == ["DoubleBed"]
        # The non-bed, non-wall building is in neither.
        assert state["beds"] and state["walls"]

    def test_a_fresh_colony_has_no_beds_or_walls(self):
        state = _with(_call_factory({"list_things": {"groups": []}}))
        assert state["beds"] == []
        assert state["walls"] == []
        # An empty answer from a *successful* read is still a real gap signal.
        assert state["sections_ok"]["beds"] is True


class TestGameStateSectionReadability:
    """A failed read must not look like an empty section.

    Live-verified: at the RimWorld main menu, list_things / list_zones /
    list_power_grids all answer `{"ok": false, "message": "No colony is
    currently loaded."}`, and that used to register as every infrastructure
    gap at once.
    """

    def _state(self, answers):
        return _with(_call_factory(answers))

    def test_successful_reads_are_marked_readable(self):
        state = self._state({
            "list_things": _GROUPS,
            "list_zones": {"zones": [{"kind": "stockpile"}]},
            "list_power_grids": {"nets": [{"id": 1}]},
            "get_resources": {"resources": [{"defName": "WoodLog", "count": 5}]},
        })
        assert state["sections_ok"] == {"beds": True, "walls": True,
                                        "zones": True, "power": True,
                                        "resources": True}

    def test_a_main_menu_error_is_not_readable(self):
        state = self._state({
            "list_things": {"ok": False,
                            "message": "No colony is currently loaded."},
            "list_zones": {"ok": False,
                           "message": "No colony is currently loaded."},
            "list_power_grids": {"ok": False,
                                 "message": "No colony is currently loaded."},
        })
        assert not any(state["sections_ok"].values())
        assert state["beds"] == [] and state["walls"] == []
        assert state["zones"] == [] and state["power"]

    def test_a_transport_error_is_not_readable(self):
        state = self._state({"list_things": {"error": "timed out"}})
        assert state["sections_ok"]["beds"] is False

    def test_a_frozen_game_timeout_is_not_readable(self):
        """SmartRim's main-thread dispatch timeout, live-verified shape."""
        state = self._state({
            "list_things": {"text": "Error: SmartRim: main-thread dispatch "
                                    "timed out after 10000ms"},
            "list_zones": {"text": "Error: SmartRim: main-thread dispatch "
                                   "timed out after 10000ms"},
            "list_power_grids": {"text": "Error: SmartRim: main-thread "
                                         "dispatch timed out after 10000ms"},
        })
        assert not any(state["sections_ok"].values())


class TestLargeOutputRefusal:
    """The server's large-output guard answers with counts, not data.

    Live-verified on a 1,449-building map: `list_things(category=building,
    limit=500)` returned `{"largeOutput": true, "items": 500, ...}` — an int
    under `items`. `_answered()` saw the key present and reported the section
    readable, while the label match iterated the int and raised.
    """

    def test_a_counts_only_refusal_does_not_crash(self):
        state = _with(_call_factory({"list_things": dict(_REFUSAL)}))
        assert state["beds"] == []
        assert state["walls"] == []

    def test_a_counts_only_refusal_is_not_readable(self):
        state = _with(_call_factory({"list_things": dict(_REFUSAL)}))
        assert state["sections_ok"]["beds"] is False
        assert state["sections_ok"]["walls"] is False

    def test_an_int_where_a_list_belongs_is_never_used(self):
        """Any non-list under a success key means "no data", not "data of one"."""
        state = _with(_call_factory({
            "list_things": {"groups": 500},
            "list_zones": {"zones": "wat"},
            "list_power_grids": {"nets": 0},
        }))
        assert not any(state["sections_ok"].values())
        assert state["beds"] == [] and state["walls"] == []
        assert state["zones"] == [] and state["power"] == {"nets": 0}
