"""Daily in-game status message via the say command.

Can be run standalone:
    python -m smartrim.say_daily.py            # auto-detect slot from current hour
    python -m smartrim.say_daily.py --slot morning
    python -m smartrim.say_daily.py --slot evening
    python -m smartrim.say_daily.py --hour 6

Or imported by the monitor for automatic twice-daily display.
"""

import argparse
import json
import os
import urllib.error

# Allow running from repo root or sidecar dir

try:
    from smartrim.config import MOD_DELAY, MOD_URL
except ImportError:
    MOD_URL = os.getenv("MOD_URL", "http://127.0.0.1:8788/")
    MOD_DELAY = 0.15

URL = os.getenv("MOD_URL", MOD_URL)

# Reuse the shared SmartRim client (requests is a hard dependency).
from smartrim.game_client import SmartRimClient

_client = SmartRimClient(URL, delay=MOD_DELAY)


def call(name, args=None):
    return _client.call_tool(name, args)


def advice_rows(
    slot="auto",
    use_llm=False,
    conditions=None,
    status=None,
    alerts=None,
    research=None,
    resources=None,
    colonists_param=None,
):
    """The advice lines as rows: ``[{rank, action, category}]``.

    One builder for both consumers. ``build_message`` renders them and the
    monitor hands the same rows to the task board, so an advice line that reaches
    the player also reaches a colonist: ``tasks.advice_action`` attaches the
    capability that performs it, and a line with no capability stays a note for
    the operator instead of a plan nobody runs.
    """
    cond = conditions if isinstance(conditions, dict) else {}
    alert_list = []
    payload = alerts if isinstance(alerts, dict) else {}
    for a in payload.get("activeAlerts", []) or []:
        if isinstance(a, dict):
            alert_list.append(str(a.get("label") or a.get("message") or ""))
        else:
            alert_list.append(str(a))

    colonists = colonists_param if isinstance(colonists_param, list) else []
    h = cond.get("hour", 0)
    slot = "morning" if (isinstance(h, int) and h < 12) else "evening"

    rows = []
    if use_llm:
        text = build_llm_advice(status or {}, payload, research or {},
                                resources or {}, cond)
        for piece in str(text or "").split("|"):
            line = piece.strip()
            if line:
                rows.append({"rank": len(rows) + 1, "action": line,
                             "category": "advice"})

    if not rows:
        if slot == "morning":
            rows.append({"rank": 1,
                         "action": "Assign work, harvest food, build beds",
                         "category": "advice"})
        else:
            rows.append({"rank": 1,
                         "action": "Check defenses, ensure beds assigned, review alerts",
                         "category": "advice"})
        low_labels = [a.lower() for a in alert_list]
        if any("food" in a or "meal" in a for a in low_labels):
            # Two different jobs (a crop, and a bill to cook it) - one line
            # would let one capability shadow the other.
            rows.append({"rank": len(rows) + 1,
                         "action": "FOOD: grow a food crop",
                         "category": "food"})
            rows.append({"rank": len(rows) + 1,
                         "action": "COOKING: add a cooking bill",
                         "category": "cooking"})
        if any("defens" in a or "raid" in a for a in low_labels):
            rows.append({"rank": len(rows) + 1,
                         "action": "DEFENSE: build a wall choke line",
                         "category": "walls"})
        if any("bed" in a for a in low_labels):
            rows.append({"rank": len(rows) + 1,
                         "action": "BEDS: assign colonists to beds",
                         "category": "beds"})
        if any("batter" in a for a in low_labels):
            rows.append({"rank": len(rows) + 1,
                         "action": "POWER: build a generator (batteries need research)",
                         "category": "power"})
        low_mood = [c for c in colonists
                    if isinstance(c, dict) and (c.get("mood") or 100) < 35]
        if low_mood:
            rows.append({
                "rank": len(rows) + 1,
                "action": f"MOOD: {', '.join(str(c.get('name')) for c in low_mood)} "
                          "below 35% - check needs, food, rest",
                "category": "mood",
            })
    return rows


def build_llm_advice(status, alerts, research, resources, conditions):
    """Generate advice via local LLM instead of rule-based heuristics.

    Returns a string of advice, or None if LLM is unavailable.
    """
    try:
        from smartrim.llm import generate

        ctx = {
            "colonists": [
                {
                    "name": c.get("name"),
                    "hp": c.get("health"),
                    "mood": c.get("mood"),
                    "job": c.get("job"),
                }
                for c in status.get("bundled", {}).get("list_colonists", {}).get("colonists", [])
            ],
            "alerts": [
                a.get("label")
                for a in (alerts.get("activeAlerts", []) if isinstance(alerts, dict) else [])
            ],
            "research": research.get("current", {}).get("label")
            if isinstance(research, dict) and research.get("current")
            else None,
            "resources": {
                r.get("label"): r.get("count")
                for r in (resources.get("resources", []) if isinstance(resources, dict) else [])
            },
            "weather": conditions.get("weather", {}).get("current")
            if isinstance(conditions.get("weather"), dict)
            else None,
            "temp": conditions.get("temperature", {}).get("outdoorC")
            if isinstance(conditions.get("temperature"), dict)
            else None,
            "day": conditions.get("date"),
        }
        prompt = f"Colony state: {json.dumps(ctx)}\nGive 2-3 specific actionable advice items for this colony right now."
        system = "You are a RimWorld colony advisor. Be concise (max 3 sentences). Focus on immediate threats and opportunities."
        return generate(prompt, task="daily_advice", system=system, temperature=0.4, num_ctx=4096)
    except (urllib.error.URLError, json.JSONDecodeError, OSError, ValueError, RuntimeError):
        return None


