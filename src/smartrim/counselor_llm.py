"""Counselor LLM integration - receives game state, combines with memory/lessons, sends to LLM.

This module implements the counselor mode where the LLM receives a summary of the
game session (game state + stored memory + lessons) and returns either:
1. Recommended course of action (counselor mode - advisory only)
2. Direct control actions to apply (direct control mode)
"""

import json
import os
from dataclasses import dataclass
from typing import Any

from smartrim import counselor as c
from smartrim import situation as sit
from smartrim.config import BASE_DIR
from smartrim.llm import generate

LESSONS_FILE = os.path.join(BASE_DIR, "memory", "lessons.jsonl")

COUNSELOR_SYSTEM_PROMPT = """You are an expert RimWorld colony advisor. You receive a summary of the current colony state, relevant lessons from past runs, and the current situation classification.

Your task is to provide clear, actionable recommendations for the colony. Consider:
1. Immediate threats (raids, fires, downed colonists, mood breaks)
2. Resource shortages (food, medicine, materials)
3. Infrastructure gaps (beds, walls, power, stockpiles)
4. Long-term strategy (research, expansion, defense)

Return your response as JSON with this structure:
{
  "mode": "counselor" | "direct_control",
  "reasoning": "Brief explanation of your assessment",
  "recommendations": [
    {
      "priority": "critical" | "high" | "medium" | "low",
      "action": "Specific action description",
      "rationale": "Why this action is needed",
      "tool": "MCP tool name if direct_control mode, otherwise null",
      "arguments": "Tool arguments if direct_control mode, otherwise null"
    }
  ],
  "warnings": ["Any critical warnings for the player"]
}

In counselor mode: Provide recommendations only (tool/arguments = null).
In direct_control mode: Provide specific tool calls that can be executed.

Available read-only tools: get_status, get_conditions, list_colonists, get_alerts, get_resources, get_research, get_map, list_zones, list_power_grids, list_things, inspect_thing, get_area, get_world, list_wildlife

Available write tools (direct_control only): build, order_pawn, designate, set_speed, set_work_priority, draft, set_research, assign_building, do_thing_action, main_menu, select_scenario, select_storyteller, create_world, select_starting_site, start_game, edit_starting_pawn, save_game, wait_for_event, say, manage_gear, assign_building
"""

DIRECT_CONTROL_SYSTEM_PROMPT = """You are an expert RimWorld colony manager with DIRECT CONTROL over the colony.

You receive the current colony state, relevant lessons, and situation classification. You can EXECUTE actions directly via MCP tools.

Return your response as JSON with this structure:
{
  "mode": "direct_control",
  "reasoning": "Brief explanation of your assessment",
  "actions": [
    {
      "priority": "critical" | "high" | "medium" | "low",
      "tool": "Exact MCP tool name (e.g., 'build', 'order_pawn', 'designate', 'set_speed')",
      "arguments": {"arg1": "value1", "arg2": "value2"},
      "rationale": "Why this action is needed"
    }
  ],
  "warnings": ["Any critical warnings"]
}

Available write tools:
- set_speed: {"action": "pause"|"unpause"|"normal"|"fast"|"fastest"}
- build: {"def": "ThingDefName", "x": int, "z": int, "stuff": "StuffDefName?", "rot": int?}
- order_pawn: {"id": "colonist_id", "targetId": "target_id", "command": "CommandName?"}
- designate: {"designator": "DesignatorDefName", "minX": int, "minZ": int, "maxX": int, "maxZ": int}
- set_work_priority: {"name": "colonist_name", "workType": "WorkTypeDefName", "priority": int}
- draft: {"action": "draft"|"undraft", "ids": "colonist_names_comma_separated"}
- set_research: {"project": "ResearchProjectDefName"}
- assign_building: {"pawn": "colonist_name", "building": "building_id"}
- do_thing_action: {"id": "thing_id", "label": "ActionLabel"}
- save_game: {"name": "save_name"?}
- wait_for_event: {"maxGameHours": int, "pause": "always"|"never"|"major"}
- say: {"text": "message"}
- manage_gear: {"id": "colonist_id", "op": "equip"|"wear"|"remove", "item": "ThingDefName"}

Focus on IMMEDIATE priorities first: save downed colonists, stop mood breaks, defend against raids, secure food/medicine.
"""


