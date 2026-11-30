"""Dependency-free validation for SmartRim's JSON records and JSONL ledgers.

The bundled schemas use Draft 2020-12 vocabulary.  This module implements the
subset they need (types, required/properties, items, additionalProperties,
enums, numeric/string/array/object constraints, combinators, patterns, and
formats).  Unsupported validation keywords raise :class:`SchemaError` instead
of being silently ignored.

Public entry points:

* ``validate_advice``, ``validate_end``, ``validate_lesson``, and
  ``validate_snapshot`` validate one record and raise ``SchemaValidationError``.
* ``validate_records(records, schema_name)`` validates a batch before a write.
* ``validation_issues``/``is_valid`` are non-raising alternatives for callers
  that want to collect or inspect errors.
* ``validate_json`` and ``validate_jsonl`` return source/line-aware issues for
  CI and repair tools.
* ``python -m smartrim.schema_validation`` validates the tracked lesson store
  and snapshot fixture.

Unknown object properties remain allowed by default because lesson provenance
and raw game snapshot payloads are intentionally extensible.  Schemas can still
close a specific object with ``additionalProperties: false``.
"""

from __future__ import annotations

import argparse
import json
import math
import os
import re
import sys
from collections.abc import Iterable, Mapping
from dataclasses import dataclass, replace
from datetime import date, datetime
from pathlib import Path
from typing import Any

SCHEMA_NAMES = ("advice", "advice_lifecycle", "end", "lesson", "snapshot", "task")


def _find_default_schema_dir() -> Path:
    """Find schemas in a source checkout, wheel data directory, or package data."""

    module = Path(__file__).resolve()
    configured = os.getenv("SMARTRIM_DATA_DIR", "").strip()
    candidates = (
        Path(configured) / "schemas" if configured else None,
        module.parents[2] / "schemas",  # repository src layout / editable install
        module.parents[1] / "schemas",  # site-packages/schemas data-files layout
        module.parent / "schemas",  # smartrim/schemas package-data layout
        Path(sys.prefix) / "schemas",  # setuptools data-files layout
        Path.cwd() / "schemas",
    )
    existing = [path for path in candidates if path is not None and path.is_dir()]
    return existing[0] if existing else candidates[1]


def _find_default_repository_root() -> Path:
    configured = os.getenv("SMARTRIM_DATA_DIR", "").strip()
    if configured:
        return Path(configured)
    source_root = Path(__file__).resolve().parents[2]
    if (source_root / "pyproject.toml").is_file() and (source_root / "schemas").is_dir():
        return source_root
    return Path.cwd()


DEFAULT_SCHEMA_DIR = _find_default_schema_dir()
TRACKED_SCHEMA_FILES = {
    "memory/lessons.jsonl": "lesson",
    "tests/fixtures/snapshot_day13.json": "snapshot",
}

PathPart = str | int
SchemaLike = str | os.PathLike[str] | Mapping[str, Any] | bool


class SchemaError(ValueError):
    """A schema is missing, malformed, or uses an unsupported keyword."""


@dataclass(frozen=True)
class ValidationIssue:
    """One validation failure, with instance and schema locations."""

    path: tuple[PathPart, ...]
    message: str
    keyword: str
    schema_path: tuple[PathPart, ...] = ()
    source: str | None = None
    line: int | None = None

    def __str__(self) -> str:
        location = format_path(self.path)
        if self.source is not None:
            location = f"{self.source}:{self.line or 1}: {location}"
        return f"{location}: {self.message}"


class SchemaValidationError(ValueError):
    """Raised when one record or a batch does not conform to its schema."""

    def __init__(self, issues: Iterable[ValidationIssue], *, schema_name: str | None = None):
        self.issues = list(issues)
        self.schema_name = schema_name
        label = schema_name or "record"
        details = "\n".join(f"  - {issue}" for issue in self.issues)
        super().__init__(f"{label} failed schema validation:\n{details}")


