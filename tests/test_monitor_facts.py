"""Tests for surfacing curated wiki facts in the monitor's in-game say."""

from smartrim import monitor, wiki_store


def test_situation_facts_queries_the_run_pages(monkeypatch):
    captured = {}

    class _Stub:
        def retrieve(self, pages=None, query=None, limit=8, verified_only=True):
            captured["pages"] = pages
            return [wiki_store.WikiFact(text="Fact", pages=("Food",))]

    monkeypatch.setattr(wiki_store, "get_store", lambda: _Stub())
    facts = monitor._situation_facts({"phase": "early_survival", "threats": ["low_food"]})
    assert [fact.text for fact in facts] == ["Fact"]
    assert "Food" in captured["pages"]


def test_situation_facts_without_a_situation_is_empty():
    assert monitor._situation_facts({}) == []


def test_situation_facts_degrades_when_the_index_fails(monkeypatch):
    def _boom():
        raise OSError("no index")

    monkeypatch.setattr(wiki_store, "get_store", _boom)
    assert monitor._situation_facts({"phase": "raid_prep", "threats": ["raid_incoming"]}) == []


def test_say_thoughts_includes_a_wiki_line(monkeypatch):
    monkeypatch.setattr(monitor, "OBSERVE_ONLY", False)
    monkeypatch.setattr(
        monitor,
        "_advice_context",
        lambda *a, **k: ({"colonist_count": 3}, {"phase": "raid_prep"}, [], []),
    )
    monkeypatch.setattr(
        monitor,
        "_situation_facts",
        lambda *a, **k: [wiki_store.WikiFact(text="Turret fact", pages=("Turret",))],
    )
    seen = []
    monkeypatch.setattr(monitor, "_say_visible", lambda client, text: seen.append(text))

    monitor._say_thoughts(None, {"daysPassed": 3}, {}, [], "3")

    assert len(seen) == 1
    assert "Wiki: Turret fact (wiki:Turret)" in seen[0]
