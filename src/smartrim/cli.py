"""SmartRim CLI - Command-line interface for game interaction."""

import contextlib
import json
import os
import sys
import uuid
from datetime import datetime

from smartrim import action_controls, config
from smartrim import counselor as c
from smartrim import counselor_llm as counselor_llm
from smartrim import mod_client as mc
from smartrim import registry as capability_registry
from smartrim.file_lock import FileLock
from smartrim.reflex_actor import ReflexActor

HUMAN_ACTIONS = ("order_pawn", "build", "designate")
HUMAN_WINDOW_SECONDS = 60


def run_ping(args=None):
    """Check MCP server status and return a structured dict."""
    ok, err = c.ping(timeout=1.5)
    return {
        "status": "connected" if ok else "offline",
        "url": getattr(c, "MCP_URL", "http://localhost:8787/"),
        "error": err,
    }


def check_connection(timeout=1.5):
    """Quick pre-flight check to verify RimMolt MCP connectivity."""
    ok, err = c.ping(timeout=timeout)
    if not ok:
        print("=" * 64, file=sys.stderr)
        print("[!] ERROR: Cannot connect to RimWorld MCP server at http://localhost:8787/", file=sys.stderr)
        print("=" * 64, file=sys.stderr)
        print("RimWorld / RimMolt does not appear to be running or responding.", file=sys.stderr)
        print("\nPlease ensure:", file=sys.stderr)
        print("  1. RimWorld is running.", file=sys.stderr)
        print("  2. The RimMolt mod is active and listening on port 8787.", file=sys.stderr)
        print("  3. A colony / save game is loaded in-game.", file=sys.stderr)
        if err:
            print(f"\nConnection details: {err}", file=sys.stderr)
        print("=" * 64, file=sys.stderr)
        print("Tip: Use '--force' to bypass this check.", file=sys.stderr)
        return False
    return True


def _record_human_action(action):
    """Record the timestamp of a human-issued order_pawn/build/designate call.

    Written before the MCP call so the 60-second deferral window applies even
    when the game call fails or the command runs outside the monitor process.
    """
    if action not in HUMAN_ACTIONS:
        return
    with contextlib.suppress(OSError):
        action_controls.atomic_write_json(
            config.HUMAN_ACTION_FILE,
            {"action": action, "timestamp": datetime.now().isoformat()},
        )


def _build(args):
    _record_human_action("build")
    return c.build(args[0], int(args[1]), int(args[2]), args[3] if len(args) > 3 else None)


def _order(args):
    _record_human_action("order_pawn")
    return c.order(args[0], args[1], args[2] if len(args) > 2 else None)


def _designate(args):
    _record_human_action("designate")
    return c.designate(
        args[0], int(args[1]), int(args[2]),
        int(args[3]) if len(args) > 3 else None,
        int(args[4]) if len(args) > 4 else None,
    )


def run_reflex(args):
    """reflex pause | resume | status"""
    if not args:
        print("Usage: smartrim reflex <pause|resume|status>", file=sys.stderr)
        return 1
    sub = args[0].lower()
    actor = ReflexActor()
    if sub == "pause":
        # Refresh game day immediately before publishing to avoid race with day rollover
        conditions = c.conditions() or {}
        day = conditions.get("date") if isinstance(conditions, dict) else None
        try:
            os.makedirs(os.path.dirname(actor.pause_file), exist_ok=True)
            # Write to temp file first, then atomic replace
            temp_path = actor.pause_file + ".tmp"
            with open(temp_path, "w", encoding="utf-8") as f:
                json.dump({"day": day, "set_at": datetime.now().isoformat()}, f)
            os.replace(temp_path, actor.pause_file)
        except OSError as e:
            print(f"Error: {e}", file=sys.stderr)
            return
        print(f"Reflex pause set (day={day}). Cleared on day roll; use 'reflex resume' to clear early.")
    elif sub == "resume":
        removed = False
        try:
            if os.path.exists(actor.pause_file):
                os.remove(actor.pause_file)
                removed = True
        except OSError:
            pass
        print("Reflex pause cleared." if removed else "Reflex pause was not set.")
    elif sub == "status":
        conditions = c.conditions() or {}
        day = conditions.get("date") if isinstance(conditions, dict) else None
        paused = actor._paused(day)
        lock_held = FileLock.is_held(actor.lock_file)
        lock_pid = None
        if lock_held:
            try:
                lock_pid = int(open(actor.lock_file).read().strip())
            except (OSError, ValueError):
                lock_pid = None
        human = None
        try:
            human = json.load(open(actor.human_action_file, encoding="utf-8"))
        except (OSError, json.JSONDecodeError):
            human = None
        human_age = None
        if human and human.get("timestamp"):
            try:
                human_age = (datetime.now() - datetime.fromisoformat(human["timestamp"])).total_seconds()
            except ValueError:
                human_age = None
        print(f"REFLEX_KILL={os.getenv('REFLEX_KILL', '1')} "
              f"REFLEX_DRY_RUN={os.getenv('REFLEX_DRY_RUN', '1')} "
              f"REFLEX_PAUSE={os.getenv('REFLEX_PAUSE', '1')}")
        print(f"pause: {'active' if paused else 'inactive'} (day={day})")
        print(f"lock: held by PID {lock_pid}" if lock_held and lock_pid
              else "lock: held" if lock_held else "lock: free")
        if human:
            age = f"{human_age:.0f}s ago" if human_age is not None else "unknown age"
            print(f"last human action: {human.get('action')} ({human.get('timestamp')}, {age})")
        else:
            print("last human action: none recorded")
    else:
        print(f"Unknown reflex subcommand: {sub}", file=sys.stderr)
        print("Usage: smartrim reflex <pause|resume|status>", file=sys.stderr)
        return 1