_ANNOTATION_KEYWORDS = {
    "$schema",
    "$id",
    "$anchor",
    "$comment",
    "title",
    "description",
    "default",
    "examples",
    "deprecated",
    "readOnly",
    "writeOnly",
}
_SUPPORTED_KEYWORDS = _ANNOTATION_KEYWORDS | {
    "type",
    "required",
    "properties",
    "additionalProperties",
    "items",
    "enum",
    "const",
    "minimum",
    "maximum",
    "exclusiveMinimum",
    "exclusiveMaximum",
    "multipleOf",
    "minLength",
    "maxLength",
    "pattern",
    "format",
    "minItems",
    "maxItems",
    "uniqueItems",
    "minProperties",
    "maxProperties",
    "allOf",
    "anyOf",
    "oneOf",
    "not",
    "if",
    "then",
    "else",
}
_JSON_TYPES = {"null", "boolean", "object", "array", "number", "integer", "string"}
_FORMATS = {"date", "date-time", "smartrim-local-date-time"}
_DATE_RE = re.compile(r"^\d{4}-\d{2}-\d{2}$")
_LOCAL_DATE_TIME_RE = re.compile(
    r"^\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}(?:\.\d+)?$"
)
_RFC3339_RE = re.compile(
    r"^\d{4}-\d{2}-\d{2}[Tt]\d{2}:\d{2}:\d{2}"
    r"(?:\.\d+)?(?:[Zz]|[+-]\d{2}:\d{2})$"
)
_IDENTIFIER_RE = re.compile(r"^[A-Za-z_][A-Za-z0-9_]*$")


def format_path(path: tuple[PathPart, ...]) -> str:
    """Render an instance path as ``$.actions[0].rank``."""

    out = "$"
    for part in path:
        if isinstance(part, int):
            out += f"[{part}]"
        elif _IDENTIFIER_RE.fullmatch(part):
            out += f".{part}"
        else:
            out += f"[{json.dumps(part, ensure_ascii=False)}]"
    return out


def _schema_label(schema: SchemaLike) -> str:
    if isinstance(schema, str):
        return Path(schema).name
    if isinstance(schema, os.PathLike):
        return Path(schema).name
    if isinstance(schema, Mapping):
        return str(schema.get("title") or "record")
    return "record"


def load_schema(
    schema: SchemaLike,
    *,
    schemas_dir: str | os.PathLike[str] | None = None,
) -> Mapping[str, Any] | bool:
    """Load and check a named bundled schema, an explicit path, or a mapping.

    ``schemas_dir`` overrides the repository's ``schemas/`` directory.  Bare
    names such as ``"lesson"`` and ``"lesson.schema.json"`` are resolved there;
    paths are never interpolated into a schema name.
    """

    if isinstance(schema, (Mapping, bool)):
        loaded: Any = schema
    else:
        raw = os.fspath(schema)
        directory = Path(schemas_dir) if schemas_dir is not None else DEFAULT_SCHEMA_DIR
        if raw in SCHEMA_NAMES:
            path = directory / f"{raw}.schema.json"
        elif Path(raw).name == raw and raw.endswith(".schema.json"):
            path = directory / raw
        else:
            path = Path(raw)
        try:
            loaded = json.loads(path.read_text(encoding="utf-8"))
        except OSError as exc:
            raise SchemaError(f"cannot read schema {path}: {exc}") from exc
        except json.JSONDecodeError as exc:
            raise SchemaError(
                f"invalid JSON in schema {path}:{exc.lineno}:{exc.colno}: {exc.msg}"
            ) from exc
    check_schema(loaded)
    return loaded


def check_schema(schema: SchemaLike) -> None:
    """Raise ``SchemaError`` unless the schema uses the supported subset."""

    _check_schema(schema, ())