@dataclass
class CounselorResponse:
    mode: str
    reasoning: str
    recommendations: list[dict[str, Any]]
    warnings: list[str]
    raw_response: str


def load_lessons() -> list[dict[str, Any]]:
    """Load lessons from JSONL file."""
    lessons = []
    if not os.path.exists(LESSONS_FILE):
        return lessons
    with open(LESSONS_FILE, encoding="utf-8") as f:
        for line in f:
            line = line.strip()
            if not line:
                continue
            try:
                lessons.append(json.loads(line))
            except json.JSONDecodeError:
                continue
    return lessons


def get_game_state_summary() -> dict[str, Any]:
    """Get a comprehensive game state summary for the LLM."""
    return c.game_state()


def get_situation_and_lessons(game_state: dict[str, Any]) -> tuple[dict[str, Any], list[dict[str, Any]]]:
    """Build situation and retrieve relevant lessons."""
    # Get alerts from game state
    alerts = game_state.get("alerts", [])

    # Build snapshot summary for situation classification
    colonists = game_state.get("colonists", [])
    resources = game_state.get("resources", [])
    res_map = {}
    for r in resources:
        if isinstance(r, dict):
            res_map[r.get("defName") or r.get("label")] = r.get("count", 0)

    # Calculate food days
    food_items = 0
    for k, v in res_map.items():
        kl = str(k).lower()
        if ("meal" in kl) or ("pemmican" in kl) or ("kibble" in kl) or ("survival" in kl and "pack" in kl) or ("paste" in kl and "nutrient" in kl):
            food_items += v
    colonist_count = game_state.get("colonist_count") or len(colonists)
    food_days = round(food_items / (colonist_count * 2), 1) if colonist_count > 0 else None

    med = sum(v for k, v in res_map.items() if "medicine" in str(k).lower())

    snapshot_summary = {
        "day": game_state.get("day"),
        "days_passed": game_state.get("day"),
        "hour": game_state.get("hour"),
        "season": game_state.get("season"),
        "temp": game_state.get("temp"),
        "colonist_count": colonist_count,
        "min_mood": min([c.get("mood") for c in colonists if c.get("mood") is not None], default=None),
        "min_health": min([c.get("health") for c in colonists if c.get("health") is not None], default=None),
        "downed": [c.get("name") for c in colonists if c.get("downed")],
        "alerts": [a.get("label") for a in alerts],
        "resources": res_map,
        "food_days": food_days,
        "medicine_count": med,
        "wealth": game_state.get("wealth"),
        "difficulty": game_state.get("difficulty"),
        "storyteller": game_state.get("storyteller"),
        "biome": game_state.get("biome"),
    }

    situation = sit.build_situation(snapshot_summary, alerts)
    lessons = sit.retrieve(situation, load_lessons(), limit=5)

    return situation, lessons


