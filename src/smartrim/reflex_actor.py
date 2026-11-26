"""Layer 2 reflex actor: whitelisted, guarded, audited in-game actions.

Consumes alerts (from ``monitor.run_reflex_checks``), a situation
(``situation.build_situation``) and game state (``counselor.game_state``), and
issues whitelisted state changes via ``counselor``. Ships in
``dry_run: true`` by default: no MCP write calls, audit records written to
``runtime/<run>/actions.jsonl``, intent logged via ``counselor.say``.

Safety order per action:
REFLEX_KILL -> REFLEX_PAUSE (one in-game day) -> REFLEX_LOCK (OS file lock) ->
human-action window (60s) -> capability policy (forbid/dry-run) -> preconditions
-> dry-run -> say intent -> execute -> audit record. The monitor's ``advice_log``
and ``auto_pauses`` counters are never touched; outcomes are closed by reusing
``outcomes._close_advice``.
"""

import json
import os
import re
import uuid
from contextlib import suppress
from datetime import datetime, timedelta

from smartrim import config, counselor, situation
from smartrim import recipes as capability_recipes
from smartrim import registry as capability_registry
from smartrim.action_controls import human_recent
from smartrim.config import UNSET_RUN_ID
from smartrim.file_lock import FileLock
from smartrim.logging_config import get_logger
from smartrim.reflex_preconditions import PRECONDITIONS

try:
    from smartrim import outcomes
except ImportError:  # pragma: no cover - outcomes always present in this repo
    outcomes = None

logger = get_logger(__name__)

# Control files live in runtime/control so the CLI can find them without a run id.
# Per-run audit ledgers live in runtime/<run_id>/. None means "resolve from config".
ACTIONS_FILE: str | None = None
HUMAN_ACTION_FILE: str | None = None
REFLEX_LOCK_FILE: str | None = None
REFLEX_PAUSE_FILE: str | None = None
REFLEX_ACTIONS_FILE: str = config.REFLEX_ACTIONS_FILE


def _actions_file() -> str | None:
    return ACTIONS_FILE or config.actions_file(create=True)


def _human_action_file() -> str | None:
    return HUMAN_ACTION_FILE or config.HUMAN_ACTION_FILE


def _lock_file() -> str:
    return REFLEX_LOCK_FILE or config.REFLEX_LOCK_FILE


def _pause_file() -> str:
    return REFLEX_PAUSE_FILE or config.REFLEX_PAUSE_FILE

ENV_KILL = "REFLEX_KILL"
ENV_DRY_RUN = "REFLEX_DRY_RUN"
ENV_PAUSE = "REFLEX_PAUSE"

# How long an action that already ran for the same situation stays quiet. Keeps
# idempotent maintain-actions from repeating their in-game say every poll.
ATTEMPT_COOLDOWN_SECONDS = int(os.getenv("REFLEX_COOLDOWN_SECONDS", "600"))

EXECUTE_ACTIONS = (
    "draft_and_focus_fire", "designate_firefighting", "assign_beds",
    "rescue_downed", "prioritize_treatment", "ensure_food_supply",
    "set_research_project", "ensure_beds", "ensure_walls",
    "ensure_stockpile", "ensure_power", "equip_weapon",
    "ensure_work_types",
)

FOOD_CROPS = ("rice", "potato", "corn", "pumpkin")


def _env_flag(name, default="1"):
    return os.getenv(name, default) == "1"


def pause_active(path=None, current_day=None) -> bool:
    """Whether the one-in-game-day reflex pause currently blocks actions.

    Missing means not paused. Malformed state fails closed. A day roll clears
    only the exact record that was read, so a concurrent resume/pause cannot be
    accidentally removed.
    """
    path = path or config.REFLEX_PAUSE_FILE
    if os.getenv(ENV_PAUSE, "1") == "0":
        return False
    if not os.path.exists(path):
        return False
    try:
        with open(path, encoding="utf-8") as f:
            data = json.load(f)
    except (OSError, json.JSONDecodeError):
        return True
    if not isinstance(data, dict):
        return True
    day = data.get("day")
    if day is None:
        return True
    if current_day is not None and str(day) != str(current_day):
        try:
            with open(path, encoding="utf-8") as f:
                current_data = json.load(f)
            if isinstance(current_data, dict) and current_data == data:
                with suppress(OSError):
                    os.remove(path)
                return False
            return True
        except (OSError, json.JSONDecodeError):
            return True
    return True


def autonomous_action_block_reason(observe_only=False, current_day=None) -> str | None:
    """Shared fail-closed gate for non-reflex autonomous write paths.

    Direct control intentionally uses stricter boolean parsing than the legacy
    reflex helper: only an explicit ``0`` enables live execution. Unknown or
    misspelled values keep the action blocked.
    """
    if observe_only:
        return "observe_only"
    if os.getenv(ENV_KILL, "1") != "0":
        return "kill_switch"
    if os.getenv(ENV_PAUSE, "1") != "0" and pause_active(current_day=current_day):
        return "paused"
    if human_recent():
        return "human_action"
    if os.getenv(ENV_DRY_RUN, "1") != "0":
        return "dry_run"
    return None


def _now():
    return datetime.now().isoformat()


def _load_yaml_file(path):
    """Load a YAML file, falling back to a small built-in parser when PyYAML is unavailable."""
    try:
        import yaml  # type: ignore

        with open(path, encoding="utf-8") as f:
            return yaml.safe_load(f)
    except ImportError:
        pass
    except (OSError, yaml.YAMLError):
        return None
    with open(path, encoding="utf-8") as f:
        return _parse_simple_yaml(f.read())