def _check_schema(schema: Any, path: tuple[PathPart, ...]) -> None:
    location = format_path(path)
    if isinstance(schema, bool):
        return
    if not isinstance(schema, Mapping):
        raise SchemaError(f"{location}: schema must be an object or boolean")

    if any(not isinstance(key, str) for key in schema):
        raise SchemaError(f"{location}: schema keyword names must be strings")
    unknown = sorted(set(schema) - _SUPPORTED_KEYWORDS)
    if unknown:
        raise SchemaError(f"{location}: unsupported schema keyword(s): {', '.join(unknown)}")

    if "type" in schema:
        types = schema["type"]
        if isinstance(types, str):
            types = [types]
        if (
            not isinstance(types, list)
            or not types
            or any(not isinstance(item, str) or item not in _JSON_TYPES for item in types)
            or len(set(types)) != len(types)
        ):
            raise SchemaError(f"{location}.type: expected distinct JSON type names")

    if "required" in schema:
        required = schema["required"]
        if (
            not isinstance(required, list)
            or any(not isinstance(item, str) for item in required)
            or len(set(required)) != len(required)
        ):
            raise SchemaError(f"{location}.required: expected a list of distinct strings")

    if "enum" in schema and (not isinstance(schema["enum"], list) or not schema["enum"]):
        raise SchemaError(f"{location}.enum: expected a non-empty list")

    if "properties" in schema:
        properties = schema["properties"]
        if not isinstance(properties, Mapping):
            raise SchemaError(f"{location}.properties: expected an object")
        if any(not isinstance(key, str) for key in properties):
            raise SchemaError(f"{location}.properties: property names must be strings")
        for key, subschema in properties.items():
            _check_schema(subschema, (*path, "properties", key))

    for keyword in ("additionalProperties", "items", "not", "if", "then", "else"):
        if keyword in schema:
            _check_schema(schema[keyword], (*path, keyword))

    for keyword in ("allOf", "anyOf", "oneOf"):
        if keyword not in schema:
            continue
        subschemas = schema[keyword]
        if not isinstance(subschemas, list) or not subschemas:
            raise SchemaError(f"{location}.{keyword}: expected a non-empty list of schemas")
        for index, subschema in enumerate(subschemas):
            _check_schema(subschema, (*path, keyword, index))

    for keyword in (
        "minimum",
        "maximum",
        "exclusiveMinimum",
        "exclusiveMaximum",
        "multipleOf",
    ):
        if keyword in schema and not _is_number(schema[keyword]):
            raise SchemaError(f"{location}.{keyword}: expected a number")
    if "multipleOf" in schema and schema["multipleOf"] <= 0:
        raise SchemaError(f"{location}.multipleOf: must be greater than zero")

    for keyword in ("minLength", "maxLength", "minItems", "maxItems", "minProperties", "maxProperties"):
        if keyword in schema:
            value = schema[keyword]
            if not isinstance(value, int) or isinstance(value, bool) or value < 0:
                raise SchemaError(f"{location}.{keyword}: expected a non-negative integer")

    if "uniqueItems" in schema and not isinstance(schema["uniqueItems"], bool):
        raise SchemaError(f"{location}.uniqueItems: expected a boolean")

    if "pattern" in schema:
        if not isinstance(schema["pattern"], str):
            raise SchemaError(f"{location}.pattern: expected a string")
        try:
            re.compile(schema["pattern"])
        except re.error as exc:
            raise SchemaError(f"{location}.pattern: invalid regular expression: {exc}") from exc

    if "format" in schema:
        format_name = schema["format"]
        if not isinstance(format_name, str) or format_name not in _FORMATS:
            raise SchemaError(
                f"{location}.format: unsupported format {format_name!r}; "
                f"expected one of {sorted(_FORMATS)}"
            )


def _is_number(value: Any) -> bool:
    if isinstance(value, bool):
        return False
    if isinstance(value, int):
        return True
    return isinstance(value, float) and math.isfinite(value)


def _matches_type(value: Any, expected: str) -> bool:
    if expected == "null":
        return value is None
    if expected == "boolean":
        return isinstance(value, bool)
    if expected == "object":
        return isinstance(value, dict)
    if expected == "array":
        return isinstance(value, list)
    if expected == "string":
        return isinstance(value, str)
    if expected == "number":
        return _is_number(value)
    if expected == "integer":
        return _is_number(value) and (isinstance(value, int) or value.is_integer())
    return False


def _json_equal(left: Any, right: Any) -> bool:
    """JSON equality where booleans are not numbers and 1 equals 1.0."""

    if isinstance(left, bool) or isinstance(right, bool):
        return isinstance(left, bool) and isinstance(right, bool) and left == right
    if _is_number(left) and _is_number(right):
        return left == right
    if isinstance(left, list) and isinstance(right, list):
        return len(left) == len(right) and all(
            _json_equal(a, b) for a, b in zip(left, right, strict=True)
        )
    if isinstance(left, dict) and isinstance(right, dict):
        return left.keys() == right.keys() and all(
            _json_equal(left[key], right[key]) for key in left
        )
    return type(left) is type(right) and left == right


