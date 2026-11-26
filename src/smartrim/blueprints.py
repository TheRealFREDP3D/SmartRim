"""Blueprints: remembered colony layouts, with outcomes.

A blueprint is a layout that proved itself — or one that did not. It is promoted
from a **colony survey** (the artifact the agent actually saw), reviewed by a
human, and then it becomes a first-class retrieval source: the planner proposes
"reinforce the choke" knowing which choke worked, and the tool-maker proposes
recipes that reference a proven layout instead of inventing one.

Boundaries, in order of importance:

* **The LLM never draws a layout.** A blueprint's ASCII is the game's own grid,
  captured verbatim from a survey. Promotion stores it; nothing regenerates it.
* **Nothing runs until a human promotes it**, exactly like capability proposals
  — and a promoted blueprint is still only *advice* for a recipe to use.
* **Outcomes use the lesson arithmetic**, via ``outcomes._apply_verdict_counters``
  — one implementation, so confidence means the same thing for a layout, a task
  and a lesson.
* **A failure is as valuable as a success.** ``kind: cautionary`` blueprints are
  retrieved *against*: "do not build a long corridor freezer — it failed here,
  and here's why."

## The store

```
memory/blueprints/                 committed, one file per blueprint
  <section>/<id>.yaml
  README.md
```

There is no index file to keep in sync: the YAML files are the authority, and the
derived lookup (like ``lessons.sqlite``) is rebuilt on demand.
"""

import contextlib
import json
import os
import re
import uuid
from dataclasses import asdict, dataclass, field
from datetime import datetime

from smartrim import config, outcomes
from smartrim.file_lock import exclusive_lock

BLUEPRINT_DIR = os.path.join(config.BASE_DIR, "memory", "blueprints")

# What part of the colony a blueprint describes. Mirrors the survey sections.
SECTIONS = ("rooms", "defense", "freezer", "production", "resources", "power")

# ``layout`` = something that worked. ``cautionary`` = something that did not,
# kept deliberately so it can be retrieved against.
KINDS = ("layout", "cautionary")

OUTCOME_PENDING = "pending"
OUTCOME_HELPED = "helped"
OUTCOME_FAILED = "failed"
OUTCOME_RETIRED = "retired"
OUTCOMES = (OUTCOME_PENDING, OUTCOME_HELPED, OUTCOME_FAILED, OUTCOME_RETIRED)


@dataclass
class Blueprint:
    """One remembered layout."""

    id: str
    section: str
    title: str
    kind: str = "layout"
    description: str = ""
    tags: list[str] = field(default_factory=list)
    outcome: str = OUTCOME_PENDING
    # provenance: the survey this was promoted from
    source_run: str = ""
    source_survey: str = ""
    source_day: int | None = None
    # the payload: the game's own grid, verbatim
    ascii: str = ""
    legend: str = ""
    bounds: list[int] | None = None
    center: dict | None = None
    notes: str = ""
    # counters, same shape as a lesson's
    times_used: int = 0
    times_helped: int = 0
    times_failed: int = 0
    confidence: float = 0.3
    created_at: str = ""
    updated_at: str = ""
    path: str = ""
    verdict_ids: list[str] = field(default_factory=list)
    source_runs: list[str] = field(default_factory=list)

    def to_dict(self) -> dict:
        return asdict(self)

    @classmethod
    def from_dict(cls, data) -> "Blueprint | None":
        if not isinstance(data, dict) or not data.get("id"):
            return None
        known = set(cls.__dataclass_fields__)
        clean = {key: value for key, value in data.items() if key in known}
        blueprint = cls(
            id=str(clean.pop("id")),
            section=str(clean.pop("section") or "production"),
            title=str(clean.pop("title") or ""),
            **clean,
        )
        if blueprint.section not in SECTIONS:
            blueprint.section = "production"
        if blueprint.kind not in KINDS:
            blueprint.kind = "layout"
        if blueprint.outcome not in OUTCOMES:
            blueprint.outcome = OUTCOME_PENDING
        if not isinstance(blueprint.tags, list):
            blueprint.tags = []
        if not isinstance(blueprint.verdict_ids, list):
            blueprint.verdict_ids = []
        if not isinstance(blueprint.source_runs, list):
            blueprint.source_runs = []
        return blueprint

    @property
    def usable(self) -> bool:
        """A blueprint the agent should build on: proven, not cautionary, not retired."""
        return self.kind == "layout" and self.outcome != OUTCOME_RETIRED

    def summary(self) -> str:
        counters = (f"{self.times_helped} helped / {self.times_failed} failed"
                    if (self.times_helped or self.times_failed) else "unproven")
        tag = f"[{self.kind}]" if self.kind == "cautionary" else ""
        return (f"{self.id} {tag} ({self.section}, {self.outcome}, {counters}): "
                f"{self.title}")