def build_message(
    slot="auto",
    use_llm=False,
    conditions=None,
    status=None,
    alerts=None,
    research=None,
    resources=None,
    colonists_param=None,
):
    cond = call("get_conditions") if conditions is None else conditions
    if status is None:
        status = call("get_status")
    if alerts is None:
        alerts = call("get_alerts")
    if research is None:
        research = call("get_research")
    if resources is None:
        resources = call("get_resources")

    raw_day = cond.get("date") or cond.get("dayOfSeason") or "?"
    day_str = str(raw_day) if str(raw_day).lower().startswith("day") else f"Day {raw_day}"
    hour = cond.get("hour", "?")
    temp = (
        cond.get("temperature", {}).get("outdoorC", "?")
        if isinstance(cond.get("temperature"), dict)
        else "?"
    )
    weather = (
        cond.get("weather", {}).get("current", "?")
        if isinstance(cond.get("weather"), dict)
        else "?"
    )
    season = cond.get("seasonLabel", "?")

    colonists = []
    if colonists_param is not None:
        colonists = colonists_param if isinstance(colonists_param, list) else []
    elif isinstance(status, dict):
        colonists = status.get("bundled", {}).get("list_colonists", {}).get("colonists", [])
    if not colonists:
        cr = call("list_colonists")
        if isinstance(cr, dict):
            colonists = cr.get("colonists", [])
    names = ", ".join(
        f"{c.get('name')} (HP:{c.get('health')}% Mood:{c.get('mood')}%)" for c in colonists
    )

    alert_list = [
        a.get("label") for a in (alerts.get("activeAlerts", []) if isinstance(alerts, dict) else [])
    ]
    alerts_str = ", ".join(alert_list) if alert_list else "None"

    cur = research.get("current") if isinstance(research, dict) else None
    research_str = (
        f"{cur.get('label', 'NONE')} ({cur.get('progressPercent', 0)}%)" if cur else "NONE"
    )

    # Only show non-zero resources, prioritized by relevance
    priority_defs = {
        # Food
        "packaged survival meal", "simple meal", "fine meal", "lavish meal", "pemmican", "kibble", "nutrient paste meal",
        # Medicine
        "medicine", "herbal medicine", "glitterworld medicine",
        # Materials
        "steel", "plasteel", "wood", "component", "advanced component",
        "gold", "silver", "uranium", "neutroamine",
        # Textiles
        "cloth", "devilstrand", "hyperweave", "synthread",
        # Leather
        "thrumbofur", "megaspider leather", "heavy fur", "lightleather", "plainleather", "patchleather",
        # Food raw
        "rice", "corn", "potatoes", "berries", "hay",
        # Meat
        "meat", "pork", "beef", "chicken meat", "muffalo meat",
    }
    res_list = (resources.get("resources", []) if isinstance(resources, dict) else [])
    shown = []
    for r in res_list:
        if not isinstance(r, dict):
            continue
        count = r.get("count", 0)
        if count <= 0:
            continue
        label = (r.get("label") or "").lower()
        # Show if in priority list or if it's a notable item
        if any(p in label for p in priority_defs) or count > 50:
            shown.append(f"{r.get('label')}:{count}")
    # Limit to top 30 to keep message short
    res_str = ", ".join(shown[:30])

    # Determine slot label
    if slot == "auto":
        h = hour if isinstance(hour, int) else 0
        slot = "morning" if h < 12 else "evening"

    # Advice: one builder, two consumers (this message and the task board).
    rows = advice_rows(
        slot,
        use_llm=use_llm,
        conditions=cond,
        status=status,
        alerts=alerts,
        research=research,
        resources=resources,
        colonists_param=colonists,
    )
    advice_lines = [row["action"] for row in rows]

    advice_str = " | ".join(advice_lines)

    message = (
        f"=== {slot.upper()} STATUS (Day {day_str}, Hour {hour}) ===\n"
        f"Weather: {weather} | Temp: {temp}C | Season: {season}\n"
        f"Colonists: {names}\n"
        f"Alerts: {alerts_str}\n"
        f"Research: {research_str}\n"
        f"Resources: {res_str}\n"
        f"Advice: {advice_str}\n"
    )
    return message, slot


def say_message(text):
    result = call("say", {"text": text})
    return result


def main():
    parser = argparse.ArgumentParser(description="Daily in-game status + advice via say command")
    parser.add_argument(
        "--slot", choices=["morning", "evening", "auto"], default="auto", help="Time slot"
    )
    parser.add_argument("--hour", type=int, default=None, help="Override hour for slot detection")
    parser.add_argument("--llm", action="store_true", help="Use LLM for advice (slower, richer)")
    args = parser.parse_args()

    slot = args.slot
    if args.hour is not None:
        slot = "morning" if args.hour < 12 else "evening"

    message, slot = build_message(slot, use_llm=args.llm)
    result = say_message(message)
    print(f"Slot: {slot}")
    print(f"Displayed: {result.get('shown', False)} ({result.get('chars', 0)} chars)")
    print(message)


if __name__ == "__main__":
    main()