def _valid_format(value: str, format_name: str) -> bool:
    try:
        if format_name == "date":
            return bool(_DATE_RE.fullmatch(value)) and bool(date.fromisoformat(value))
        if format_name == "smartrim-local-date-time":
            return bool(_LOCAL_DATE_TIME_RE.fullmatch(value)) and bool(
                datetime.fromisoformat(value)
            )
        if format_name == "date-time":
            if not _RFC3339_RE.fullmatch(value):
                return False
            normalized = value.replace("t", "T")
            if normalized.endswith(("Z", "z")):
                normalized = normalized[:-1] + "+00:00"
            return bool(datetime.fromisoformat(normalized))
    except ValueError:
        return False
    return False


def _add_issue(
    issues: list[ValidationIssue],
    path: tuple[PathPart, ...],
    schema_path: tuple[PathPart, ...],
    keyword: str,
    message: str,
) -> None:
    issues.append(ValidationIssue(path, message, keyword, schema_path))


def _validate(
    instance: Any,
    schema: Mapping[str, Any] | bool,
    path: tuple[PathPart, ...],
    schema_path: tuple[PathPart, ...],
    issues: list[ValidationIssue],
) -> None:
    if schema is True:
        return
    if schema is False:
        _add_issue(issues, path, schema_path, "false", "value is forbidden by the schema")
        return

    if "type" in schema:
        expected = schema["type"]
        types = [expected] if isinstance(expected, str) else expected
        if not any(_matches_type(instance, item) for item in types):
            _add_issue(
                issues,
                path,
                (*schema_path, "type"),
                "type",
                f"expected {' or '.join(types)}, got {_type_name(instance)}",
            )
            return

    if "const" in schema and not _json_equal(instance, schema["const"]):
        _add_issue(issues, path, (*schema_path, "const"), "const", f"expected {schema['const']!r}")

    if "enum" in schema and not any(_json_equal(instance, item) for item in schema["enum"]):
        allowed = ", ".join(repr(item) for item in schema["enum"])
        _add_issue(issues, path, (*schema_path, "enum"), "enum", f"expected one of {allowed}")

    for index, subschema in enumerate(schema.get("allOf", [])):
        _validate(instance, subschema, path, (*schema_path, "allOf", index), issues)

    if "anyOf" in schema:
        failures: list[list[ValidationIssue]] = []
        for index, subschema in enumerate(schema["anyOf"]):
            branch_issues: list[ValidationIssue] = []
            _validate(instance, subschema, path, (*schema_path, "anyOf", index), branch_issues)
            if not branch_issues:
                break
            failures.append(branch_issues)
        else:
            best_index, best = min(enumerate(failures, 1), key=lambda item: len(item[1]))
            details = "; ".join(str(issue) for issue in best[:3])
            message = f"does not match any of {len(failures)} allowed alternatives"
            if details:
                message += f"; closest alternative {best_index}: {details}"
            _add_issue(issues, path, (*schema_path, "anyOf"), "anyOf", message)

    if "oneOf" in schema:
        matches = 0
        failures = []
        for index, subschema in enumerate(schema["oneOf"]):
            branch_issues = []
            _validate(instance, subschema, path, (*schema_path, "oneOf", index), branch_issues)
            if branch_issues:
                failures.append(branch_issues)
            else:
                matches += 1
        if matches != 1:
            message = f"expected exactly one matching alternative, matched {matches}"
            if matches == 0 and failures:
                best = min(failures, key=len)
                details = "; ".join(str(issue) for issue in best[:3])
                if details:
                    message += f"; closest alternative: {details}"
            _add_issue(issues, path, (*schema_path, "oneOf"), "oneOf", message)

    if "not" in schema:
        branch_issues: list[ValidationIssue] = []
        _validate(instance, schema["not"], path, (*schema_path, "not"), branch_issues)
        if not branch_issues:
            _add_issue(issues, path, (*schema_path, "not"), "not", "value matches a forbidden schema")

    if "if" in schema:
        condition_issues: list[ValidationIssue] = []
        _validate(instance, schema["if"], path, (*schema_path, "if"), condition_issues)
        branch = "then" if not condition_issues else "else"
        if branch in schema:
            _validate(instance, schema[branch], path, (*schema_path, branch), issues)

    if _is_number(instance):
        checks = (
            ("minimum", lambda value, bound: value >= bound, "greater than or equal to"),
            ("maximum", lambda value, bound: value <= bound, "less than or equal to"),
            ("exclusiveMinimum", lambda value, bound: value > bound, "greater than"),
            ("exclusiveMaximum", lambda value, bound: value < bound, "less than"),
        )
        for keyword, predicate, description in checks:
            if keyword in schema and not predicate(instance, schema[keyword]):
                _add_issue(
                    issues,
                    path,
                    (*schema_path, keyword),
                    keyword,
                    f"expected {description} {schema[keyword]}, got {instance}",
                )
        if "multipleOf" in schema:
            divisor = schema["multipleOf"]
            if isinstance(instance, int) and isinstance(divisor, int):
                matches = instance % divisor == 0
            else:
                try:
                    quotient = instance / divisor
                    matches = _is_number(quotient) and math.isclose(
                        quotient, round(quotient), rel_tol=1e-12, abs_tol=1e-12
                    )
                except OverflowError:
                    matches = False
            if not matches:
                _add_issue(
                    issues,
                    path,
                    (*schema_path, "multipleOf"),
                    "multipleOf",
                    f"expected a multiple of {divisor}, got {instance}",
                )

    if isinstance(instance, str):
        if "minLength" in schema and len(instance) < schema["minLength"]:
            _add_issue(
                issues,
                path,
                (*schema_path, "minLength"),
                "minLength",
                f"expected at least {schema['minLength']} character(s), got {len(instance)}",
            )
        if "maxLength" in schema and len(instance) > schema["maxLength"]:
            _add_issue(
                issues,
                path,
                (*schema_path, "maxLength"),
                "maxLength",
                f"expected at most {schema['maxLength']} character(s), got {len(instance)}",
            )
        if "pattern" in schema and re.search(schema["pattern"], instance) is None:
            _add_issue(
                issues,
                path,
                (*schema_path, "pattern"),
                "pattern",
                f"expected string matching {schema['pattern']!r}, got {instance!r}",
            )
        if "format" in schema and not _valid_format(instance, schema["format"]):
            _add_issue(
                issues,
                path,
                (*schema_path, "format"),
                "format",
                f"expected format {schema['format']!r}, got {instance!r}",
            )

    if isinstance(instance, list):
        if "minItems" in schema and len(instance) < schema["minItems"]:
            _add_issue(
                issues,
                path,
                (*schema_path, "minItems"),
                "minItems",
                f"expected at least {schema['minItems']} item(s), got {len(instance)}",
            )
        if "maxItems" in schema and len(instance) > schema["maxItems"]:
            _add_issue(
                issues,
                path,
                (*schema_path, "maxItems"),
                "maxItems",
                f"expected at most {schema['maxItems']} item(s), got {len(instance)}",
            )
        if schema.get("uniqueItems"):
            for index, item in enumerate(instance):
                if any(_json_equal(item, previous) for previous in instance[:index]):
                    _add_issue(
                        issues,
                        (*path, index),
                        (*schema_path, "uniqueItems"),
                        "uniqueItems",
                        "duplicate array item",
                    )
        if "items" in schema:
            for index, item in enumerate(instance):
                _validate(item, schema["items"], (*path, index), (*schema_path, "items"), issues)

    if isinstance(instance, dict):
        if "minProperties" in schema and len(instance) < schema["minProperties"]:
            _add_issue(
                issues,
                path,
                (*schema_path, "minProperties"),
                "minProperties",
                f"expected at least {schema['minProperties']} propert(ies), got {len(instance)}",
            )
        if "maxProperties" in schema and len(instance) > schema["maxProperties"]:
            _add_issue(
                issues,
                path,
                (*schema_path, "maxProperties"),
                "maxProperties",
                f"expected at most {schema['maxProperties']} propert(ies), got {len(instance)}",
            )
        for key in schema.get("required", []):
            if key not in instance:
                _add_issue(
                    issues,
                    (*path, key),
                    (*schema_path, "required"),
                    "required",
                    "missing required property",
                )
        properties = schema.get("properties", {})
        for key, subschema in properties.items():
            if key in instance:
                _validate(instance[key], subschema, (*path, key), (*schema_path, "properties", key), issues)
        additional = schema.get("additionalProperties", True)
        for key, value in instance.items():
            if key in properties:
                continue
            if additional is False:
                _add_issue(
                    issues,
                    (*path, key),
                    (*schema_path, "additionalProperties"),
                    "additionalProperties",
                    "additional property is not allowed",
                )
            elif additional is not True:
                _validate(
                    value,
                    additional,
                    (*path, key),
                    (*schema_path, "additionalProperties"),
                    issues,
                )