def _parse_simple_yaml(text):
    """Minimal indentation-based parser for the reflex capability subset.

    Handles scalar mappings, inline lists ([a, b]), and block lists (- item)
    with nested mappings. Enough for the v1 whitelist schema.
    """

    def parse_scalar(raw):
        raw = raw.strip()
        if (raw.startswith('"') and raw.endswith('"')) or (
            raw.startswith("'") and raw.endswith("'")
        ):
            return raw[1:-1]
        return raw

    def parse_inline_list(raw):
        raw = raw.strip()
        if raw.startswith("[") and raw.endswith("]"):
            inner = raw[1:-1].strip()
            if not inner:
                return []
            return [parse_scalar(item) for item in inner.split(",")]
        return [parse_scalar(raw)]

    lines = [
        (len(line) - len(line.lstrip(" ")), line.rstrip())
        for line in text.splitlines()
        if line.strip() and not line.lstrip(" ").startswith("#")
    ]

    def parse_block(start_index, indent):
        """Parse a mapping or list block at ``indent`` starting at lines[start_index]."""
        if start_index >= len(lines):
            return {}, start_index
        first_indent, first_line = lines[start_index]
        if first_indent != indent or first_line.lstrip().startswith("- "):
            return parse_list_block(start_index, indent)
        mapping = {}
        index = start_index
        while index < len(lines):
            cur_indent, line = lines[index]
            if cur_indent != indent:
                break
            key, sep, value = line.partition(":")
            if not sep:
                break
            key = key.strip()
            value = value.strip()
            index += 1
            if value:
                mapping[key] = parse_inline_list(value) if value.startswith("[") else parse_scalar(value)
            else:
                # Nested block: list or mapping at deeper indent.
                if index < len(lines) and lines[index][0] > indent:
                    if lines[index][1].lstrip().startswith("- "):
                        child, index = parse_list_block(index, lines[index][0])
                    else:
                        child, index = parse_block(index, lines[index][0])
                    mapping[key] = child
        return mapping, index

    def parse_list_block(start_index, indent):
        items = []
        index = start_index
        while index < len(lines):
            cur_indent, line = lines[index]
            if cur_indent != indent or not line.lstrip().startswith("- "):
                break
            body = line.lstrip()[2:].strip()
            index += 1
            if ":" in body:
                key, _, value = body.partition(":")
                item = {key.strip(): parse_inline_list(value) if value.startswith("[") else parse_scalar(value)}
                if index < len(lines) and lines[index][0] > indent:
                    child_indent = lines[index][0]
                    if lines[index][1].lstrip().startswith("- "):
                        child, index = parse_list_block(index, child_indent)
                    else:
                        child, index = parse_block(index, child_indent)
                    item.update(child)
                items.append(item)
            else:
                items.append(parse_inline_list(body)[0] if body.startswith("[") else parse_scalar(body))
                while index < len(lines) and lines[index][0] > indent:
                    if lines[index][1].lstrip().startswith("- "):
                        child, index = parse_list_block(index, lines[index][0])
                        items.append(child)
                    else:
                        child, index = parse_block(index, lines[index][0])
                        items.append(child)
        return items, index

    data, _ = parse_block(0, 0)
    return data


class ReflexAction:
    """One whitelisted reflex action loaded from memory/capabilities/reflex.yaml."""

    def __init__(self, aid, action_type, label_contains=None, category=None,
                 dry_run=True, kill_switch_env=ENV_KILL, preconditions=None,
                 tools=None, cooldown_key=None):
        self.id = aid
        self.action_type = action_type
        self.label_contains = list(label_contains or [])
        self.category = category
        self.dry_run = bool(dry_run)
        self.kill_switch_env = kill_switch_env
        self.preconditions = list(preconditions or [])
        # Game tools this action reaches for; checked against the registry policy.
        self.tools = list(tools or [])
        # Two whitelist entries can describe ONE situation (the synthesized
        # "no beds" gap and the game's own "Need colonist beds" alert). Without
        # a shared cooldown key they are separate situations to the cooldown, so
        # both fire seconds apart and the recipe builds the same beds twice -
        # six beds for three colonists.
        self.cooldown_key = str(cooldown_key or "")

    def matches(self, alert):
        """True if this action's alert_match matches the alert (label/category)."""
        if not isinstance(alert, dict):
            return False
        text = " ".join(str(alert.get(k) or "") for k in ("label", "message")).lower()
        if self.label_contains and not any(
            kw.lower() in text for kw in self.label_contains
        ):
            return False
        return not (
            self.category is not None
            and alert.get("category") != self.category
        )

    def precondition_fns(self):
        return [PRECONDITIONS[name] for name in self.preconditions if name in PRECONDITIONS]


def load_reflex_actions(path=REFLEX_ACTIONS_FILE):
    """Load the whitelist from disk. Empty list when the file is missing/invalid."""
    try:
        data = _load_yaml_file(path)
    except (OSError, ValueError):
        data = None
    actions = []
    if not isinstance(data, dict):
        return actions
    for item in data.get("reflex_actions") or []:
        if not isinstance(item, dict):
            continue
        am = item.get("alert_match") or {}
        actions.append(
            ReflexAction(
                aid=item.get("id", ""),
                action_type=item.get("action_type", ""),
                label_contains=list(am.get("label_contains") or []),
                category=am.get("category"),
                dry_run=bool(item.get("dry_run", True)),
                kill_switch_env=item.get("kill_switch_env", ENV_KILL),
                preconditions=list(item.get("preconditions") or []),
                tools=list(item.get("tools") or []),
                cooldown_key=item.get("cooldown_key"),
            )
        )
    return actions


