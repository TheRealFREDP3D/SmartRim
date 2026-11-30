"""The daily status: one advice builder, two consumers (say + board).

Advice the player reads must be advice the board can run, so ``advice_rows``
returns structured rows with the category that maps them to a capability.
"""

from smartrim import say_daily

CONDITIONS = {"hour": 18, "date": "3rd of Septober, 5500", "seasonLabel": "Fall",
              "temperature": {"outdoorC": 15}, "weather": {"current": "Clear"}}

COLONISTS = [{"name": "Hicklin", "health": 100, "mood": 20},
             {"name": "Lawman", "health": 90, "mood": 80}]


def test_rows_carry_the_category_that_maps_to_a_capability():
    rows = say_daily.advice_rows(
        "evening", use_llm=False, conditions=CONDITIONS,
        alerts={"activeAlerts": [
            {"label": "Need colonist beds"},
            {"label": "Need defenses"},
            {"label": "Food stock low (0 meals)"},
        ]},
        status={}, research={}, resources={"resources": []},
        colonists_param=COLONISTS,
    )
    by_category = {row["category"]: row["action"] for row in rows}
    assert "beds" in by_category
    assert "walls" in by_category
    assert "food" in by_category
    from smartrim import tasks

    assert tasks.advice_action(by_category["beds"]) == "ensure-beds"
    assert tasks.advice_action(by_category["walls"]) == "ensure-walls"
    assert tasks.advice_action(by_category["food"]) == "ensure-food-supply"

def test_message_and_rows_stay_in_sync():
    message, _slot = say_daily.build_message(
        "evening", use_llm=False, conditions=CONDITIONS,
        alerts={"activeAlerts": [{"label": "Need colonist beds"}]},
        status={}, research={}, resources={"resources": []},
        colonists_param=COLONISTS,
    )
    rows = say_daily.advice_rows(
        "evening", use_llm=False, conditions=CONDITIONS,
        alerts={"activeAlerts": [{"label": "Need colonist beds"}]},
        status={}, research={}, resources={"resources": []},
        colonists_param=COLONISTS,
    )
    advice_line = next(line for line in message.split("\n")
                       if line.startswith("Advice:"))
    for row in rows:
        assert row["action"] in advice_line, row

def test_low_mood_colonist_is_named():
    rows = say_daily.advice_rows(
        "evening", use_llm=False, conditions=CONDITIONS,
        alerts={"activeAlerts": []}, status={}, research={},
        resources={"resources": []}, colonists_param=COLONISTS,
    )
    mood_rows = [row for row in rows if row["category"] == "mood"]
    assert mood_rows and "Hicklin" in mood_rows[0]["action"]

def test_llm_advice_is_split_into_rows():
    rows = say_daily.advice_rows(
        "evening", use_llm=True, conditions=CONDITIONS,
        alerts={"activeAlerts": []}, status={"bundled": {}}, research={},
        resources={"resources": []}, colonists_param=COLONISTS,
    )
    assert isinstance(rows, list)