def _type_name(value: Any) -> str:
    if value is None:
        return "null"
    if isinstance(value, bool):
        return "boolean"
    if isinstance(value, dict):
        return "object"
    if isinstance(value, list):
        return "array"
    if isinstance(value, str):
        return "string"
    if isinstance(value, int):
        return "integer"
    if isinstance(value, float):
        return "number"
    return type(value).__name__


def validation_issues(
    record: Any,
    schema: SchemaLike,
    *,
    schemas_dir: str | os.PathLike[str] | None = None,
) -> list[ValidationIssue]:
    """Return all issues for one record without raising on invalid data."""

    loaded = load_schema(schema, schemas_dir=schemas_dir)
    issues: list[ValidationIssue] = []
    _validate(record, loaded, (), (), issues)
    return issues


def is_valid(
    record: Any,
    schema: SchemaLike,
    *,
    schemas_dir: str | os.PathLike[str] | None = None,
) -> bool:
    """Return whether one record conforms; malformed schemas still raise."""

    return not validation_issues(record, schema, schemas_dir=schemas_dir)


def validate_record(
    record: Any,
    schema: SchemaLike,
    *,
    schemas_dir: str | os.PathLike[str] | None = None,
) -> None:
    """Validate one record, raising ``SchemaValidationError`` on any issue."""

    loaded = load_schema(schema, schemas_dir=schemas_dir)
    issues: list[ValidationIssue] = []
    _validate(record, loaded, (), (), issues)
    if issues:
        raise SchemaValidationError(issues, schema_name=_schema_label(schema))