def _now(now=None) -> str:
    return (now or datetime.now()).isoformat()


def _slug(text) -> str:
    slug = re.sub(r"[^a-z0-9]+", "-", str(text or "").lower()).strip("-")
    return slug or "blueprint"


def blueprints_dir(create=False) -> str:
    if create:
        os.makedirs(BLUEPRINT_DIR, exist_ok=True)
    return BLUEPRINT_DIR


def section_dir(section, create=False) -> str:
    path = os.path.join(blueprints_dir(), _slug(section))
    if create:
        os.makedirs(path, exist_ok=True)
    return path


def blueprint_path(bid, section=None, create=False) -> str:
    """A blueprint's file. The section decides the folder; the id the name."""
    return os.path.join(section_dir(section or "production", create=create),
                        f"{_slug(bid)}.yaml")


# ---------------------------------------------------------------------------
# load / save
# ---------------------------------------------------------------------------

def load_blueprints(section=None, outcome=None, kind=None) -> list[Blueprint]:
    """Every blueprint, optionally filtered. Never raises on a bad file."""
    out: list[Blueprint] = []
    root = blueprints_dir()
    for dirpath, _dirnames, filenames in os.walk(root):
        for name in sorted(filenames):
            if not name.endswith((".yaml", ".yml")):
                continue
            path = os.path.join(dirpath, name)
            blueprint = _read_one(path)
            if blueprint is None:
                continue
            if section and blueprint.section != section:
                continue
            if outcome and blueprint.outcome != outcome:
                continue
            if kind and blueprint.kind != kind:
                continue
            out.append(blueprint)
    return sorted(out, key=lambda b: (b.section, b.id))


def _read_one(path) -> Blueprint | None:
    try:
        with open(path, encoding="utf-8") as f:
            raw = f.read()
    except OSError:
        return None
    try:
        import yaml

        data = yaml.safe_load(raw) or {}
    except (ValueError, yaml.YAMLError):
        return None
    blueprint = Blueprint.from_dict(data)
    if blueprint is not None:
        blueprint.path = path
    return blueprint


def get_blueprint(bid) -> Blueprint | None:
    wanted = str(bid)
    for blueprint in load_blueprints():
        if blueprint.id == wanted:
            return blueprint
    return None


def _locked_store():
    return exclusive_lock(os.path.join(BLUEPRINT_DIR, ".lock"), timeout=5)


def _save_blueprint_unlocked(blueprint: Blueprint) -> str:
    payload = blueprint.to_dict()
    payload.pop("path", None)
    target = blueprint_path(blueprint.id, blueprint.section, create=True)
    blueprint.path = target
    tmp = f"{target}.{os.getpid()}.{uuid.uuid4().hex[:8]}.tmp"
    try:
        with open(tmp, "w", encoding="utf-8") as f:
            import yaml

            yaml.safe_dump(payload, f, sort_keys=False, allow_unicode=True)
        os.replace(tmp, target)
    finally:
        with contextlib.suppress(OSError):
            os.remove(tmp)
    return target


def save_blueprint(blueprint: Blueprint) -> str:
    """Write one blueprint atomically. Returns its path."""
    with _locked_store():
        return _save_blueprint_unlocked(blueprint)


def delete_blueprint(bid) -> bool:
    blueprint = get_blueprint(bid)
    if blueprint is None:
        return False
    with _suppress_os_error():
        os.remove(blueprint.path)
    return True


def _suppress_os_error():
    import contextlib

    return contextlib.suppress(OSError)


# ---------------------------------------------------------------------------
# promotion
# ---------------------------------------------------------------------------

def promote(survey, section, title, description="", tags=None, kind="layout",
            notes="", bid=None, now=None) -> tuple[bool, str, Blueprint | None]:
    """Turn one survey into a pending blueprint. Returns (ok, detail, blueprint).

    The blueprint is *pending* until a human judges it, and it stores the
    survey's own ASCII verbatim — the map is evidence, not something the sidecar
    redraws.
    """
    if not isinstance(survey, dict) or not survey.get("available"):
        return False, "survey unavailable — nothing to promote", None
    if section not in SECTIONS:
        return False, f"section must be one of {SECTIONS}, not {section!r}", None
    if kind not in KINDS:
        return False, f"kind must be one of {KINDS}, not {kind!r}", None
    stamp = _now(now)
    bid = _slug(bid or title or f"{section}-{len(load_blueprints()) + 1}")
    if get_blueprint(bid) is not None:
        return False, f"a blueprint named {bid!r} already exists", None
    layer = _favourite_layer(survey)
    blueprint = Blueprint(
        id=bid,
        section=section,
        title=str(title).strip(),
        kind=kind,
        description=str(description or ""),
        tags=[str(t) for t in (tags or [])],
        outcome=OUTCOME_PENDING,
        source_run=str(survey.get("run_id") or ""),
        source_survey=str(survey.get("ascii_path") or ""),
        source_day=survey.get("day"),
        ascii=(layer or {}).get("ascii") or "",
        legend=(layer or {}).get("legend") or "",
        bounds=(layer or {}).get("bounds"),
        center=(survey.get("map") or {}).get("center"),
        notes=str(notes or ""),
        created_at=stamp,
        updated_at=stamp,
    )
    path = save_blueprint(blueprint)
    blueprint.path = path
    return True, f"promoted {blueprint.id} -> {os.path.relpath(path, config.BASE_DIR)}", blueprint


