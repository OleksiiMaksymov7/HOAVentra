"""A small JSON-Schema subset validator (type, required, properties, enum, items, minimum, pattern)."""
import json
import re
from pathlib import Path

from .util import FactoryError

SCHEMA_DIR = Path(__file__).resolve().parents[2] / "schemas"
_TYPES = {
    "object": dict,
    "array": list,
    "string": str,
    "boolean": bool,
    "number": (int, float),
    "integer": int,
    "null": type(None),
}
_cache = {}


def load(name):
    if name not in _cache:
        _cache[name] = json.loads((SCHEMA_DIR / (name + ".schema.json")).read_text(encoding="utf-8"))
    return _cache[name]


def _type_ok(value, expected):
    names = expected if isinstance(expected, list) else [expected]
    for name in names:
        py = _TYPES[name]
        if name in ("number", "integer") and isinstance(value, bool):
            continue
        if isinstance(value, py):
            return True
    return False


def errors(value, schema, path="$"):
    found = []
    if "type" in schema and not _type_ok(value, schema["type"]):
        return ["%s: expected %s, got %s" % (path, schema["type"], type(value).__name__)]
    if "enum" in schema and value not in schema["enum"]:
        found.append("%s: %r is not one of %s" % (path, value, schema["enum"]))
    if "const" in schema and value != schema["const"]:
        found.append("%s: must equal %r" % (path, schema["const"]))
    if isinstance(value, str) and "pattern" in schema and not re.search(schema["pattern"], value):
        found.append("%s: does not match %s" % (path, schema["pattern"]))
    if isinstance(value, (int, float)) and not isinstance(value, bool) and "minimum" in schema:
        if value < schema["minimum"]:
            found.append("%s: below minimum %s" % (path, schema["minimum"]))
    if isinstance(value, dict):
        for key in schema.get("required", []):
            if key not in value:
                found.append("%s: missing required property '%s'" % (path, key))
        props = schema.get("properties", {})
        for key, sub in props.items():
            if key in value:
                found.extend(errors(value[key], sub, "%s.%s" % (path, key)))
        extra = schema.get("additionalProperties", True)
        if extra is False:
            for key in value:
                if key not in props:
                    found.append("%s: unexpected property '%s'" % (path, key))
        elif isinstance(extra, dict):
            for key in value:
                if key not in props:
                    found.extend(errors(value[key], extra, "%s.%s" % (path, key)))
    if isinstance(value, list) and "items" in schema:
        for index, element in enumerate(value):
            found.extend(errors(element, schema["items"], "%s[%d]" % (path, index)))
    return found


def validate(value, name):
    problems = errors(value, load(name))
    if problems:
        raise FactoryError(
            "%s does not match its schema: %s" % (name, "; ".join(problems[:5])),
            code="schema_invalid",
            details={"schema": name, "errors": problems},
        )
    return value
