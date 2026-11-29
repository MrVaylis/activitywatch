"""Детерминированный TypeScript для текущего каталога Rust JSON Schema."""

import argparse
import json
import re
from pathlib import Path


ROOT = Path(__file__).resolve().parents[2]
CATALOG = ROOT / "crates/aw-contracts/schema.json"
OUTPUT = ROOT / "crates/aw-contracts/generated.ts"
ANNOTATIONS = {"$schema", "title", "description", "default", "format", "readOnly", "definitions"}
STRUCTURE = {"$ref", "type", "properties", "required", "additionalProperties", "items", "allOf", "anyOf"}
PRIMITIVES = {"string": "string", "boolean": "boolean", "integer": "number", "number": "number", "null": "null"}
IDENTIFIER = re.compile(r"^[A-Za-z_$][A-Za-z0-9_$]*$")


def identifier(value):
    return re.sub(r"[^A-Za-z0-9_$]", "_", value)


def render(schema, definitions):
    if schema is True:
        return "JsonValue"
    if schema is False:
        return "never"
    unsupported = schema.keys() - ANNOTATIONS - STRUCTURE
    if unsupported:
        raise ValueError(f"unsupported JSON Schema keywords: {sorted(unsupported)}")
    if "$ref" in schema:
        ref = schema["$ref"]
        if not ref.startswith("#/definitions/") or ref.removeprefix("#/definitions/") not in definitions:
            raise ValueError("unknown or non-local schema reference")
        return definitions[ref.removeprefix("#/definitions/")]
    for key, operator in (("allOf", " & "), ("anyOf", " | ")):
        if key in schema:
            if not schema[key] or (schema.keys() & STRUCTURE) != {key}:
                raise ValueError(f"unsupported compound schema: {key}")
            return "(" + operator.join(render(item, definitions) for item in schema[key]) + ")"
    kind = schema.get("type")
    if isinstance(kind, list):
        return "(" + " | ".join(render({**schema, "type": item}, definitions) for item in kind) + ")"
    if kind in PRIMITIVES:
        return PRIMITIVES[kind]
    if kind == "array":
        if not isinstance(schema.get("items"), (dict, bool)):
            raise ValueError("array items schema required")
        return f"Array<{render(schema['items'], definitions)}>"
    if kind == "object":
        props = schema.get("properties", {})
        required = set(schema.get("required", []))
        if required - props.keys():
            raise ValueError("required field missing from properties")
        additional = schema.get("additionalProperties", True)
        if not props:
            return f"Record<string, {render(additional, definitions)}>"
        if isinstance(additional, dict):
            raise ValueError("mixed fixed and typed additional properties are unsupported")
        fields = []
        for name, child in sorted(props.items()):
            readonly = "readonly " if isinstance(child, dict) and child.get("readOnly") else ""
            optional = "" if name in required else "?"
            fields.append(f"{readonly}{json.dumps(name)}{optional}: {render(child, definitions)};")
        return "{ " + " ".join(fields) + " }"
    if kind is None and not (schema.keys() & STRUCTURE):
        return "JsonValue"
    raise ValueError(f"unsupported schema type: {kind}")


def generate(catalog):
    if catalog.get("catalog_version") != 1:
        raise ValueError("unsupported schema catalog version")
    lines = [
        "// Generated from aw-contracts/schema.json. Do not edit manually.",
        "// Structural wire types; not runtime validators. Integer precision and route semantics need separate checks.",
        "export type JsonValue = null | boolean | number | string | JsonValue[] | { [key: string]: JsonValue };",
        "",
    ]
    models = catalog["models"]
    used = {"JsonValue"}
    for name in models:
        if not IDENTIFIER.fullmatch(name) or name in used:
            raise ValueError("invalid model name")
        used.add(name)
    for name, schema in sorted(models.items()):
        definitions = {}
        for definition in sorted(schema.get("definitions", {})):
            local = identifier(f"{name}__{definition}")
            if local in used:
                raise ValueError("schema definition name collision")
            definitions[definition] = local
            used.add(local)
        for definition, child in sorted(schema.get("definitions", {}).items()):
            lines.append(f"type {definitions[definition]} = {render(child, definitions)};")
        lines.extend([f"export type {name} = {render(schema, definitions)};", ""])
    return "\n".join(lines)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--check", action="store_true")
    args = parser.parse_args()
    generated = generate(json.loads(CATALOG.read_text(encoding="utf-8")))
    if args.check:
        if not OUTPUT.is_file() or OUTPUT.read_text(encoding="utf-8") != generated:
            raise SystemExit("TypeScript contract drift; regenerate generated.ts")
    else:
        OUTPUT.write_text(generated, encoding="utf-8", newline="\n")


if __name__ == "__main__":
    main()
