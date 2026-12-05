"""Capability proposals: the tool-maker loop, one human gate at the end.

The planner can notice a gap it has no capability for ("no meditation spot", "no
research bench") and *propose* a new recipe. Proposals land in
``memory/capabilities/pending/`` and are inert: they are schema-validated against
the live tool catalog, they are dry-run by construction, and nothing loads them
until an operator promotes them with the CLI.

The point of the loop is that proposing a capability is cheap and reviewing one
is honest: a promoted recipe still does nothing live until its policy is flipped
to ``allow``, and the file a human edits is the same file the engine runs.
"""

import contextlib
import os
import re
from dataclasses import dataclass, field
from datetime import datetime

from smartrim import config, recipes

# Proposal-only header keys: they describe the *proposal*, not the recipe, so
# promotion keeps them out of the shipped file (see _recipe_payload).
_PROPOSAL_KEYS = ("proposed_by", "proposed_at", "rationale", "evidence", "status")


@dataclass
class Proposal:
    """One pending recipe proposal plus what validation said about it."""

    path: str
    recipe: recipes.Recipe | None
    errors: list[str] = field(default_factory=list)
    rationale: str = ""
    evidence: str = ""
    proposed_by: str = ""
    proposed_at: str = ""

    @property
    def id(self) -> str:
        return self.recipe.id if self.recipe else os.path.basename(self.path)

    @property
    def ok(self) -> bool:
        return self.recipe is not None and not self.errors

    def to_dict(self) -> dict:
        return {
            "id": self.id,
            "path": self.path,
            "ok": self.ok,
            "errors": list(self.errors),
            "rationale": self.rationale,
            "evidence": self.evidence,
            "proposed_by": self.proposed_by,
            "proposed_at": self.proposed_at,
            "description": self.recipe.description if self.recipe else "",
            "policy": self.recipe.policy if self.recipe else "",
            "tools": list(self.recipe.tools) if self.recipe else [],
        }


def _now(now=None) -> str:
    return (now or datetime.now()).isoformat()


def _slug(text) -> str:
    """A filesystem-safe recipe id from free text."""
    slug = re.sub(r"[^a-z0-9]+", "-", str(text or "").lower()).strip("-")
    return slug or "proposed-capability"


def pending_dir(create=False) -> str:
    path = config.CAPABILITY_PENDING_DIR
    if create:
        os.makedirs(path, exist_ok=True)
    return path


def rejected_dir(create=False) -> str:
    path = config.CAPABILITY_REJECTED_DIR
    if create:
        os.makedirs(path, exist_ok=True)
    return path


def list_proposals(directory=None) -> list[Proposal]:
    """Every pending proposal, parsed and validated on its own terms."""
    directory = directory or pending_dir()
    out: list[Proposal] = []
    try:
        names = sorted(os.listdir(directory))
    except OSError:
        return out
    for name in names:
        if not name.endswith((".yaml", ".yml")):
            continue
        path = os.path.join(directory, name)
        try:
            with open(path, encoding="utf-8") as f:
                raw = f.read()
        except OSError:
            continue
        try:
            recipe = recipes.parse_recipe(raw, origin=path)
            errors: list[str] = []
        except recipes.RecipeError as e:
            recipe, errors = None, [str(e)]
        import yaml

        try:
            data = yaml.safe_load(raw) or {}
        except yaml.YAMLError:
            data = {}
        if not isinstance(data, dict):
            data = {}
        out.append(Proposal(
            path=path,
            recipe=recipe,
            errors=errors,
            rationale=str(data.get("rationale") or ""),
            evidence=str(data.get("evidence") or ""),
            proposed_by=str(data.get("proposed_by") or ""),
            proposed_at=str(data.get("proposed_at") or ""),
        ))
    return out


def find_proposal(proposal_id, directory=None) -> Proposal | None:
    """A pending proposal by id (or by its file name without extension)."""
    wanted = str(proposal_id)
    for proposal in list_proposals(directory):
        if proposal.id == wanted or os.path.splitext(
                os.path.basename(proposal.path))[0] == wanted:
            return proposal
    return None


def validate(proposal: Proposal, registry=None) -> list[str]:
    """Validate a proposal against the live catalog. Returns the error list.

    A proposal that does not parse has no recipe to validate; the parse error is
    already recorded on it.
    """
    if proposal.recipe is None:
        return list(proposal.errors)
    return recipes.validate_recipe(proposal.recipe, registry)