def _read_jsonl(path):
    if not path or not os.path.exists(path):
        return []
    out = []
    with open(path, encoding="utf-8") as f:
        for line in f:
            line = line.strip()
            if not line:
                continue
            try:
                out.append(json.loads(line))
            except json.JSONDecodeError:
                continue
    return out


def _write_jsonl(path, records):
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, "w", encoding="utf-8") as f:
        f.writelines(json.dumps(rec, default=str) + "\n" for rec in records)


def _append_jsonl(path, record):
    if not path:
        return
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, "a", encoding="utf-8") as f:
        f.write(json.dumps(record, default=str) + "\n")


def _alert_id(alert):
    if not isinstance(alert, dict):
        return "unknown"
    return f"{alert.get('category','')}|{alert.get('label') or alert.get('message') or ''}"


def _incident_key(alert):
    """Stable identity for one continuous appearance of an alert."""
    if not isinstance(alert, dict):
        return _normalized_alert_id(_alert_id(alert))
    explicit = alert.get("id") or alert.get("alertId") or alert.get("letterId")
    if explicit is not None:
        return f"id:{explicit}"
    return _normalized_alert_id(_alert_id(alert))


_NUMBERS = re.compile(r"\d+(?:\.\d+)?")


def _normalized_alert_id(alert_id):
    """Collapse volatile counts so 'Food stock low (17 units)' matches '(12 units)'."""
    return _NUMBERS.sub("#", str(alert_id or "").lower()).strip()


def _with_alert(game_state, alert):
    """Return a game_state whose alerts include the alert that triggered the action.

    The monitor derives some alerts itself (food stock, mood, medicine) instead of
    reading them from the game, so they never appear in ``game_state['alerts']``.
    Preconditions must still see them, otherwise an action matches its alert but
    fails its own precondition over and over.
    """
    if not isinstance(game_state, dict):
        return {"alerts": [alert]}
    alerts = list(game_state.get("alerts") or [])
    alerts.append(alert)
    return {**game_state, "alerts": alerts}


def _default_recipe_runner(recipe_id):
    """Production recipe transport; simulations/tests inject their own runner."""
    return capability_recipes.run_recipe_id(recipe_id, actor="reflex")