def run_capability(args):
    """capability list | validate | promote | reject [--allow] [--reason ...]"""
    from smartrim import capability_store
    from smartrim import registry as capability_registry

    if not args:
        print("Usage: smartrim capability <list|validate|promote|reject> [id] "
              "[--allow] [--reason TEXT]", file=sys.stderr)
        return 1
    sub = args[0].lower()
    rest = args[1:]
    allow = "--allow" in rest
    reason = ""
    if "--reason" in rest:
        i = rest.index("--reason")
        reason = " ".join(rest[i + 1:]).strip()
        rest = rest[:i]
    rest = [a for a in rest if a != "--allow"]

    if sub == "list":
        registry = _capability_registry(rest, capability_registry)
        proposals = capability_store.list_proposals()
        if not proposals:
            print("No pending capability proposals.")
            return 0
        for proposal in proposals:
            status = "ok" if not capability_store.validate(proposal, registry) \
                else "invalid"
            print(f"{proposal.id:28s} {status:8s} {proposal.path}")
            if proposal.rationale:
                print(f"{'':28s} why: {proposal.rationale}")
            for error in capability_store.validate(proposal, registry):
                print(f"{'':28s}  ! {error}")
        return 0

    if sub == "validate":
        registry = _capability_registry(rest, capability_registry)
        proposals = capability_store.list_proposals()
        bad = 0
        for proposal in proposals:
            errors = capability_store.validate(proposal, registry)
            if errors:
                bad += 1
                print(f"{proposal.id}: {len(errors)} error(s)")
                for error in errors:
                    print(f"  ! {error}")
            else:
                print(f"{proposal.id}: valid")
        return 1 if bad else 0

    if sub in ("promote", "reject"):
        if not rest:
            print(f"Usage: smartrim capability {sub} <id> "
                  f"{'[--allow] ' if sub == 'promote' else ''}[--reason TEXT]",
                  file=sys.stderr)
            return 1
        # get_default() is None unless this process bootstrapped the registry
        # (cli.main does not), and a None registry validates nothing at all —
        # the human gate that promotion is supposed to be. Build the same
        # policy-aware registry `list`/`validate` use.
        registry = _capability_registry(rest, capability_registry) if sub == "promote" else None
        ok, detail = (capability_store.promote(rest[0], registry=registry, allow=allow)
                      if sub == "promote" else
                      capability_store.reject(rest[0], reason=reason))
        print(detail)
        return 0 if ok else 1

    print(f"Unknown capability subcommand: {sub}", file=sys.stderr)
    print("Usage: smartrim capability <list|validate|promote|reject> [id]", file=sys.stderr)
    return 1