def build_counselor_prompt(game_state: dict[str, Any], situation: dict[str, Any], lessons: list[dict[str, Any]]) -> str:
    """Build the prompt for the LLM counselor."""
    colonists = game_state.get("colonists", [])
    alerts = game_state.get("alerts", [])
    resources = game_state.get("resources", [])
    letters = game_state.get("letters", [])

    colonist_strs = []
    for col in colonists:
        name = col.get("name", "?")
        health = col.get("health", "?")
        mood = col.get("mood", "?")
        job = col.get("job", "?")
        downed = " DOWNED" if col.get("downed") else ""
        colonist_strs.append(f"  {name}: HP {health}% Mood {mood}% Job: {job}{downed}")

    alert_strs = [f"  {a.get('label', str(a))}" for a in alerts] or ["  None"]
    letter_strs = [f"  {letter.get('label', str(letter))}" for letter in letters] or ["  None"]

    resource_strs = []
    for r in resources:
        if isinstance(r, dict):
            label = r.get("label", r.get("defName", "?"))
            count = r.get("count", "?")
            resource_strs.append(f"  {label}: {count}")

    lesson_strs = []
    for lesson in lessons:
        lesson_strs.append(f"  [{lesson.get('id')}] {lesson.get('title')}: {lesson.get('recommendation')} (conf: {lesson.get('confidence')})")

    prompt = f"""COLONY STATE SUMMARY
Day: {game_state.get('day', '?')} (Hour {game_state.get('hour', '?')})
Season: {game_state.get('season', '?')} | Temp: {game_state.get('temp', '?')}°C
Colony: {game_state.get('colony', '?')} | Wealth: {game_state.get('wealth', '?')}
Biome: {game_state.get('biome', '?')} | Difficulty: {game_state.get('difficulty', '?')} | Storyteller: {game_state.get('storyteller', '?')}

COLONISTS ({len(colonists)}):
{chr(10).join(colonist_strs)}

ALERTS:
{chr(10).join(alert_strs)}

LETTERS:
{chr(10).join(letter_strs)}

RESOURCES:
{chr(10).join(resource_strs) if resource_strs else '  None'}

RESEARCH: {game_state.get('research', 'None')} ({game_state.get('research_progress', 0)}%)

INFRASTRUCTURE:
  Beds: {len(game_state.get('beds', []))}
  Walls: {len(game_state.get('walls', []))}
  Zones: {len(game_state.get('zones', []))}
  Power: {'Yes' if game_state.get('sections_ok', {}).get('power') else 'No'}

SITUATION CLASSIFICATION:
  Phase: {situation.get('phase', '?')}
  Threats: {', '.join(situation.get('threats', [])) or 'None'}
  Resources: {', '.join(situation.get('resources', [])) or 'None'}
  Food days: {situation.get('food_days', '?')}
  Medicine: {situation.get('medicine_count', '?')}

RELEVANT LESSONS:
{chr(10).join(lesson_strs) if lesson_strs else '  None'}

Provide your recommendations as JSON."""
    return prompt


def counselor_mode(game_state: dict[str, Any] | None = None) -> CounselorResponse:
    """Run counselor mode - get recommendations from LLM (advisory only)."""
    if game_state is None:
        game_state = get_game_state_summary()

    situation, lessons = get_situation_and_lessons(game_state)
    prompt = build_counselor_prompt(game_state, situation, lessons)

    try:
        response_text = generate(
            prompt,
            task="daily_advice",
            system=COUNSELOR_SYSTEM_PROMPT,
            temperature=0.3,
        )

        # Parse JSON response
        response_data = json.loads(response_text)
        return CounselorResponse(
            mode=response_data.get("mode", "counselor"),
            reasoning=response_data.get("reasoning", ""),
            recommendations=response_data.get("recommendations", []),
            warnings=response_data.get("warnings", []),
            raw_response=response_text,
        )
    except json.JSONDecodeError as e:
        return CounselorResponse(
            mode="counselor",
            reasoning=f"Failed to parse LLM response: {e}",
            recommendations=[],
            warnings=[f"LLM response was not valid JSON: {e}"],
            raw_response=response_text if 'response_text' in locals() else "",
        )
    except Exception as e:
        return CounselorResponse(
            mode="counselor",
            reasoning=f"LLM error: {e}",
            recommendations=[],
            warnings=[f"LLM call failed: {e}"],
            raw_response="",
        )


