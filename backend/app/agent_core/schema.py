"""A small subset of JSON Schema, for validating tool input."""

import math
import re
from typing import Any


def validate(schema: dict[str, Any], value: Any, path: str = "input") -> str | None:
    """The first way ``value`` breaks ``schema``, or None. Supports ``type`` (object, string,
    integer, number, boolean), ``properties``, ``required``, ``additionalProperties: false``,
    ``minLength``, ``maxLength``, ``pattern``, ``enum``, ``minimum`` and ``maximum``."""
    kind = schema.get("type")
    if kind == "object":
        if not isinstance(value, dict):
            return f"{path} must be an object"
        properties: dict[str, Any] = schema.get("properties", {})
        for key in schema.get("required", []):
            if key not in value:
                return f"{path}.{key} is required"
        if schema.get("additionalProperties") is False:
            extra = sorted(str(k) for k in value if k not in properties)
            if extra:
                return f"{path} has unknown keys: {', '.join(k[:40] for k in extra[:5])}"
        for key, sub in properties.items():
            if key in value:
                problem = validate(sub, value[key], f"{path}.{key}")
                if problem:
                    return problem
        return None
    if kind == "string":
        if not isinstance(value, str):
            return f"{path} must be a string"
        if len(value) < schema.get("minLength", 0):
            return f"{path} must have at least {schema['minLength']} characters"
        if "maxLength" in schema and len(value) > schema["maxLength"]:
            return f"{path} must have at most {schema['maxLength']} characters"
        if "pattern" in schema and not re.fullmatch(schema["pattern"], value):
            return f"{path} has the wrong form ({schema.get('description', schema['pattern'])})"
    elif kind == "integer":
        if isinstance(value, bool) or not isinstance(value, int):
            return f"{path} must be an integer"
        if "minimum" in schema and value < schema["minimum"]:
            return f"{path} must be at least {schema['minimum']}"
        if "maximum" in schema and value > schema["maximum"]:
            return f"{path} must be at most {schema['maximum']}"
    elif kind == "number":
        if (
            isinstance(value, bool)
            or not isinstance(value, (int, float))
            or not math.isfinite(value)
        ):
            return f"{path} must be a number"
        if "minimum" in schema and value < schema["minimum"]:
            return f"{path} must be at least {schema['minimum']}"
        if "maximum" in schema and value > schema["maximum"]:
            return f"{path} must be at most {schema['maximum']}"
    elif kind == "boolean":
        if not isinstance(value, bool):
            return f"{path} must be true or false"
    if "enum" in schema and value not in schema["enum"]:
        return f"{path} must be one of: {', '.join(map(str, schema['enum']))}"
    return None