def _capability_registry(args, capability_registry):
    """Build a registry for validation: offline cache first, live server second."""
    from smartrim import config, mcp_client

    # The policy overlay is part of the registry, not of the cache: without it
    # every write tool reads as "dry-run" and nothing is ever "forbid", which
    # is exactly the verdict a human reviewer needs to see.
    policy = capability_registry.load_policy()
    registry = capability_registry.CapabilityRegistry.load_cache(policy=policy)
    if registry is not None or "--offline" in args:
        return registry
    try:
        client = mcp_client.McpClient(config.MCP_URL, delay=config.MCP_DELAY)
        return capability_registry.bootstrap(client)
    except (OSError, ValueError, TypeError, KeyError) as e:
        print(f"(no live server, validating against the cached catalog: {e})")
        return registry


def run_survey(args):
    """survey [--ascii] [--json] [--day N] [--save] | x1 y1 x2 y2

    Two things live behind one name, dispatching on the argument shape so no
    existing command breaks:

    * four integers — the legacy area scan (terrain/tree/razor-wire counts for
      a rectangle, via ``counselor.survey``);
    * flags — the colony survey: layers + sections, printed and optionally
      persisted to ``runtime/<run>/surveys/``.
    """
    if len(args) == 4 and all(_is_int(a) for a in args):
        return _legacy_area_scan(args)
    return _colony_survey(args)


def _is_int(text):
    try:
        int(text)
        return True
    except (TypeError, ValueError):
        return False


def _legacy_area_scan(args):
    x1, y1, x2, y2 = (int(a) for a in args)
    return c.survey(x1, y1, x2, y2)


def _colony_survey(args):
    """Read-only: collect the layers and sections from the game and print them.

    Without ``--save`` nothing is written; with it, the artifact lands in
    ``runtime/<run>/surveys/``.
    """
    from smartrim import survey as _survey

    save = "--save" in args
    show_ascii = "--ascii" in args
    as_json = "--json" in args
    day = None
    if "--day" in args:
        i = args.index("--day")
        if i + 1 < len(args):
            day = args[i + 1]

    payload = _survey.build_survey(day=day)
    if not payload.get("available"):
        print(f"No survey: {payload.get('reason') or 'no data'}")
        return 1
    if save:
        path = _survey.save_survey(payload, day=day)
        print(f"Survey artifact: {path}")
    if as_json:
        import json as _json

        _print(_json.dumps(payload, indent=1, default=str))
        return 0
    _print(_survey.survey_summary(payload))
    for name, section in (payload.get("sections") or {}).items():
        _print(f"  {name}: {section}")
    if show_ascii:
        _print("")
        _print(_survey.ascii_text_from(payload))
    return 0


def _print(text):
    """Print text that may contain the game's glyphs on a cp1252 console."""
    try:
        print(text)
    except UnicodeEncodeError:
        encoding = sys.stdout.encoding or "ascii"
        safe = text.encode(encoding, errors="replace").decode(encoding, errors="replace")
        print(safe)