def direct_control_mode(game_state: dict[str, Any] | None = None) -> CounselorResponse:
    """Run direct control mode - get executable actions from LLM."""
    if game_state is None:
        game_state = get_game_state_summary()

    situation, lessons = get_situation_and_lessons(game_state)
    prompt = build_counselor_prompt(game_state, situation, lessons)

    try:
        response_text = generate(
            prompt,
            task="daily_advice",
            system=DIRECT_CONTROL_SYSTEM_PROMPT,
            temperature=0.2,
        )

        response_data = json.loads(response_text)
        return CounselorResponse(
            mode="direct_control",
            reasoning=response_data.get("reasoning", ""),
            recommendations=response_data.get("actions", []),
            warnings=response_data.get("warnings", []),
            raw_response=response_text,
        )
    except json.JSONDecodeError as e:
        return CounselorResponse(
            mode="direct_control",
            reasoning=f"Failed to parse LLM response: {e}",
            recommendations=[],
            warnings=[f"LLM response was not valid JSON: {e}"],
            raw_response=response_text if 'response_text' in locals() else "",
        )
    except Exception as e:
        return CounselorResponse(
            mode="direct_control",
            reasoning=f"LLM error: {e}",
            recommendations=[],
            warnings=[f"LLM call failed: {e}"],
            raw_response="",
        )


def execute_direct_actions(actions: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Execute a list of direct control actions via the counselor MCP tools."""
    results = []
    for action in actions:
        tool = action.get("tool")
        arguments = action.get("arguments", {})
        rationale = action.get("rationale", "")

        try:
            if tool == "set_speed":
                result = c.pause() if arguments.get("action") == "pause" else c.resume()
            elif tool == "build":
                result = c.build(arguments["def"], arguments["x"], arguments["z"],
                                arguments.get("stuff"), arguments.get("rot"))
            elif tool == "order_pawn":
                result = c.order(arguments["id"], arguments["targetId"], arguments.get("command"))
            elif tool == "designate":
                result = c.designate(arguments["designator"], arguments["minX"], arguments["minZ"],
                                    arguments["maxX"], arguments["maxZ"])
            elif tool == "set_work_priority":
                result = c.set_priority(arguments["name"], arguments["workType"], arguments["priority"])
            elif tool == "draft":
                result = c.draft(arguments["ids"]) if arguments["action"] == "draft" else c.undraft(arguments["ids"])
            elif tool == "set_research":
                result = c.set_research(arguments["project"])
            elif tool == "assign_building":
                result = c.assign(arguments["pawn"], arguments["building"])
            elif tool == "do_thing_action":
                result = c.do_action(arguments["id"], arguments["label"])
            elif tool == "save_game":
                result = c.save(arguments.get("name"))
            elif tool == "wait_for_event":
                result = c.wait(arguments.get("maxGameHours", 1))
            elif tool == "say":
                result = c.say(arguments["text"])
            elif tool == "manage_gear":
                result = c.equip(arguments["id"], arguments.get("item"), arguments.get("apparel"))
            else:
                result = {"error": f"Unknown tool: {tool}"}

            results.append({
                "tool": tool,
                "arguments": arguments,
                "rationale": rationale,
                "result": result,
                "success": not (isinstance(result, dict) and result.get("error")),
            })
        except Exception as e:
            results.append({
                "tool": tool,
                "arguments": arguments,
                "rationale": rationale,
                "result": {"error": str(e)},
                "success": False,
            })

    return results


def run_counselor_cycle(mode: str = "counselor") -> CounselorResponse:
    """Run a full counselor cycle: get state, analyze, return recommendations."""
    game_state = get_game_state_summary()

    if mode == "direct_control":
        return direct_control_mode(game_state)
    else:
        return counselor_mode(game_state)


if __name__ == "__main__":
    import sys

    mode = sys.argv[1] if len(sys.argv) > 1 else "counselor"
    response = run_counselor_cycle(mode)

    print(f"Mode: {response.mode}")
    print(f"Reasoning: {response.reasoning}")
    print(f"Warnings: {response.warnings}")
    print("Recommendations/Actions:")
    for i, rec in enumerate(response.recommendations, 1):
        print(f"  {i}. [{rec.get('priority', '?')}] {rec.get('action', rec.get('tool', '?'))}: {rec.get('rationale', '')}")
        if rec.get("tool"):
            print(f"     Tool: {rec['tool']}, Args: {rec.get('arguments', {})}")

    if mode == "direct_control" and response.recommendations:
        print("\nExecuting actions...")
        results = execute_direct_actions(response.recommendations)
        for r in results:
            status = "OK" if r["success"] else "FAILED"
            print(f"  {status}: {r['tool']} -> {r['result']}")