class ReflexActor:
    """Evaluate and execute whitelisted reflex actions."""

    def __init__(self, run_id=None, actions_path=None,
                 actions_file=None, human_action_file=None,
                 lock_file=None, pause_file=None,
                 counselor_mod=None, recipe_runner=None):
        self.run_id = run_id or os.getenv("RUN_ID", UNSET_RUN_ID)
        self.actions_path = actions_path or REFLEX_ACTIONS_FILE
        self.actions_file = actions_file or _actions_file()
        self.human_action_file = human_action_file or _human_action_file()
        self.lock_file = lock_file or _lock_file()
        self.pause_file = pause_file or _pause_file()
        self._file_lock = FileLock(self.lock_file)
        self.counselor = counselor_mod or counselor
        # Resolves a recipe id to a run result dict. Simulation callers (replay,
        # tests, tools) must inject an in-memory runner; production deliberately
        # has no pytest-specific behavior.
        self.recipe_runner = recipe_runner or _default_recipe_runner
        self.actions = load_reflex_actions(self.actions_path)
        # Why the last execute failed/no-op; recorded in the audit trail.
        self.last_error: str | None = None
        self.last_recipe_runs: list[dict] = []
        # (alert_id, action, reason) refusals already in the ledger, so a
        # refusal is audited on the transition rather than on every poll.
        self._refusal_seen: set[tuple] = set()
        self._active_incidents: set[str] = set()

    def rebind_run(self, run_id):
        """Point the actor at a run the monitor allocated *after* import.

        The actions audit path is resolved at import time from the active-run
        pointer, which still names the previous run, so without this the actor
        records this run's actions into the previous run's directory.
        """
        self.run_id = run_id
        self.actions_file = _actions_file()
        return self.actions_file

    # --- guards ---------------------------------------------------------

    def _paused(self, current_day):
        return pause_active(self.pause_file, current_day)

    def _acquire_lock(self):
        return self._file_lock.acquire()

    def _release_lock(self):
        self._file_lock.release()

    def _human_recent(self):
        return human_recent(self.human_action_file)

    def _dry_run(self, action):
        """True when this action must not touch the game.

        The env flag is a global override (default on); the per-action flag from
        the whitelist is the second, independent gate. Honoring ``action.dry_run``
        is what makes "this one ships dry" mean something when the operator has
        set REFLEX_DRY_RUN=0 for the live actions.
        """
        return _env_flag(ENV_DRY_RUN, "1") or bool(action.dry_run)

    def _policy_decision(self, action):
        """Check the action's declared tools against the capability policy.

        Returns ``(policy, tool)`` for the strictest verdict, or ``(None, None)``
        when every declared tool may run live. With no registry loaded (tests,
        offline runs) the action's own ``dry_run`` flag remains authoritative.
        """
        reg = capability_registry.get_default()
        if reg is None or not action.tools:
            return None, None
        verdict = None
        verdict_tool = None
        for name in action.tools:
            policy = reg.policy_for(name)
            if policy == capability_registry.POLICY_FORBID:
                return policy, name
            if policy == capability_registry.POLICY_DRY:
                verdict, verdict_tool = policy, name
        return verdict, verdict_tool

    def _preconditions_pass(self, action, game_state):
        unknown = [name for name in action.preconditions
                   if name not in PRECONDITIONS]
        if unknown:
            # Fail closed. Dropping the unknown name made all([]) True, so a
            # typo in reflex.yaml removed the guard instead of blocking the
            # action — with no way to notice.
            logger.warning(
                "reflex action %s has unknown preconditions %s; not firing",
                action.id, ", ".join(unknown))
            return False
        return all(fn(game_state) for fn in action.precondition_fns())

    def _already_acted(self, alert_id, action_type, incident_key=None):
        """True if this continuous incident already executed the action.

        A resolution row closes the incident, so a later alert with the same
        label/id is eligible again. Failed and dry-run attempts never dedupe.
        """
        needle = incident_key or _normalized_alert_id(alert_id)
        acted = False
        for rec in _read_jsonl(self.actions_file):
            if rec.get("run_id") not in (None, self.run_id):
                continue
            row_key = rec.get("incident_key") or _normalized_alert_id(rec.get("alert_id"))
            if row_key != needle:
                continue
            if rec.get("incident_resolved"):
                acted = False
            elif rec.get("action") == action_type and rec.get("executed") is True:
                acted = True
        return acted

    def _in_cooldown(self, alert_id, action_type, cooldown_key=None,
                     incident_key=None):
        """True if this incident executed the action inside the cooldown.

        Refusals, dry-runs, and failed attempts never start a cooldown. A
        resolution row clears the previous incident's cooldown as well.
        """
        if ATTEMPT_COOLDOWN_SECONDS <= 0:
            return False
        needle = incident_key or _normalized_alert_id(cooldown_key or alert_id)
        cutoff = datetime.now() - timedelta(seconds=ATTEMPT_COOLDOWN_SECONDS)
        cooling = False
        for rec in _read_jsonl(self.actions_file):
            if rec.get("run_id") not in (None, self.run_id):
                continue
            row_key = rec.get("incident_key") or _normalized_alert_id(
                rec.get("cooldown_key") or rec.get("alert_id")
            )
            if row_key != needle:
                continue
            if rec.get("incident_resolved"):
                cooling = False
                continue
            if rec.get("action") != action_type or rec.get("executed") is not True:
                continue
            try:
                when = datetime.fromisoformat(str(rec.get("timestamp")))
            except (TypeError, ValueError):
                continue
            if when >= cutoff:
                cooling = True
        return cooling

    # --- say / execute --------------------------------------------------

    def _draftable_colonists(self, game_state):
        out = []
        for c in _colonists(game_state):
            if not isinstance(c, dict):
                continue
            if c.get("downed"):
                continue
            job = str(c.get("job", "")).lower()
            if "sleep" in job or "rest" in job:
                continue
            health = c.get("health")
            if health is not None and health <= 0:
                continue
            if c.get("drafted") is True:
                continue
            out.append(c)
        return out

    def _say_intent(self, action, alert, game_state):
        label = alert.get("label") or alert.get("message") or ""
        at = action.action_type
        if at == "draft_and_focus_fire":
            names = [c.get("name", "?") for c in self._draftable_colonists(game_state)]
            return f"SmartRim: drafting {', '.join(names)} to focus fire ({label})"
        if at == "designate_firefighting":
            return f"SmartRim: fire alert ({label}) — designate firefighting; no fire cell in alert"
        if at == "assign_beds":
            unassigned = sum(
                1 for c in _colonists(game_state)
                if isinstance(c, dict) and not c.get("bed_id") and not c.get("bed")
            )
            return f"SmartRim: {unassigned} unassigned colonist(s) — assign beds ({label})"
        if at == "ensure_beds":
            return f"SmartRim: no beds on map ({label}) — building beds near the colony"
        if at == "ensure_walls":
            return f"SmartRim: no walls on map ({label}) — building a choke line near the colony"
        if at == "ensure_stockpile":
            return f"SmartRim: no stockpile zone ({label}) — designating one near the colony"
        if at == "ensure_power":
            return f"SmartRim: no power grid ({label}) — placing a fueled generator"
        if at == "ensure_food_supply":
            return f"SmartRim: food low ({label}) — checking rice zone and cooking bill"
        if at == "equip_weapon":
            return f"SmartRim: combatant unarmed ({label}) — arming them from the colony's weapons"
        if at == "set_research_project":
            return f"SmartRim: no research selected ({label}) — picking a project"
        return f"SmartRim: reflex {at} ({label})"

    def _execute(self, action, game_state):
        at = action.action_type
        self.last_error = None
        self.last_recipe_runs = []
        try:
            if at == "draft_and_focus_fire":
                ok = self._exec_draft(game_state)
            elif at == "designate_firefighting":
                ok = self._exec_firefighting(game_state)
            elif at == "assign_beds":
                ok = self._exec_assign_beds(game_state)
            elif at == "rescue_downed":
                ok = self._exec_rescue_downed(game_state)
            elif at == "prioritize_treatment":
                ok = self._exec_prioritize_treatment(game_state)
            elif at == "ensure_food_supply":
                ok = self._exec_ensure_food_supply(game_state)
            elif at == "set_research_project":
                ok = bool(self.counselor.ensure_research_project())
            elif at == "ensure_beds":
                ok = self._exec_ensure_beds(game_state)
            elif at == "ensure_walls":
                ok = self._exec_ensure_walls(game_state)
            elif at == "ensure_stockpile":
                ok = self._exec_ensure_stockpile(game_state)
            elif at == "ensure_power":
                ok = self._exec_ensure_power(game_state)
            elif at == "equip_weapon":
                ok = self._exec_equip_weapon(game_state)
            elif at == "ensure_work_types":
                ok = self._exec_ensure_work_types(game_state)
            else:
                ok = False
                self.last_error = f"no executor for {at}"
        except Exception as e:  # pragma: no cover - defensive
            logger.error("reflex execute %s failed: %s", at, e)
            self.last_error = f"{at} raised: {e}"
            return False
        if not ok and self.last_error is None:
            self.last_error = f"{at} returned false"
        return ok

    # --- colony infrastructure -------------------------------------------

    def _run_recipe_detail(self, recipe_id):
        """Run a recipe and return (ok, detail) with the dry-run policy enforced."""
        run = self.recipe_runner(recipe_id)
        self.last_recipe_runs.append(run)
        ok = bool(run.get("ok"))
        detail = run.get("detail") or f"recipe {recipe_id} made no change"
        if ok and not run.get("executed"):
            return False, f"recipe {recipe_id} is dry-run by policy"
        return ok, detail

    def _exec_ensure_beds(self, game_state):
        """Build a bedroom for every colonist without one: walls, a door, a bed."""
        ok, detail = self._run_recipe_detail("ensure-beds")
        if not ok:
            self.last_error = detail
        return ok

    def _exec_ensure_work_types(self, game_state):
        """Give every colonist the work priorities they can actually perform.

        An "N colonists idle" alert is usually this: Crashlanded randomises the
        work tab and the colony runs in schedule mode ("Anything" for working
        hours), so a pawn with Construction at 0 never touches a blueprint. The
        advice to "enable Smithing on a colonist" had nothing behind it until now.
        """
        from smartrim import work_types

        colonists = [c for c in _colonists(game_state) if isinstance(c, dict)]
        ok, detail, _count = work_types.ensure_work_types(colonists or None)
        self.last_error = None if ok else detail
        return ok

    def _exec_ensure_walls(self, game_state):
        """Place a choke wall/sandbag line when the colony has no defense at all."""
        ok, detail = self._run_recipe_detail("ensure-walls")
        if not ok:
            self.last_error = detail
        return ok

    def _exec_ensure_stockpile(self, game_state):
        """Storage: an indoor room to keep things in, and a freezer to keep food.

        Items left outdoors deteriorate, so the stockpile is a real ROOM (walls
        and a door) with the zone inside. Food belongs in a freezer, so the same
        reflex puts that room up too - it defers itself until the cooler and a
        power net exist, which is the honest answer on day 1.
        """
        ok, detail = self._run_recipe_detail("ensure-stockpile")
        freezer_ok, freezer_detail = self._ensure_freezer()
        if freezer_detail:
            ok = ok or freezer_ok
            detail = "; ".join(part for part in (detail, freezer_detail) if part)
        if not ok:
            self.last_error = detail
        return ok

    def _exec_ensure_power(self, game_state):
        """Place a generator, because power does not need research.

        A fueled generator and a wind turbine are both unlocked from the start;
        only *storage* (the battery) is a research unlock. The old deferral -
        "power grid requires research + manual layout" - was simply wrong, and
        the colony sat in the dark with a stockpile full of unfired campfires.

        A fueled generator goes first: it is the one producer with no placement
        rule, so it succeeds on ordinary ground (the turbine needs a long clear
        wind path the sidecar cannot guarantee without a survey).
        """
        result = self.counselor.power()
        nets = []
        if isinstance(result, dict) and "error" not in result:
            nets = result.get("nets") or result.get("grids") or result.get("powerGrids") or []
        if nets:
            self.last_error = "power net already exists"
            return False
        ok, detail = self._run_recipe_detail("ensure-power")
        if not ok:
            self.last_error = detail
        return ok

    def _exec_equip_weapon(self, game_state):
        """Arm an unarmed fighter with a real weapon from the map.

        The game's alert names no pawn and ``list_colonists`` carries no gear,
        so this reads each colonist's equipped weapon from ``get_pawn`` (the one
        read that has it), then orders a real walk-over pickup by ThingID.
        Never invents a defName: "weapon" or "steel longsword" are not defs and
        manage_gear rejects them (that is why the planner's equip task failed).
        """
        colonists = [c for c in _colonists(game_state) if isinstance(c, dict)]
        if not colonists:
            self.last_error = "no colonists to arm"
            return False
        unarmed = []
        for colonist in colonists:
            if colonist.get("downed"):
                continue
            if "violence" in str(colonist.get("incapableOf") or "").lower():
                continue
            if not self.counselor.pawn_weapon(colonist.get("id")):
                unarmed.append(colonist)
        if not unarmed:
            self.last_error = "every combat-capable colonist already has a weapon"
            return False
        weapons = self.counselor.ground_weapons()
        if not weapons:
            # Say what a human must do instead of silently doing nothing.
            self.counselor.say(
                "SmartRim: combatant unarmed and no weapon on the map - craft a "
                "bow at a crafting spot or buy one from a trader")
            self.last_error = "no weapon on the map to equip (craft or buy one)"
            return False
        # One weapon per unarmed fighter, in pawn order: arming only the first
        # left two colonists fighting bare-handed while the alert stayed up.
        armed = 0
        spare = list(weapons)
        for pawn in unarmed:
            if not spare:
                break
            weapon = spare.pop(0)
            result = self.counselor.equip_weapon(
                pawn.get("id"), weapon.get("id") or weapon.get("def"))
            if _is_mcp_error(result):
                self.last_error = f"manage_gear failed: {result.get('error')}"
                continue
            armed += 1
        if not armed:
            return False
        # Every fighter got a weapon, or the map ran out: both are outcomes the
        # audit can show without pretending the alert was fully answered.
        self.last_error = (None if not spare else
                           "weapon ran out before every fighter was armed")
        return True

    def _exec_ensure_work_types(self, game_state):
        """Give every colonist the work priorities they can actually perform.

        An "N colonists idle" alert is usually this: Crashlanded randomises the
        work tab and the colony runs in schedule mode ("Anything" for working
        hours), so a pawn with Construction at 0 never touches a blueprint. The
        advice to "enable Smithing on a colonist" had nothing behind it until now.
        """
        from smartrim import work_types

        colonists = [c for c in _colonists(game_state) if isinstance(c, dict)]
        ok, detail, _count = work_types.ensure_work_types(colonists or None)
        if not ok:
            self.last_error = detail
        else:
            self.last_error = None
        return ok

    def _exec_assign_beds(self, game_state):
        """Assign every free bed to a colonist who has none.

        The alert says "assign manually" only because the sidecar used to read no
        bed owner. ``assign_building``'s candidate list is the mapping, and
        pairing a pawn with a free bed is an order the colonists carry out -
        which is the difference between advice and an action.
        """
        pairs = self.counselor.unassigned_colonists_ready_for_beds()
        if not pairs:
            self.last_error = "no free bed paired with an unassigned colonist"
            return False
        assigned = 0
        for colonist, bed_id in pairs:
            if self.counselor.assign_bed(bed_id, colonist.get("id")):
                assigned += 1
                continue
            logger.warning("assign_building refused %s -> %s", colonist.get("name"), bed_id)
        if not assigned:
            self.last_error = "assign_building refused every pairing"
            return False
        return True

    def _exec_rescue_downed(self, game_state):
        """Order an able colonist to rescue each downed colonist."""
        colonists = [c for c in _colonists(game_state) if isinstance(c, dict)]
        downed = [c for c in colonists if c.get("downed")]
        able = [
            c for c in colonists
            if not c.get("downed") and not c.get("drafted")
            and str(c.get("job", "")).lower().find("sleep") < 0
        ]
        if not downed or not able:
            return False
        rescuer = able[0]
        rescuer_id = rescuer.get("id") or rescuer.get("name")
        ok = True
        for target in downed:
            target_id = target.get("id") or target.get("name")
            result = self.counselor.order(rescuer_id, target_id, "Rescue")
            ok = ok and not _is_mcp_error(result)
        return ok

    def _exec_prioritize_treatment(self, game_state):
        """Put the best medic on doctoring at priority 1 when someone is hurt."""
        colonists = [c for c in _colonists(game_state) if isinstance(c, dict)]
        wounded = [
            c for c in colonists
            if not c.get("downed") and c.get("health") is not None and c.get("health") < 100
        ]
        if not wounded:
            return False

        def medicine_skill(colonist):
            best = -1
            for skill in colonist.get("topSkills") or []:
                match = re.search(r"Medicine\s+(\d+)", str(skill))
                if match:
                    best = max(best, int(match.group(1)))
            return best

        able = [c for c in colonists if not c.get("downed")]
        if not able:
            return False
        medic = max(able, key=medicine_skill)
        result = self.counselor.set_priority(medic.get("name") or medic.get("id"), "Doctor", 1)
        return not _is_mcp_error(result)

    def _exec_ensure_food_supply(self, game_state):
        """Make sure food is actually being produced: a food crop plus a cooking bill.

        On failure, ``self.last_error`` carries the precise reason (e.g.
        "no campfire or stove found") so the audit trail shows *why*.
        """
        zones_result = self.counselor.zones()
        if isinstance(zones_result, dict) and "error" in zones_result:
            self.last_error = f"list_zones failed: {zones_result['error']}"
            return False

        self.last_error = None
        zone_list = counselor._zone_list(zones_result)
        acted = False
        reasons = []
        food_zone = any(
            isinstance(zone, dict)
            and zone.get("kind") == "growing"
            and any(crop in str(zone.get("plant") or "").lower() for crop in FOOD_CROPS)
            for zone in zone_list
        )
        if not food_zone:
            ok, detail = _as_ok_detail(self.counselor.start_food_zone())
            reasons.append(detail)
            acted = ok or acted
        else:
            reasons.append("food growing zone already present")
        ok, detail = self._run_recipe_detail("ensure-cooking-bill")
        reasons.append(detail)
        acted = ok or acted
        ok, detail = self._ensure_freezer()
        acted = ok or acted
        if detail:
            reasons.append(detail)

        if acted:
            return True
        self.last_error = "; ".join(r for r in reasons if r)
        return False

    def _ensure_freezer(self):
        """Food has to KEEP: a walled freezer with a powered cooler and food store.

        Returns ``(acted, detail)``. The recipe gates itself on the cooler being
        buildable and a power net existing, and defers with a "not possible yet"
        detail - that is not a food-supply failure, so it is reported as "" and
        stays out of the audit reason. The cooler itself is placed separately:
        ``PlaceWorker_Cooler`` refuses a cooler whose wall is still a blueprint,
        so the room is built one turn and cooled the next.
        """
        ok, detail = self._run_recipe_detail("ensure-freezer")
        if "not possible yet" in (detail or ""):
            ok, detail = False, ""
        # The cooler needs a finished wall, so it is placed on a later turn - and
        # a cooler already in the room is not an action.
        try:
            cooled, cooler_detail = self.counselor.place_freezer_cooler()
        except Exception as e:  # a failed read must not lose the audit trail
            logger.warning("place_freezer_cooler failed: %s", e)
            cooled, cooler_detail = False, ""
        if cooled and "already" not in (cooler_detail or ""):
            ok = True
            detail = "; ".join(part for part in (detail, cooler_detail) if part)
        return ok, detail

    def _exec_draft(self, game_state):
        targets = self._draftable_colonists(game_state)
        if not targets:
            return False
        # The MCP draft tool addresses pawns by ThingID; names are not unique
        # and fail with "Pawn not found".
        ids = [c.get("id") for c in targets if c.get("id")]
        if ids:
            result = self.counselor.draft(ids)
        else:
            names = [c.get("name", "?") for c in targets]
            result = self.counselor.draft(names)
        return not _is_mcp_error(result)

    def _exec_firefighting(self, game_state):
        # Fire cell coordinates are not carried by the alert; never issue a
        # blind coordinate designator. Player must designate manually after the say.
        self.last_error = "fire cells not on the alert; designation is manual"
        return False

    # --- audit ----------------------------------------------------------

    def _write_audit(self, result):
        record = {
            "timestamp": _now(),
            "run_id": self.run_id,
            "alert_id": result.get("alert_id"),
            "incident_key": result.get("incident_key"),
            "action": result.get("action"),
            "action_id": result.get("action_id"),
            "correlation_id": result.get("correlation_id"),
            "precondition_result": result.get("precondition_result"),
            "dry_run": result.get("dry_run"),
            "executed": result.get("executed"),
            "outcome_check_at": result.get("outcome_check_at"),
            "outcome_status": result.get("outcome_status"),
        }
        # Which situation this attempt belongs to, so a second whitelist entry
        # mapping to the same situation (two alerts, one problem) sees this row
        # during its cooldown check. Without the field the scan falls back to
        # the alert id and the shared key never matches.
        if result.get("cooldown_key"):
            record["cooldown_key"] = result["cooldown_key"]
        if result.get("skipped_reason"):
            record["skipped_reason"] = result["skipped_reason"]
        if result.get("reason"):
            record["reason"] = result["reason"]
        recipe_runs = [
            run for run in getattr(self, "last_recipe_runs", [])
            if isinstance(run, dict)
        ]
        if recipe_runs:
            record["tool_calls"] = [
                call for run in recipe_runs for call in (run.get("calls") or [])
            ]
            record["intents"] = [
                intent for run in recipe_runs for intent in (run.get("intents") or [])
            ]
            record["partial_success"] = any(
                run.get("executed") and run.get("last_error") for run in recipe_runs
            )
        _append_jsonl(self.actions_file, record)

    def _refusal(self, base, reason):
        """Audit a refusal once per (alert, action, reason) transition.

        Refusals used to live only in the value evaluate() returns, which the
        monitor discards, so the ledger never showed why the sidecar declined
        to act — the one thing a reviewer of the safety model needs to see.
        Recording every refusal on every poll would grow the file by two orders
        of magnitude, so it is recorded on the transition instead: a repeated
        refusal is the same fact, and an executed action clears the key so the
        next refusal is recorded again.
        """
        key = (base.get("alert_id"), base.get("action"), reason)
        if key in self._refusal_seen:
            return
        self._refusal_seen.add(key)
        self._write_audit({**base, "precondition_result": None, "dry_run": True,
                           "executed": False, "outcome_check_at": None,
                           "outcome_status": None, "skipped_reason": reason})

    # --- entry point ----------------------------------------------------

    def _synth_infra_alerts(self, game_state):
        """Alert-shaped stand-ins for infrastructure gaps the game never warns about.

        The gap predicates live in ``situation.infra_gaps`` so the task board
        sees exactly the same gaps this layer reacts to.
        """
        return [
            {"type": "warning", "category": gap["category"],
             "message": gap["message"], "timestamp": _now()}
            for gap in situation.infra_gaps(game_state)
        ]

    def evaluate(self, alerts, situation, game_state, current_day=None):
        """Run every whitelisted action whose alert matches.

        Returns a list of per-action result dicts. Never raises.
        """
        # Synthesize infrastructure alerts from the enriched game_state so the
        # whitelist can match "no beds / no walls / no stockpile / no power"
        # even though the game never fires an alert for those gaps.
        alerts = list(alerts or []) + self._synth_infra_alerts(game_state)
        current_incidents = {_incident_key(alert) for alert in alerts}
        resolved = self._active_incidents - current_incidents
        for incident_key in resolved:
            _append_jsonl(self.actions_file, {
                "timestamp": _now(),
                "run_id": self.run_id,
                "incident_key": incident_key,
                "incident_resolved": True,
                "executed": False,
            })
        if resolved:
            self._refusal_seen.clear()
        self._active_incidents = current_incidents
        results = []
        for action in self.actions:
            matched = [a for a in (alerts or []) if action.matches(a)]
            if not matched:
                continue
            alert = matched[0]
            alert_id = _alert_id(alert)
            incident_key = _incident_key(alert)
            base = {
                "alert_id": alert_id,
                "incident_key": incident_key,
                "action": action.action_type,
                "action_id": action.id,
                "correlation_id": uuid.uuid4().hex[:12],
                "skipped_reason": None,
                "alert": alert,
                # Which situation this attempt belongs to, when the whitelist
                # shares one across entries (two alert ids, one problem). The
                # cooldown scan reads this so a second entry mapping to the same
                # situation sees the first entry's attempt.
                "cooldown_key": action.cooldown_key,
            }

            if _env_flag(ENV_KILL, "1"):
                self._refusal(base, "kill_switch")
                results.append({**base, "skipped_reason": "kill_switch"})
                continue
            if self._paused(current_day):
                self._refusal(base, "paused")
                results.append({**base, "skipped_reason": "paused"})
                continue
            if not self._acquire_lock():
                self._refusal(base, "lock_held")
                results.append({**base, "skipped_reason": "lock_held"})
                continue
            try:
                if self._human_recent():
                    self._refusal(base, "human_window")
                    results.append({**base, "skipped_reason": "human_window"})
                    continue
                policy, policy_tool = self._policy_decision(action)
                if policy == capability_registry.POLICY_FORBID:
                    reason = f"tool forbidden by policy: {policy_tool}"
                    self._write_audit({**base, "precondition_result": None,
                                       "dry_run": True, "executed": False,
                                       "outcome_check_at": None, "outcome_status": None,
                                       "skipped_reason": "policy_forbidden", "reason": reason})
                    results.append({**base, "skipped_reason": "policy_forbidden",
                                    "reason": reason})
                    continue
                if self._already_acted(alert_id, action.action_type, incident_key):
                    self._refusal(base, "duplicate")
                    results.append({**base, "precondition_result": None, "skipped_reason": "duplicate"})
                    continue
                if self._in_cooldown(alert_id, action.action_type,
                                     cooldown_key=action.cooldown_key,
                                     incident_key=incident_key):
                    self._refusal(base, "cooldown")
                    results.append({**base, "precondition_result": None, "skipped_reason": "cooldown"})
                    continue
                pre = self._preconditions_pass(action, _with_alert(game_state, alert))
                dry = self._dry_run(action) or policy == capability_registry.POLICY_DRY
                if not pre:
                    self._write_audit({**base, "precondition_result": False,
                                       "dry_run": dry, "executed": False,
                                       "outcome_check_at": None, "outcome_status": None})
                    results.append({**base, "precondition_result": False, "skipped_reason": "preconditions"})
                    continue
                intent = self._say_intent(action, alert, game_state)
                if dry:
                    logger.info("REFLEX dry-run: would have %s for %s", action.action_type, alert_id)
                    # Dry-run means no game state change, but the intent is still a
                    # read-only chat message — say it so the player sees what the
                    # sidecar is about to do (and would do with REFLEX_DRY_RUN=0).
                    try:
                        with capability_registry.action_context(
                            "reflex", correlation_id=base["correlation_id"]
                        ):
                            self.counselor.say(intent)
                    except Exception as e:  # say must not block the audit
                        logger.debug("reflex dry-run say failed: %s", e)
                    self._write_audit({**base, "precondition_result": True, "dry_run": True,
                                       "executed": False, "outcome_check_at": None,
                                       "outcome_status": None})
                    results.append({**base, "precondition_result": True, "dry_run": True,
                                    "executed": False, "say": intent})
                    continue
                with capability_registry.action_context(
                    "reflex", correlation_id=base["correlation_id"]
                ):
                    try:
                        self.counselor.say(intent)
                    except Exception as e:  # say must not block execution
                        logger.debug("reflex say failed: %s", e)
                    # Recheck pause under the action lock before executing
                    if self._paused(current_day):
                        logger.info("REFLEX paused before execute; skipping execution")
                        self._write_audit({**base, "precondition_result": True, "dry_run": False,
                                           "executed": False, "outcome_check_at": None,
                                           "outcome_status": None, "skipped_reason": "paused_before_execute"})
                        results.append({**base, "precondition_result": True, "dry_run": False,
                                        "executed": False, "say": intent, "skipped_reason": "paused_before_execute"})
                        continue
                    executed = self._execute(action, game_state)
                self._refusal_seen = {
                    key for key in self._refusal_seen
                    if key[:2] != (alert_id, action.action_type)}
                record = {**base, "precondition_result": True, "dry_run": False,
                          "executed": executed, "outcome_check_at": None,
                          "outcome_status": None}
                if not executed and self.last_error:
                    record["reason"] = self.last_error
                self._write_audit(record)
                results.append({**base, "precondition_result": True, "dry_run": False,
                                "executed": executed, "say": intent})
            finally:
                self._release_lock()
        return results