def run_blueprint(args):
    """blueprint list | show | promote | judge | retire | reindex."""
    from smartrim import blueprints as _blueprints

    if not args:
        print("Usage: smartrim blueprint <list|show|promote|judge|retire|reindex> "
              "[args]", file=sys.stderr)
        return 1
    sub = args[0].lower()
    rest = args[1:]

    def option(name, default=None):
        if name in rest:
            i = rest.index(name)
            if i + 1 < len(rest):
                return rest[i + 1]
        return default

    if sub == "list":
        rows = _blueprints.load_blueprints(
            section=option("--section"), outcome=option("--outcome"),
            kind=option("--kind"))
        if not rows:
            print("No blueprints yet. Promote one from a survey:")
            print("  python -m smartrim.cli blueprint promote --section defense "
                  '--title "..." --from-survey')
            return 0
        for blueprint in rows:
            _print(blueprint.summary())
        counts = _blueprints.summary()
        _print(f"\n{counts['total']} blueprint(s): "
               f"{counts['helped']} helped, {counts['failed']} failed, "
               f"{counts['pending']} pending, {counts['cautionary']} cautionary")
        return 0

    if sub == "show":
        if not rest:
            print("Usage: smartrim blueprint show <id> [--ascii]", file=sys.stderr)
            return 1
        blueprint = _blueprints.get_blueprint(rest[0])
        if blueprint is None:
            print(f"No blueprint named {rest[0]!r}")
            return 1
        _print(blueprint.summary())
        _print(f"  section : {blueprint.section}  kind: {blueprint.kind}")
        _print(f"  source  : run {blueprint.source_run or '?'} "
               f"day {blueprint.source_day if blueprint.source_day is not None else '?'}")
        if blueprint.description:
            _print(f"  about   : {blueprint.description}")
        if blueprint.tags:
            _print(f"  tags    : {', '.join(blueprint.tags)}")
        if blueprint.notes:
            _print("  notes   :")
            for line in blueprint.notes.splitlines():
                _print(f"    {line}")
        if blueprint.ascii and "--ascii" in rest:
            _print("")
            _print(blueprint.ascii.rstrip("\n"))
            if blueprint.legend:
                _print("legend:")
                _print(blueprint.legend.rstrip("\n"))
        return 0

    if sub == "promote":
        from smartrim import survey as _survey

        title = option("--title")
        section = option("--section", "production")
        if not title:
            print("Usage: smartrim blueprint promote --section <section> "
                  "--title <title> [--from-survey path] [--tags a,b] "
                  "[--kind layout|cautionary] [--notes text]", file=sys.stderr)
            return 1
        path = option("--from-survey")
        if path:
            import json as _json

            try:
                with open(path, encoding="utf-8") as f:
                    artefact = _json.load(f)
            except (OSError, ValueError) as e:
                print(f"Cannot read survey {path}: {e}")
                return 1
        else:
            artefact = _survey.latest_survey()
        if not artefact:
            print("No survey to promote (run `smartrim survey --save` first).")
            return 1
        tags = [t for t in (option("--tags", "") or "").split(",") if t]
        ok, detail, _blueprint = _blueprints.promote(
            artefact, section=section, title=title,
            description=option("--description", "") or "",
            tags=tags, kind=option("--kind", "layout") or "layout",
            notes=option("--notes", "") or "")
        _print(detail)
        return 0 if ok else 1

    if sub in ("judge", "retire"):
        if len(rest) < (2 if sub == "judge" else 1):
            print(f"Usage: smartrim blueprint {sub} <id> "
                  f"{'<helped|failed> ' if sub == 'judge' else ''}"
                  "[--note text]", file=sys.stderr)
            return 1
        bid = rest[0]
        if sub == "judge":
            ok, detail = _blueprints.judge(
                bid, rest[1], note=option("--note", "") or "")
        else:
            ok, detail = _blueprints.retire(bid, reason=option("--note", "") or "")
        _print(detail)
        return 0 if ok else 1

    if sub == "reindex":
        path = _blueprints.rebuild_index()
        _print(f"Index written: {path}" if path else "Index not written")
        return 0 if path else 1

    print(f"Unknown blueprint subcommand: {sub}", file=sys.stderr)
    print("Usage: smartrim blueprint <list|show|promote|judge|retire|reindex>",
          file=sys.stderr)
    return 1


def run_counselor(args):
    """counselor [counselor|direct_control] - Run LLM counselor mode."""
    mode = args[0] if args else "counselor"
    if mode not in ("counselor", "direct_control"):
        print("Usage: smartrim counselor <counselor|direct_control>", file=sys.stderr)
        return 1

    runtime = counselor_llm.prepare_direct_control() if mode == "direct_control" else {}
    response = counselor_llm.run_counselor_cycle(mode)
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
        results = counselor_llm.execute_direct_actions(response.recommendations, **runtime)
        for r in results:
            status = "OK" if r["success"] else "SKIPPED/FAILED"
            reason = f" ({r['skipped_reason']})" if r.get("skipped_reason") else ""
            print(f"  {status}: {r['tool']}{reason} -> {r['result']}")
    return 0


def run_mcp_server(args):
    """mcp-server - Start the simple read-only MCP server (stdio)."""
    try:
        from smartrim.simple_mcp_server import main as mcp_main
    except ImportError:
        print("The simple MCP server requires the optional extra: pip install '.[mcp-server]'",
              file=sys.stderr)
        return 1

    # The server entry point owns argument parsing and the event loop. Forward
    # argv unchanged so transport errors and --help reach the caller correctly.
    mcp_main(args)
    return 0


