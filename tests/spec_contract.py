"""Minimal OpenAPI contract checker for mocked KSeF payloads.

Validates a JSON-like object against a component schema of spec/openapi.json
(KSeF PROD): required keys, basic JSON types, enums, nested objects/arrays,
allOf/$ref resolution. Unknown keys are allowed (the API may add fields).
No third-party dependency (jsonschema is not installed).
"""
import json
import re
from pathlib import Path

_SPEC_DIR = Path(__file__).resolve().parent.parent / "spec"
_SPEC = json.loads((_SPEC_DIR / "openapi.json").read_text(encoding="utf-8"))
_SCHEMAS = _SPEC["components"]["schemas"]
_SCHEMAS_BY_FILE = {"openapi.json": _SCHEMAS}


def _schemas_for(spec):
    """Component schemas of spec/<spec> (e.g. "openapi-test.json"); None = PROD spec/openapi.json."""
    name = spec or "openapi.json"
    if name not in _SCHEMAS_BY_FILE:
        data = json.loads((_SPEC_DIR / name).read_text(encoding="utf-8"))
        _SCHEMAS_BY_FILE[name] = data["components"]["schemas"]
    return _SCHEMAS_BY_FILE[name]

_DATETIME = re.compile(r"^\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}(\.\d+)?(Z|[+-]\d{2}:\d{2})$")
_DATE = re.compile(r"^\d{4}-\d{2}-\d{2}$")


def _resolve(schema, schemas=None):
    """Resolve $ref / allOf into one flat schema dict."""
    schemas = _SCHEMAS if schemas is None else schemas
    if "$ref" in schema:
        return _resolve(schemas[schema["$ref"].rsplit("/", 1)[-1]], schemas)
    if "allOf" in schema:
        merged = {k: v for k, v in schema.items() if k != "allOf"}
        required = list(merged.get("required", []))
        props = dict(merged.get("properties", {}))
        for part in schema["allOf"]:
            part = _resolve(part, schemas)
            required += part.get("required", [])
            props.update(part.get("properties", {}))
            for key in ("type", "enum", "pattern", "items", "format", "minimum", "maximum",
                        "exclusiveMinimum", "exclusiveMaximum", "minItems", "maxItems",
                        "minLength", "maxLength", "nullable"):
                if key in part and key not in merged:
                    merged[key] = part[key]
        merged["required"] = required
        if props:
            merged["properties"] = props
        return merged
    return schema


def _range_errors(schema, num, path):
    """minimum/maximum plus exclusive bounds (OpenAPI 3.0 boolean or 3.1 numeric form)."""
    errors = []
    lo, hi = schema.get("minimum"), schema.get("maximum")
    xlo, xhi = schema.get("exclusiveMinimum"), schema.get("exclusiveMaximum")
    if xlo is True:
        xlo, lo = lo, None
    if xhi is True:
        xhi, hi = hi, None
    if lo is not None and num < lo:
        errors.append(f"{path}: {num} below minimum {lo}")
    if hi is not None and num > hi:
        errors.append(f"{path}: {num} above maximum {hi}")
    if isinstance(xlo, (int, float)) and not isinstance(xlo, bool) and num <= xlo:
        errors.append(f"{path}: {num} not above exclusiveMinimum {xlo}")
    if isinstance(xhi, (int, float)) and not isinstance(xhi, bool) and num >= xhi:
        errors.append(f"{path}: {num} not below exclusiveMaximum {xhi}")
    return errors


def validate(schema, obj, path="$", spec=None):
    """Return a list of contract violations (empty list = obj matches the schema).

    `schema` is a component name (str) or an inline schema dict. `spec` optionally names
    another file under spec/ (e.g. "openapi-test.json"); default is PROD spec/openapi.json.
    """
    schemas = _schemas_for(spec)
    if isinstance(schema, str):
        schema = schemas[schema]
    schema = _resolve(schema, schemas)
    if obj is None:
        return [] if schema.get("nullable") else [f"{path}: null not allowed"]

    errors = []
    typ = schema.get("type")
    if "enum" in schema and obj not in schema["enum"]:
        errors.append(f"{path}: {obj!r} not in enum {schema['enum']}")
    if typ == "object" or "properties" in schema:
        if not isinstance(obj, dict):
            return errors + [f"{path}: expected object, got {type(obj).__name__}"]
        for key in schema.get("required", []):
            if key not in obj:
                errors.append(f"{path}.{key}: required field missing")
        for key, sub in schema.get("properties", {}).items():
            if key in obj:
                errors += validate(sub, obj[key], f"{path}.{key}", spec)
    elif typ == "array":
        if not isinstance(obj, list):
            return errors + [f"{path}: expected array, got {type(obj).__name__}"]
        if "minItems" in schema and len(obj) < schema["minItems"]:
            errors.append(f"{path}: fewer than minItems {schema['minItems']}")
        if "maxItems" in schema and len(obj) > schema["maxItems"]:
            errors.append(f"{path}: more than maxItems {schema['maxItems']}")
        for i, item in enumerate(obj):
            errors += validate(schema.get("items", {}), item, f"{path}[{i}]", spec)
    elif typ == "string":
        if not isinstance(obj, str):
            return errors + [f"{path}: expected string, got {type(obj).__name__}"]
        fmt = schema.get("format")
        if fmt == "date-time" and not _DATETIME.match(obj):
            errors.append(f"{path}: {obj!r} is not an RFC3339 date-time (timezone required)")
        if fmt == "date" and not _DATE.match(obj):
            errors.append(f"{path}: {obj!r} is not a date")
        if "pattern" in schema and not re.search(schema["pattern"], obj):
            errors.append(f"{path}: {obj!r} does not match pattern")
        if "minLength" in schema and len(obj) < schema["minLength"]:
            errors.append(f"{path}: shorter than minLength {schema['minLength']}")
        if "maxLength" in schema and len(obj) > schema["maxLength"]:
            errors.append(f"{path}: longer than maxLength {schema['maxLength']}")
    elif typ in ("integer", "number"):
        ok = (int,) if typ == "integer" else (int, float)
        if isinstance(obj, bool) or not isinstance(obj, ok):
            errors.append(f"{path}: expected {typ}, got {type(obj).__name__}")
        else:
            errors += _range_errors(schema, obj, path)
    elif typ == "boolean":
        if not isinstance(obj, bool):
            errors.append(f"{path}: expected boolean, got {type(obj).__name__}")
    return errors


def assert_matches(schema_name, obj, spec=None):
    errors = validate(schema_name, obj, spec=spec)
    assert not errors, f"{schema_name} contract violations: {errors}"


def param_names(path, method, where):
    """Names of query/header/path parameters declared for an operation."""
    op = _SPEC["paths"][path][method]
    return {p["name"] for p in op.get("parameters", []) if p["in"] == where}


def request_schema(path, method):
    """Request body schema (resolved) of an operation, JSON content."""
    body = _SPEC["paths"][path][method]["requestBody"]["content"]["application/json"]["schema"]
    return _resolve(body)