def _favourite_layer(survey):
    """Prefer the fine layer: a blueprint is about a specific rectangle."""
    layers = (survey or {}).get("ascii_layers") or {}
    return layers.get("terrain") or layers.get("overview")


def judge(bid, verdict, run_id=None, note="", application_id=None) -> tuple[bool, str]:
    """Record whether a blueprint helped or failed, and move its counters."""
    with _locked_store():
        return _judge_unlocked(bid, verdict, run_id, note, application_id)


def _judge_unlocked(bid, verdict, run_id=None, note="", application_id=None):
    blueprint = get_blueprint(bid)
    if blueprint is None:
        return False, f"no blueprint named {bid!r}"
    if verdict not in (OUTCOME_HELPED, OUTCOME_FAILED):
        return False, f"verdict must be helped or failed, not {verdict!r}"
    if application_id and application_id in blueprint.verdict_ids:
        return True, f"{blueprint.id} verdict already applied ({verdict})"
    blueprint.outcome = verdict
    blueprint.times_used = blueprint.times_used + 1
    record = blueprint.to_dict()
    outcomes._apply_verdict_counters(record, verdict, run_id)
    for key in ("times_helped", "times_failed", "confidence", "times_used"):
        setattr(blueprint, key, record[key])
    blueprint.source_runs = list(record.get("source_runs") or [])
    if note:
        blueprint.notes = (blueprint.notes + "\n" + note).strip() if blueprint.notes else note
    blueprint.updated_at = _now()
    if application_id:
        blueprint.verdict_ids.append(application_id)
    _save_blueprint_unlocked(blueprint)
    return True, f"{blueprint.id} -> {verdict} (confidence {blueprint.confidence})"


def retire(bid, reason="") -> tuple[bool, str]:
    blueprint = get_blueprint(bid)
    if blueprint is None:
        return False, f"no blueprint named {bid!r}"
    blueprint.outcome = OUTCOME_RETIRED
    if reason:
        blueprint.notes = (blueprint.notes + "\n" + reason).strip() \
            if blueprint.notes else reason
    blueprint.updated_at = _now()
    save_blueprint(blueprint)
    return True, f"{blueprint.id} retired"


# What a UI may change. ``ascii``, ``legend``, ``bounds``, ``center`` and the
# ``source_*`` provenance are *evidence* — the survey the layout came from — so
# they are read-only here: editing them would let a UI rewrite what the agent
# actually saw.
EDITABLE_BLUEPRINT_FIELDS = (
    "title", "description", "tags", "notes", "kind", "outcome", "section",
)


def edit(bid, changes, actor="dashboard", note="") -> tuple[bool, str]:
    """Edit one blueprint. Returns (ok, detail).

    The merged record is validated (section/kind/outcome enums) before anything
    is written, and every successful edit is appended to the memory edit trail.
    """
    from smartrim import data as _data

    blueprint = get_blueprint(bid)
    if blueprint is None:
        return False, f"no blueprint named {bid!r}"
    changes = changes or {}
    unknown = sorted(set(changes) - set(EDITABLE_BLUEPRINT_FIELDS))
    if unknown:
        return False, f"not editable (evidence or unknown): {', '.join(unknown)}"
    if not changes:
        return False, "nothing to change"

    before = blueprint.to_dict()
    merged = dict(before)
    for key, value in changes.items():
        if key == "tags":
            merged["tags"] = [t.strip() for t in
                              str(value or "").split(",") if t.strip()]
        else:
            merged[key] = str(value if value is not None else "")
    if merged["section"] not in SECTIONS:
        return False, f"section must be one of {SECTIONS}, not {merged['section']!r}"
    if merged["kind"] not in KINDS:
        return False, f"kind must be one of {KINDS}, not {merged['kind']!r}"
    if merged["outcome"] not in OUTCOMES:
        return False, (f"outcome must be one of {OUTCOMES}, "
                       f"not {merged['outcome']!r}")
    if not merged["title"].strip():
        return False, "title must not be empty"

    for key, value in merged.items():
        if key in EDITABLE_BLUEPRINT_FIELDS and key != "tags":
            setattr(blueprint, key, value)
    blueprint.tags = merged["tags"]
    blueprint.updated_at = _now()
    previous = blueprint.path
    save_blueprint(blueprint)
    # A section change moves the file: the old one must not linger, or the
    # loader finds a stale record under the old section.
    if previous and previous != blueprint.path:
        import contextlib

        with contextlib.suppress(OSError):
            os.remove(previous)
    _data.record_edit("blueprint", bid, changes, actor=actor, note=note)
    changed = sorted(k for k in changes if before.get(k) != merged.get(k))
    return True, (f"blueprint {bid} updated "
                  f"({', '.join(changed) or 'no change'})")