def run_mod_status(args):
    """mod-status - Check mod server connectivity and colony state."""
    client = mc.ModClient()
    ok, err = client.ping()
    if not ok:
        print(f"Mod server offline: {err}")
        return 1
    print("Mod server: connected")
    mode = client.get_mode()
    print(f"Mode: {mode}")
    summary = client.get_summary()
    if summary:
        colonists = summary.get("colonists", {})
        resources = summary.get("resources", {})
        print(f"Colonists: {colonists.get('total', 0)} (downed: {colonists.get('downed', 0)})")
        print(f"Food: {resources.get('food', 0)}, Medicine: {resources.get('medicine', 0)}, Silver: {resources.get('silver', 0)}")
        print(f"Threats: {summary.get('threats', 0)}")
        print(f"Biome: {summary.get('biome', '?')}")
    game_time = client.get_time()
    if game_time:
        print(f"Game time: {game_time.get('date', '?')} (tick {game_time.get('tick', 0)})")
    return 0


def run_mod_monitor(args):
    """mod-monitor - Run the mod-aware polling loop."""
    from smartrim.mod_monitor import ModMonitor

    interval = 30.0
    if args and args[0].isdigit():
        interval = float(args[0])

    monitor = ModMonitor()
    if not monitor.is_mod_available():
        print("Mod server not reachable. Is RimWorld running with SmartRim mod?", file=sys.stderr)
        return 1

    try:
        monitor.run(poll_interval=interval)
    except KeyboardInterrupt:
        monitor.stop()
    return 0


COMMANDS = {
    "ping": run_ping,
    "status": lambda args: c.game_state(),
    "colonists": lambda args: c.colonists(),
    "alerts": lambda args: c.alerts(),
    "resources": lambda args: c.resources(),
    "research": lambda args: c.research(),
    "zones": lambda args: c.zones(),
    "pause": lambda args: c.pause(),
    "resume": lambda args: c.resume(),
    "wait": lambda args: c.wait(int(args[0]) if args else 1),
    "say": lambda args: c.say(" ".join(args)),
    "daily": lambda args: c.daily_summary(),
    "build": _build,
    "research_set": lambda args: c.set_research(args[0]),
    "priority": lambda args: c.set_priority(args[0], args[1], int(args[2])),
    "area": lambda args: c.area(int(args[0]), int(args[1]), int(args[2]), int(args[3]), summary=True),
    "inspect": lambda args: c.inspect(int(args[0]), int(args[1])),
    "draft": lambda args: c.draft(args),
    "undraft": lambda args: c.undraft(args),
    "order": _order,
    "designate": _designate,
    "reflex": run_reflex,
    "capability": run_capability,
    "survey": run_survey,
    "blueprint": run_blueprint,
    "save": lambda args: c.save(args[0] if args else None),
    "screenshot": lambda args: c.screenshot(),
    "map": lambda args: c.get_map(),
    "power": lambda args: c.power(),
    "world": lambda args: c.world(),
    "wildlife": lambda args: c.wildlife(),
    "unforbid_all": lambda args: c.unforbid_all(),
    "raid_status": lambda args: c.raid_status(),
    "equip": lambda args: c.equip(args[0], args[1] if len(args) > 1 else None, args[2] if len(args) > 2 else None),
    "counselor": run_counselor,
    "mcp-server": run_mcp_server,
    "mod-status": run_mod_status,
    "mod-monitor": run_mod_monitor,
}


def main(argv=None):
    """CLI entry point for `python -m smartrim.cli`."""
    import sys
    argv = argv if argv is not None else sys.argv[1:]
    if not argv:
        print("Usage: python -m smartrim.cli <command> [args...]")
        print(f"Available commands: {', '.join(COMMANDS.keys())}")
        sys.exit(1)
    cmd = argv[0]
    args = argv[1:]
    if cmd not in COMMANDS:
        print(f"Unknown command: {cmd}")
        print(f"Available commands: {', '.join(COMMANDS.keys())}")
        sys.exit(1)
    try:
        with capability_registry.action_context(
            "human", human=True, correlation_id=uuid.uuid4().hex[:12]
        ):
            result = COMMANDS[cmd](args)
        if result is not None:
            # Detect integer return codes (e.g., from run_reflex)
            if isinstance(result, int):
                sys.exit(result)
            # Detect error dictionaries returned by MCP calls
            if isinstance(result, dict) and result.get("error"):
                print(f"Error: {result}", file=sys.stderr)
                sys.exit(1)
            print(result)
    except Exception as e:
        print(f"Error: {e}", file=sys.stderr)
        sys.exit(1)


if __name__ == "__main__":
    main()
