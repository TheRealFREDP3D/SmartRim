"""Counselor LLM integration - receives game state, combines with memory/lessons, sends to LLM.

This module implements the counselor mode where the LLM receives a summary of the
game session (game state + stored memory + lessons) and returns either:
1. Recommended course of action (counselor mode - advisory only)
2. Direct control actions to apply (direct control mode)
"""

import json
import os
import uuid
from dataclasses import dataclass
from typing import Any

from smartrim import action_audit, config
from smartrim import counselor as c
from smartrim import registry as capability_registry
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

Available write tools (direct_control only): build, order_pawn, designate, set_speed, set_work_priority, draft, set_research, assign_building, do_thing_action, wait_for_event, say, manage_gear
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


_DIRECT_TOOL_REQUIRED = {
    "build": ("def", "x", "z"),
    "order_pawn": ("id", "targetId"),
    "designate": ("designator", "minX", "minZ", "maxX", "maxZ"),
    "set_speed": ("action",),
    "set_work_priority": ("name", "workType", "priority"),
    "draft": ("action", "ids"),
    "set_research": ("project",),
    "assign_building": ("pawn", "building"),
    "do_thing_action": ("id", "label"),
    "save_game": (),
    "wait_for_event": (),
    "say": ("text",),
    "manage_gear": ("op", "item"),
}


def _direct_tool_call(action) -> tuple[str, dict[str, Any]]:
    """Validate the small direct-control vocabulary and normalize aliases."""
    if not isinstance(action, dict):
        raise ValueError("action must be an object")
    tool = action.get("tool")
    if tool not in _DIRECT_TOOL_REQUIRED:
        raise ValueError(f"unknown direct-control tool: {tool!r}")
    raw = action.get("arguments") or {}
    if not isinstance(raw, dict):
        raise ValueError("arguments must be an object")
    args = dict(raw)
    if tool == "manage_gear" and "name" not in args and "id" in args:
        args["name"] = args.pop("id")
    if tool == "manage_gear":
        args.setdefault("name", args.get("id"))
    required = list(_DIRECT_TOOL_REQUIRED[tool])
    if tool == "manage_gear":
        required.append("name")
    missing = [key for key in required if key not in args or args[key] is None]
    if missing:
        raise ValueError(f"missing arguments for {tool}: {', '.join(missing)}")
    if tool == "set_speed" and args["action"] not in (
        "pause", "unpause", "normal", "fast", "fastest"
    ):
        raise ValueError(f"invalid set_speed action: {args['action']!r}")
    if tool == "draft" and args["action"] not in ("draft", "undraft"):
        raise ValueError(f"invalid draft action: {args['action']!r}")
    if tool == "wait_for_event":
        args.setdefault("maxGameHours", 1)
        args.setdefault("pause", "always")
        if args["pause"] not in ("always", "never", "major"):
            raise ValueError(f"invalid wait_for_event pause mode: {args['pause']!r}")
    return str(tool), args


def _direct_result_succeeded(result) -> bool:
    if not isinstance(result, dict):
        return bool(result)
    if result.get("dry_run") or result.get("blocked"):
        return False
    return not (
        result.get("error") or result.get("ok") is False or result.get("success") is False
    )