def close_action_outcomes(snapshot_summary, run_id=None, actions_file=None):
    """Close executed action records by reusing outcomes._close_advice.

    Mirrors monitor.close_outcomes for the actions audit log. Idempotent.
    """
    if outcomes is None:
        return False
    run_id = run_id or os.getenv("RUN_ID", UNSET_RUN_ID)
    actions_file = actions_file or _actions_file()
    if not actions_file or not os.path.exists(actions_file):
        return False
    records = _read_jsonl(actions_file)
    changed = False
    check_at = _now()
    for rec in records:
        if rec.get("executed") is not True:
            continue
        if rec.get("outcome_status"):
            continue
        if rec.get("run_id") != run_id:
            continue
        advice = {"situation": f"{rec.get('alert_id', '')} {rec.get('action', '')}".strip()}
        new_status, note = outcomes._close_advice(advice, snapshot_summary)
        if new_status is None:
            continue
        rec["outcome_status"] = new_status
        if note:
            rec["outcome_note"] = note
        rec["outcome_check_at"] = check_at
        changed = True
    if changed:
        _write_jsonl(actions_file, records)
    return changed


def _colonists(game_state):
    return game_state.get("colonists") or [] if isinstance(game_state, dict) else []


def _is_mcp_error(result):
    return isinstance(result, dict) and bool(
        result.get("error")
        or result.get("ok") is False
        or result.get("success") is False
        or result.get("dry_run")
        or result.get("blocked")
    )


def _as_ok_detail(result):
    """Normalize a counselor return into (ok, detail).

    Counselors return (ok, reason) tuples; older tooling and test doubles may
    still return bare booleans — those map to (ok, "ok"/"failed").
    """
    if isinstance(result, tuple) and len(result) == 2:
        ok, detail = result
        return bool(ok), str(detail)
    ok = bool(result)
    return ok, "done" if ok else "action returned false"


if __name__ == "__main__":  # pragma: no cover

    print("actions:", len(load_reflex_actions()))
    for action in load_reflex_actions():
        print(" ", action.id, action.action_type, "dry_run:", action.dry_run,
              "tools:", ",".join(action.tools) or "-")