# ---------------------------------------------------------------------------
# retrieval (planner + tool-maker)
# ---------------------------------------------------------------------------

def retrieve(section=None, tags=None, outcome=None, limit=5,
             include_cautionary=True) -> list[Blueprint]:
    """Rank blueprints for a prompt: proven first, then confidence, then recency.

    ``include_cautionary=False`` is the "build on this" query; the default is
    the planning query, where knowing what *failed* is as important as knowing
    what worked.
    """
    candidates = load_blueprints(section=section, outcome=outcome)
    if not include_cautionary:
        candidates = [b for b in candidates if b.usable]
    wanted = {str(t).lower() for t in (tags or [])}

    def score(blueprint):
        tag_hits = len(wanted & {t.lower() for t in blueprint.tags})
        return (
            -blueprint.times_helped,      # most-proven first
            -tag_hits,
            blueprint.times_failed,       # ... then least-failed
            -blueprint.confidence,
            blueprint.updated_at or "",
        )

    ranked = sorted(candidates, key=score)
    return ranked[:limit] if limit else ranked


def prompt_lines(blueprints, limit=3) -> str:
    """A compact block for an LLM prompt: what exists, and what happened to it."""
    chosen = blueprints[:limit]
    if not chosen:
        return "(no blueprints yet)"
    lines = []
    for blueprint in chosen:
        counters = (f"{blueprint.times_helped}h/{blueprint.times_failed}f"
                    if (blueprint.times_helped or blueprint.times_failed) else "unproven")
        lines.append(
            f"- {blueprint.id} [{blueprint.kind}, {blueprint.section}, "
            f"{blueprint.outcome}, {counters}] {blueprint.title} "
            f"(tags: {', '.join(blueprint.tags) or 'none'})")
    return "\n".join(lines)


def summary() -> dict:
    blueprints = load_blueprints()
    counts = {"total": len(blueprints)}
    for outcome in OUTCOMES:
        counts[outcome] = sum(1 for b in blueprints if b.outcome == outcome)
    counts["cautionary"] = sum(1 for b in blueprints if b.kind == "cautionary")
    counts["by_section"] = {}
    for blueprint in blueprints:
        counts["by_section"][blueprint.section] = \
            counts["by_section"].get(blueprint.section, 0) + 1
    return counts


def index_path(create=False) -> str:
    """A derived lookup cache, rebuilt on demand — never the authority."""
    path = os.path.join(config.CONTROL_DIR, "blueprints.json")
    if create:
        os.makedirs(config.CONTROL_DIR, exist_ok=True)
    return path


def rebuild_index(create=False) -> str | None:
    """Write the derived lookup index. Returns the path, or None unwritable."""
    path = index_path(create=True)
    rows = [{
        "id": b.id, "section": b.section, "kind": b.kind, "outcome": b.outcome,
        "tags": b.tags, "confidence": b.confidence,
        "times_helped": b.times_helped, "times_failed": b.times_failed,
        "path": b.path,
    } for b in load_blueprints()]
    try:
        tmp = path + ".tmp"
        with open(tmp, "w", encoding="utf-8") as f:
            for row in rows:
                f.write(json.dumps(row, default=str) + "\n")
        os.replace(tmp, path)
    except OSError:
        return None
    return path


__all__ = [
    "EDITABLE_BLUEPRINT_FIELDS",
    "KINDS",
    "OUTCOMES",
    "OUTCOME_FAILED",
    "OUTCOME_HELPED",
    "OUTCOME_PENDING",
    "OUTCOME_RETIRED",
    "SECTIONS",
    "Blueprint",
    "blueprint_path",
    "blueprints_dir",
    "delete_blueprint",
    "get_blueprint",
    "judge",
    "load_blueprints",
    "promote",
    "prompt_lines",
    "rebuild_index",
    "retire",
    "retrieve",
    "save_blueprint",
    "summary",
]