def execute_direct_actions(
    actions: list[dict[str, Any]],
    *,
    client=None,
    registry=None,
    observe_only: bool | None = None,
    current_day=None,
) -> list[dict[str, Any]]:
    """Execute direct-control actions through the registry and safety gates.

    Every action is gated independently so a human action or pause that appears
    during a multi-action LLM plan stops the remaining writes.
    """
    from smartrim.reflex_actor import autonomous_action_block_reason

    if observe_only is None:
        observe_only = os.getenv("OBSERVE_ONLY", "0") == "1"
    reg = registry if registry is not None else capability_registry.get_default()
    results = []
    for action in actions:
        tool = action.get("tool") if isinstance(action, dict) else None
        arguments = action.get("arguments", {}) if isinstance(action, dict) else {}
        rationale = action.get("rationale", "") if isinstance(action, dict) else ""
        skipped_reason = None
        correlation_id = uuid.uuid4().hex[:12]
        result = None
        try:
            tool, args = _direct_tool_call(action)
            arguments = args
            skipped_reason = autonomous_action_block_reason(observe_only, current_day)
            if skipped_reason == "dry_run":
                result = {
                    "dry_run": True,
                    "tool": tool,
                    "arguments": args,
                    "actor": "counselor-direct-control",
                    "correlation_id": correlation_id,
                }
            elif skipped_reason:
                result = {
                    "error": skipped_reason,
                    "blocked": True,
                    "tool": tool,
                    "arguments": args,
                    "actor": "counselor-direct-control",
                    "correlation_id": correlation_id,
                }
            elif reg is None:
                skipped_reason = "registry_unavailable"
                result = {"error": skipped_reason, "tool": tool, "blocked": True}
            elif tool == "build":
                def gated_call(tool_name, tool_args=None, _correlation_id=correlation_id):
                    tool_args = tool_args or {}
                    reason = autonomous_action_block_reason(observe_only, current_day)
                    if reason:
                        return {
                            "error": reason,
                            "blocked": True,
                            "tool": tool_name,
                            "arguments": tool_args,
                        }
                    return reg.dispatch(
                        tool_name,
                        tool_args,
                        actor="counselor-direct-control",
                        client=client,
                        correlation_id=_correlation_id,
                    )

                # Preserve construction verification/cancellation while routing
                # every secondary read/write through the same gate.
                result = c.build(
                    args["def"],
                    args["x"],
                    args["z"],
                    stuff=args.get("stuff"),
                    rotation=args.get("rot"),
                    call=gated_call,
                )
            else:
                result = reg.dispatch(
                    tool,
                    args,
                    actor="counselor-direct-control",
                    client=client,
                    correlation_id=correlation_id,
                )
            if isinstance(result, dict) and result.get("dry_run"):
                skipped_reason = "dry_run"
            elif isinstance(result, dict) and result.get("blocked"):
                skipped_reason = str(result.get("error") or "blocked")
        except Exception as e:
            result = {"error": str(e), "tool": tool}
            skipped_reason = "invalid_action"

        if skipped_reason and not (isinstance(result, dict) and result.get("audited")):
            action_audit.record_action(
                tool=tool,
                arguments=arguments,
                result=result,
                actor="counselor-direct-control",
                correlation_id=correlation_id,
                dry_run=skipped_reason == "dry_run",
                executed=False,
            )
        results.append({
            "tool": tool,
            "arguments": arguments,
            "rationale": rationale,
            "result": result,
            "success": skipped_reason is None and _direct_result_succeeded(result),
            "skipped_reason": skipped_reason,
            "correlation_id": correlation_id,
        })

    return results


def prepare_direct_control(client=None, registry=None):
    """Build the injected runtime used by CLI/module direct-control entry points."""
    from smartrim.mcp_client import McpClient

    client = client or McpClient(config.MCP_URL, delay=config.MCP_DELAY)
    reg = registry if registry is not None else capability_registry.bootstrap(client)
    active = config.read_active_run()
    observe_only = bool(active.get("observe_only")) if active else (
        os.getenv("OBSERVE_ONLY", "0") == "1"
    )
    conditions = c.conditions() or {}
    current_day = conditions.get("date") if isinstance(conditions, dict) else None
    return {
        "client": client,
        "registry": reg,
        "observe_only": observe_only,
        "current_day": current_day,
    }


def run_counselor_cycle(mode: str = "counselor") -> CounselorResponse:
    """Run a full counselor cycle: get state, analyze, return recommendations."""
    game_state = get_game_state_summary()

    if mode == "direct_control":
        return direct_control_mode(game_state)
    else:
        return counselor_mode(game_state)


def main(argv=None) -> int:
    import sys

    argv = sys.argv[1:] if argv is None else argv
    mode = argv[0] if argv else "counselor"
    if mode not in ("counselor", "direct_control"):
        print("Usage: python -m smartrim.counselor_llm [counselor|direct_control]")
        return 2
    runtime = prepare_direct_control() if mode == "direct_control" else {}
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
        print("\nApplying actions...")
        results = execute_direct_actions(response.recommendations, **runtime)
        for r in results:
            status = "OK" if r["success"] else "SKIPPED/FAILED"
            reason = f" ({r['skipped_reason']})" if r.get("skipped_reason") else ""
            print(f"  {status}: {r['tool']}{reason} -> {r['result']}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
