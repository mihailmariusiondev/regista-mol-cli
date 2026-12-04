"""Small JSON Schema validator for the supported municipal response shapes."""
import json
from importlib.resources import files  # nosemgrep: python37-compatibility-importlib2 -- importlib.resources is in the standard library since Python 3.9

SCHEMAS = json.loads(files(__package__).joinpath("responses.json").read_text(encoding="utf-8"))
TYPES = {"object": dict, "array": list, "integer": int, "string": str, "null": type(None), "boolean": bool}


def violations(value, schema, path="", optional=False, location=None):
    if optional and (value is None or isinstance(value, (str, list, dict)) and not value):
        yield path, "empty optional field", True, location
        return
    types = schema["type"]
    if isinstance(types, str):
        types = [types]
    if type(value) not in [TYPES[name] for name in types]:
        yield path or "$", "expected " + " or ".join(types), optional, location
        return
    if isinstance(value, dict):
        required = schema.get("required", ())
        properties = schema.get("properties", {})
        for key in required:
            if key not in value:
                yield f"{path}.{key}" if path else key, "missing required field", optional, None
        for key, child in properties.items():
            field = f"{path}.{key}" if path else key
            if key in value:
                yield from violations(value[key], child, field, optional or key not in required, (value, key))
            elif key not in required:
                yield field, "missing optional field", True, None
        if "additionalProperties" in schema:
            for key, item in value.items():
                if key not in properties:
                    yield from violations(item, schema["additionalProperties"], f"{path}[{key!r}]", optional, (value, key))
    if isinstance(value, list) and "items" in schema:
        for index, item in enumerate(value):
            yield from violations(item, schema["items"], f"{path}[{index}]", optional, (value, index))