def promote(proposal_id, registry=None, directory=None, allow=False,
            now=None) -> tuple[bool, str]:
    """Move a pending proposal into the live recipe store.

    The promoted recipe is written ``policy: dry-run`` unless ``allow=True`` is
    passed explicitly: this command makes the capability *runnable*, not live.
    """
    proposal = find_proposal(proposal_id, directory)
    if proposal is None:
        return False, f"no pending proposal named {proposal_id!r}"
    errors = validate(proposal, registry)
    if errors:
        return False, "proposal does not validate: " + "; ".join(errors[:4])
    policy = recipes.RECIPE_POLICY_ALLOW if allow else recipes.RECIPE_POLICY_DRY
    target_dir = config.RECIPES_DIR
    os.makedirs(target_dir, exist_ok=True)
    target = os.path.join(target_dir, f"{_slug(proposal.id)}.yaml")
    if os.path.exists(target):
        return False, f"{os.path.basename(target)} already exists in the recipe store"
    payload = _recipe_payload(proposal.recipe, policy)
    tmp = target + ".tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        f.write(payload)
    os.replace(tmp, target)
    with contextlib.suppress(OSError):
        os.remove(proposal.path)
    detail = f"promoted {proposal.id} -> {config.display_path(target)}"
    if not allow:
        detail += " (policy: dry-run; flip to allow to run it live)"
    return True, detail


def reject(proposal_id, reason="", directory=None, now=None) -> tuple[bool, str]:
    """Reject a proposal, keeping it on disk with the reason recorded."""
    proposal = find_proposal(proposal_id, directory)
    if proposal is None:
        return False, f"no pending proposal named {proposal_id!r}"
    if proposal.recipe is None:
        return False, "proposal does not parse; delete the file to drop it"
    os.makedirs(rejected_dir(), exist_ok=True)
    target = os.path.join(rejected_dir(), f"{_slug(proposal.id)}.yaml")
    with open(proposal.path, encoding="utf-8") as f:
        raw = f.read()
    note = f"\n# rejected at {_now(now)}\n"
    if reason:
        note += f"# reason: {reason}\n"
    tmp = target + ".tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        f.write(raw.rstrip() + "\n" + note)
    os.replace(tmp, target)
    with contextlib.suppress(OSError):
        os.remove(proposal.path)
    return True, f"rejected {proposal.id} (kept in capabilities/rejected/)"


def _recipe_payload(recipe: recipes.Recipe, policy: str) -> str:
    """Serialize a recipe without any proposal-only keys."""
    import yaml

    data = {
        "version": 1,
        "id": recipe.id,
        "description": recipe.description,
        "policy": policy,
    }
    if recipe.guard_failure:
        data["guard_failure"] = recipe.guard_failure
    if recipe.noop:
        data["noop"] = recipe.noop
    if recipe.tools:
        data["tools"] = list(recipe.tools)
    if recipe.guards:
        data["guards"] = list(recipe.guards)
    # A need is a precondition on evidence that the engine enforces at run
    # time; dropping it here silently ungated every promoted recipe that
    # declared one.
    if recipe.needs:
        data["needs"] = dict(recipe.needs)
    data["steps"] = recipe.steps
    return yaml.safe_dump(data, sort_keys=False, default_flow_style=False,
                          allow_unicode=True)


# --------------------------------------------------------------------------
# the proposing half
# --------------------------------------------------------------------------

def build_proposal_prompt(gap, catalog_summary, existing_recipes,
                          blueprints=None) -> str:
    """A prompt that asks for one recipe, in the documented format."""
    from smartrim import blueprints as _blueprints

    actions = "\n".join(
        f"- {item['name']} ({item.get('policy')}): {item.get('summary', '')}"
        for item in (catalog_summary or [])[:60]
    )
    blueprint_block = ""
    if blueprints:
        blueprint_block = (
            "\nPROVEN LAYOUTS (prefer these over inventing one):\n"
            + _blueprints.prompt_lines(blueprints) + "\n")
    return "\n".join([
        "You propose ONE new capability (recipe) for a RimWorld colony sidecar.",
        "Return YAML only, no prose, in exactly this shape:",
        "```yaml",
        "id: kebab-case-id",
        "description: one line",
        "policy: dry-run",
        "tools: [comma, separated, tool, names]",
        "guards:",
        "  - count(source(...)) > 0",
        "steps:",
        "  - set: name = expression",
        "  - call: tool_name",
        "    args: {key: value}",
        "```",
        "Rules: policy must be dry-run. Use only tool names from the list below.",
        "String literals are raw, so a regex like '(?i)\\bstove' keeps its",
        "backslash. Reads happen through sources: things, things_summary,",
        "bills, zones, colonists, unassigned_colonists, center, free_cells,",
        "survey, or call(tool_name) for a one-off read. Never invent a tool name.",
        "If you cannot write a safe recipe, return an empty document.",
        "",
        "GAP TO SOLVE: " + str((gap or {}).get("title") or ""),
        "EVIDENCE: " + str((gap or {}).get("evidence") or ""),
        "EXISTING RECIPES: " + ", ".join(sorted(existing_recipes or [])),
        blueprint_block,
        "",
        "AVAILABLE TOOLS:",
        actions,
    ])