def validate_records(
    records: Iterable[Any],
    schema: SchemaLike,
    *,
    schemas_dir: str | os.PathLike[str] | None = None,
) -> None:
    """Validate every record in a batch, reporting each record's array index."""

    loaded = load_schema(schema, schemas_dir=schemas_dir)
    issues: list[ValidationIssue] = []
    for index, record in enumerate(records):
        record_issues: list[ValidationIssue] = []
        _validate(record, loaded, (), (), record_issues)
        issues.extend(replace(issue, path=(index, *issue.path)) for issue in record_issues)
    if issues:
        raise SchemaValidationError(issues, schema_name=_schema_label(schema))


def validate_advice(record: Any, *, schemas_dir: str | os.PathLike[str] | None = None) -> None:
    """Validate one advice ledger record."""

    validate_record(record, "advice", schemas_dir=schemas_dir)


def validate_advice_lifecycle(
    record: Any, *, schemas_dir: str | os.PathLike[str] | None = None
) -> None:
    """Validate one advice/task lifecycle event."""

    validate_record(record, "advice_lifecycle", schemas_dir=schemas_dir)


def validate_task(
    record: Any, *, schemas_dir: str | os.PathLike[str] | None = None
) -> None:
    """Validate one task/advice-lifecycle task item."""

    validate_record(record, "task", schemas_dir=schemas_dir)


def validate_end(record: Any, *, schemas_dir: str | os.PathLike[str] | None = None) -> None:
    """Validate one run-end marker."""

    validate_record(record, "end", schemas_dir=schemas_dir)


def validate_lesson(record: Any, *, schemas_dir: str | os.PathLike[str] | None = None) -> None:
    """Validate one persisted lesson."""

    validate_record(record, "lesson", schemas_dir=schemas_dir)


def validate_snapshot(record: Any, *, schemas_dir: str | os.PathLike[str] | None = None) -> None:
    """Validate one daily or incident snapshot."""

    validate_record(record, "snapshot", schemas_dir=schemas_dir)


def _reject_constant(value: str) -> None:
    raise ValueError(f"non-standard JSON constant {value!r}")


def _unique_object(pairs: list[tuple[str, Any]]) -> dict[str, Any]:
    result: dict[str, Any] = {}
    for key, value in pairs:
        if key in result:
            raise ValueError(f"duplicate object key {key!r}")
        result[key] = value
    return result


def _parse_json(text: str) -> Any:
    return json.loads(text, parse_constant=_reject_constant, object_pairs_hook=_unique_object)


