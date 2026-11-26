# cli.py — Human Command Interface

**Entry point:** `python -m smartrim.cli <command> [args...]`

Wraps `counselor.py` MCP calls for manual game control and reflex management.

---

## Command Reference

### Connection

| Command | Description |
|---------|-------------|
| `ping` | Test MCP server reachability |

### Game State (read-only)

| Command | Description |
| --------- | ------------- |
| `status` | Full game state via `counselor.game_state()` |
| `colonists` | List all colonists with health, mood, jobs |
| `alerts` | Current game alerts |
| `resources` | Resource stockpiles |
| `research` | Research progress |
| `zones` | Zone definitions |
| `map` | Map overview |
| `power` | Power grid status |
| `world` | World data |
| `wildlife` | Wildlife on the map |
| `raid_status` | Hostile count, hostile positions, raid alerts |
| `daily` | Daily summary |
| `unforbid_all` | Unforbid every forbidden item; returns counts |

### Game Control

| Command | Description |
| --------- | ------------- |
| `pause` | Pause game (`set_speed pause`) |
| `resume` | Resume game (`set_speed unpause`) |
| `wait <ticks>` | Wait N in-game ticks (default 1) |
| `save [name]` | Save game |
| `screenshot` | Take screenshot |
| `say <text>` | Display in-game message |

### Pawn Control

| Command | Args | Description |
| --------- | ------ | ------------- |
| `draft` | `<name>...` | Draft colonists |
| `undraft` | `<name>...` | Undraft colonists |
| `order` | `<name> <verb> [target]` | Order pawn (Goto, Attack, etc.) |
| `inspect` | `<x> <z>` | Inspect cell |
| `priority` | `<name> <work_type> <priority>` | Set work priority |
| `area` | `<x1> <z1> <x2> <z2>` | Show area summary |
| `equip` | `<name> [weapon] [apparel]` | Equip a weapon and/or apparel |

### Construction & Zoning

| Command | Args | Description |
|---------|------|-------------|
| `build` | `<def> <x> <z> [stuff]` | Build structure |
| `designate` | `<type> <x1> <z1> <x2> <z2>` | Designate area (Mine, Chop, etc.) |
| `research_set` | `<project>` | Set research project |

### Surveys and blueprints

| Command | Description |
|---------|-------------|
| `survey [--ascii] [--json] [--save] [--day N]` | Colony survey (layers + sections); four integers still do the legacy area scan |
| `blueprint list \| show \| promote \| judge \| retire \| reindex` | Remembered layouts promoted from surveys |

### Human Actions (recorded + defer reflex)

These write to `runtime/control/last_human_action.json` (`config.HUMAN_ACTION_FILE`)
**before** the MCP call, deferring reflex actions for 60 seconds.

| Command | Args |
|---------|------|
| `build` | `<def> <x> <z> [stuff]` |
| `order` | `<name> <verb> [target]` |
| `designate` | `<type> <x1> <z1> <x2> <z2>` |

### Reflex Control

| Command | Description |
| --------- | ------------- |
| `reflex pause` | Suspend reflex for one in-game day |
| `reflex resume` | Clear pause early |
| `reflex status` | Show kill/dry-run/pause/lock/human-action state |

### Capability proposals

| Command | Description |
|---------|-------------|
| `capability list [--offline]` | Pending proposals with validation verdicts |
| `capability validate` | Validate every pending proposal |
| `capability promote <id> [--allow]` | Promote a proposal into the recipe store |
| `capability reject <id> --reason TEXT` | Reject a proposal, keeping it with a reason |

### Optional read-only MCP server

| Command | Description |
|---------|-------------|
| `mcp-server` | Start the minimal read-only MCP server over stdio |

Install the optional SDK with `pip install '.[mcp-server]'`. Arguments are forwarded
unchanged. The legacy HTTP/SSE transport and port-8787 self-proxy are disabled;
`mcp-server --http` exits with an explicit error.

---

## Usage Examples

```bash
# Test connection
python -m smartrim.cli ping

# Reflex management
python -m smartrim.cli reflex status
python -m smartrim.cli reflex pause
python -m smartrim.cli reflex resume

# Manual building (recorded as human action)
python -m smartrim.cli build Wall 10 15 WoodLog

# Direct pawn order
python -m smartrim.cli order "John" Goto 20 30

# Designate mining area
python -m smartrim.cli designate Mine 10 10 20 20
```

The `COMMANDS` dict at `cli.py:441` is the whole surface: `ping`, `status`,
`colonists`, `alerts`, `resources`, `research`, `zones`, `pause`, `resume`,
`wait`, `say`, `daily`, `build`, `research_set`, `priority`, `area`, `inspect`,
`draft`, `undraft`, `order`, `designate`, `reflex`, `capability`, `survey`,
`blueprint`, `save`, `screenshot`, `map`, `power`, `world`, `wildlife`,
`unforbid_all`, `raid_status`, `equip`.

---

## Implementation Notes

- **Reflex pause** uses atomic write: `.tmp` → `os.replace` (see `run_reflex`)
- **Human action window** = 60 seconds (`HUMAN_WINDOW_SECONDS`, `cli.py:13`); the
  timestamp file is `config.HUMAN_ACTION_FILE` = `runtime/control/last_human_action.json`
- Most commands are thin lambdas delegating to `counselor` module
- `run_reflex()` instantiates `ReflexActor()` to manage pause file
- `run_capability()` builds a policy-aware registry (offline cache first, live
  server second) so `promote` really validates against the catalog
