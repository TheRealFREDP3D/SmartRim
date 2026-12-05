from smartrim.resolution_detector import detect_verify_pending


def test_detect_verify_pending_food_improved():
    tasks = [{"id": "t1", "state": "active", "category": "food", "title": "Low food", "evidence": "Need food"}]
    proposals = detect_verify_pending(tasks, alerts=[], summary={"food_days": 3.5, "threats": 0})
    assert len(proposals) == 1
    assert proposals[0]["id"] == "t1"
    assert proposals[0]["state"] == "verify_pending"
    assert proposals[0]["reason"] == "food_improved"


def test_detect_verify_pending_accepts_camel_case_food_days():
    tasks = [{"id": "t1", "state": "active", "category": "food", "title": "Low food"}]
    proposals = detect_verify_pending(tasks, alerts=[], summary={"foodDays": 3.5})
    assert [p["id"] for p in proposals] == ["t1"]


def test_detect_verify_pending_skips_when_food_unknown():
    tasks = [{"id": "t1", "state": "active", "category": "food", "title": "Low food"}]
    assert detect_verify_pending(tasks, alerts=[], summary={}) == []


def test_detect_verify_pending_skips_when_alert_still_active():
    tasks = [{"id": "t1", "state": "active", "category": "food", "title": "Low food", "evidence": ""}]
    proposals = detect_verify_pending(tasks, alerts=[{"label": "Need food"}], summary={"food_days": 1.0})
    assert proposals == []


def test_detect_verify_pending_generic_alert_cleared():
    tasks = [{"id": "a1", "state": "active", "category": "alert", "title": "Toxic fallout", "evidence": "alert"}]
    proposals = detect_verify_pending(tasks, alerts=[{"label": "Solar flare"}], summary={})
    assert len(proposals) == 1
    assert proposals[0]["reason"] == "alert_cleared"


def test_detect_verify_pending_generic_alert_truncated_still_matches():
    tasks = [{"id": "a1", "state": "active", "category": "alert", "title": "Toxic fallout", "evidence": ""}]
    proposals = detect_verify_pending(
        tasks,
        alerts=[{"label": "Toxic fallout (severe)"}],
        summary={},
    )
    assert proposals == []


def test_detect_verify_pending_ignores_non_active():
    tasks = [{"id": "t1", "state": "candidate", "category": "food", "title": "Low food"}]
    assert detect_verify_pending(tasks, alerts=[], summary={"food_days": 5}) == []
