"""The work-type baseline: idle colonists are a priority problem."""

from smartrim import work_types


class _FakeCounselor:
    """Reads skills from get_pawn and records set_work_priority calls."""

    def __init__(self, skills):
        self.skills = skills
        self.calls = []

    def __call__(self, name, args=None):
        self.calls.append((name, args or {}))
        if name == "get_pawn":
            return {"skills": [{"skill": skill, "level": level}
                               for skill, level in self.skills.items()]}
        if name == "set_work_priority":
            return {"ok": True}
        return {}


def _colonist(name="Ana", pid="Human1"):
    return {"id": pid, "name": name}


def _work_calls(fake):
    return [args for name, args in fake.calls if name == "set_work_priority"]


def test_every_colonist_gets_the_baseline(monkeypatch):
    fake = _FakeCounselor({"Construction": 8, "Research": 5})
    monkeypatch.setattr(work_types.counselor, "_call", fake)
    ok, detail, count = work_types.ensure_work_types([_colonist()])
    assert ok
    # Seven universal work types plus the two safety nets.
    assert count == len(work_types.ALWAYS) + len(work_types.SAFETY)
    assert "work priorities set" in detail
    assert "Construction" in {args["workType"] for args in _work_calls(fake)}


def test_a_skill_gated_type_is_given_when_competent(monkeypatch):
    fake = _FakeCounselor({"Medicine": 8})
    monkeypatch.setattr(work_types.counselor, "_call", fake)
    work_types.ensure_work_types([_colonist()])
    assert any(args["workType"] == "Doctor" for args in _work_calls(fake))


def test_a_skill_gated_type_is_withheld_when_incompetent(monkeypatch):
    fake = _FakeCounselor({"Medicine": 1})
    monkeypatch.setattr(work_types.counselor, "_call", fake)
    work_types.ensure_work_types([_colonist()])
    assert not any(args["workType"] == "Doctor" for args in _work_calls(fake))


def test_an_unknown_work_type_does_not_fail_the_rest(monkeypatch):
    class Refusing(_FakeCounselor):
        def __call__(self, name, args=None):
            if name == "set_work_priority" and args.get("workType") == "Flick":
                self.calls.append((name, args or {}))
                return {"error": "Unknown WorkTypeDef: Flick"}
            return super().__call__(name, args)

    fake = Refusing({"Construction": 8})
    monkeypatch.setattr(work_types.counselor, "_call", fake)
    ok, detail, count = work_types.ensure_work_types([_colonist()])
    assert ok
    assert count == len(work_types.ALWAYS) + len(work_types.SAFETY) - 1
    assert "refused" in detail


def test_no_colonists_is_a_clean_failure(monkeypatch):
    fake = _FakeCounselor({})
    monkeypatch.setattr(work_types.counselor, "_call", fake)
    ok, detail, count = work_types.ensure_work_types([])
    assert not ok
    assert "no colonists" in detail