def _extract_yaml(text):
    """Pull a YAML document out of an LLM reply (tolerates code fences)."""
    if not isinstance(text, str):
        return None
    fenced = re.search(r"```(?:ya?ml)?\s*(.*?)\s*```", text, re.S)
    candidate = fenced.group(1) if fenced else text
    start = candidate.find("id:")
    if start < 0:
        return None
    return candidate[start:]


def propose(gap, registry=None, generate=None, directory=None,
            existing_recipes=None) -> tuple[bool, str, str | None]:
    """Ask for one recipe and park it in ``pending/``. Returns (ok, detail, path).

    Every failure is a detail string, never an exception: a bad proposal is
    normal, and the loop must keep running.
    """
    from smartrim import blueprints as _blueprints
    if generate is None:
        try:
            from smartrim import llm as _llm
        except ImportError:  # pragma: no cover - llm ships with the package
            return False, "no LLM module available", None

        # Named rather than a same-named nested `def generate`, which read as a
        # redefinition of the parameter to static analysis.
        def _generate(prompt, **kw):
            return _llm.generate(prompt, task="reflexion", **kw)

        generate = _generate
    if not generate:
        return False, "no LLM configured", None
    summary = registry.catalog_summary() if registry is not None else []
    if not existing_recipes:
        existing_recipes = set(recipes.load_recipes())
    # Phase D: a proven layout is a building block the proposal should use, not
    # re-invent. Retrieved against cautionary blueprints by including them.
    try:
        blueprint_hints = _blueprints.retrieve(
            tags=[str((gap or {}).get("category") or "")], limit=3)
    except (OSError, ValueError):
        blueprint_hints = []
    prompt = build_proposal_prompt(gap, summary, existing_recipes,
                                   blueprints=blueprint_hints)
    try:
        reply = generate(prompt)
    except Exception as e:  # an LLM outage must never stop the loop
        return False, f"llm: {e}", None
    text = _extract_yaml(reply)
    if not text:
        return False, "llm returned no recipe", None
    try:
        recipe = recipes.parse_recipe(text, origin="proposal")
    except recipes.RecipeError as e:
        return False, f"unparseable: {e}", None
    errors = recipes.validate_recipe(recipe, registry)
    if errors:
        return False, "does not validate: " + "; ".join(errors[:4]), None
    if recipe.policy != recipes.RECIPE_POLICY_DRY:
        return False, f"policy must be dry-run, not {recipe.policy!r}", None
    directory = directory or pending_dir()
    os.makedirs(directory, exist_ok=True)
    path = os.path.join(directory, f"{_slug(recipe.id)}.yaml")
    if os.path.exists(path):
        return False, f"{os.path.basename(path)} is already pending", None
    import yaml

    # One document, not two: a multi-document YAML file would fail to load.
    payload = {
        "version": 1,
        "proposed_by": "planner",
        "proposed_at": _now(),
        "rationale": str((gap or {}).get("rationale") or ""),
        "evidence": str((gap or {}).get("evidence") or ""),
    }
    payload.update(yaml.safe_load(
        _recipe_payload(recipe, recipes.RECIPE_POLICY_DRY)))
    text = yaml.safe_dump(payload, sort_keys=False, default_flow_style=False,
                          allow_unicode=True)
    tmp = path + ".tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        f.write(text)
    os.replace(tmp, path)
    return True, f"proposed {recipe.id} (pending review)", path


__all__ = [
    "Proposal",
    "build_proposal_prompt",
    "find_proposal",
    "list_proposals",
    "promote",
    "propose",
    "reject",
    "validate",
]