def _read_text(path: Path) -> tuple[str | None, ValidationIssue | None]:
    try:
        return path.read_text(encoding="utf-8"), None
    except (OSError, UnicodeError) as exc:
        return None, ValidationIssue((), f"cannot read file: {exc}", "read", source=str(path))


def _parse_issue(path: Path, line: int | None, exc: Exception) -> ValidationIssue:
    if isinstance(exc, json.JSONDecodeError):
        message = f"invalid JSON: {exc.msg} (column {exc.colno})"
        error_line = line or exc.lineno
    else:
        message = f"invalid JSON: {exc}"
        error_line = line
    return ValidationIssue((), message, "json", source=str(path), line=error_line)


def validate_json(
    path: str | os.PathLike[str],
    schema: SchemaLike,
    *,
    schemas_dir: str | os.PathLike[str] | None = None,
) -> list[ValidationIssue]:
    """Validate a JSON file and return source-aware issues (empty if valid)."""

    loaded = load_schema(schema, schemas_dir=schemas_dir)
    source = Path(path)
    text, read_issue = _read_text(source)
    if read_issue is not None:
        return [read_issue]
    try:
        record = _parse_json(text or "")
    except (json.JSONDecodeError, ValueError, RecursionError) as exc:
        return [_parse_issue(source, None, exc)]
    issues: list[ValidationIssue] = []
    _validate(record, loaded, (), (), issues)
    return [replace(issue, source=str(source), line=1) for issue in issues]


def validate_jsonl(
    path: str | os.PathLike[str],
    schema: SchemaLike,
    *,
    schemas_dir: str | os.PathLike[str] | None = None,
) -> list[ValidationIssue]:
    """Validate each non-blank JSONL line, retaining physical line numbers."""

    loaded = load_schema(schema, schemas_dir=schemas_dir)
    source = Path(path)
    text, read_issue = _read_text(source)
    if read_issue is not None:
        return [read_issue]
    issues: list[ValidationIssue] = []
    for line_number, line in enumerate((text or "").splitlines(), 1):
        if not line.strip():
            continue
        try:
            record = _parse_json(line)
        except (json.JSONDecodeError, ValueError, RecursionError) as exc:
            issues.append(_parse_issue(source, line_number, exc))
            continue
        record_issues: list[ValidationIssue] = []
        _validate(record, loaded, (), (), record_issues)
        issues.extend(
            replace(issue, source=str(source), line=line_number) for issue in record_issues
        )
    return issues


def validate_tracked_data(
    root: str | os.PathLike[str] | None = None,
    *,
    schemas_dir: str | os.PathLike[str] | None = None,
) -> dict[str, list[ValidationIssue]]:
    """Validate every tracked JSON/JSONL artifact claiming a bundled schema.

    Runtime ledgers and ignored archives are deliberately excluded.  Add new
    tracked examples to ``TRACKED_SCHEMA_FILES`` when introducing them.
    """

    base = Path(root) if root is not None else _find_default_repository_root()
    results: dict[str, list[ValidationIssue]] = {}
    for relative, schema_name in TRACKED_SCHEMA_FILES.items():
        path = base / relative
        if path.suffix == ".jsonl":
            results[relative] = validate_jsonl(path, schema_name, schemas_dir=schemas_dir)
        else:
            results[relative] = validate_json(path, schema_name, schemas_dir=schemas_dir)
    return results


def main(argv: list[str] | None = None) -> int:
    """CI entry point: validate all tracked schema-bearing data."""

    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument(
        "--root",
        type=Path,
        default=None,
        help="repository root (default: source checkout, or current directory when installed)",
    )
    parser.add_argument(
        "--schemas-dir",
        type=Path,
        default=None,
        help="override the bundled schemas directory",
    )
    args = parser.parse_args(argv)
    try:
        results = validate_tracked_data(args.root, schemas_dir=args.schemas_dir)
    except SchemaError as exc:
        print(f"schema error: {exc}", file=sys.stderr)
        return 2
    failed = False
    for relative, issues in results.items():
        if issues:
            failed = True
            for issue in issues:
                print(issue, file=sys.stderr)
        else:
            print(f"OK: {relative}")
    if failed:
        return 1
    print(f"Validated {len(results)} tracked schema-bearing file(s).")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

