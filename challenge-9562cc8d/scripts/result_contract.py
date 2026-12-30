#!/usr/bin/env python3
"""Create an incomplete template or validate a schema-aware result.json.

The accepted output_contract forms are JSON-Schema-like objects, objects with
``properties``/``fields``, lists of field descriptors, and plain field maps.
Descriptor metadata is never interpreted as a result field. Array-item paths
use ``[]`` (for example ``figures[].svg``), so ``items`` itself is never a
bogus output field.
"""
import argparse
import json
from pathlib import Path


DESCRIPTOR_KEYS = {
    "name", "key", "field", "type", "description", "title", "items",
    "required", "properties", "fields", "additionalProperties", "default",
    "enum", "const", "format", "pattern", "minimum", "maximum", "minItems",
    "maxItems", "minLength", "maxLength", "nullable", "example", "examples",
}
PLACEHOLDERS = {"not_started", "Not processed yet; replace this template before delivery."}


def load_json(path):
    return json.loads(Path(path).read_text(encoding="utf-8-sig"))


def field_name(item):
    if isinstance(item, str):
        return item
    if isinstance(item, dict):
        return item.get("name") or item.get("key") or item.get("field")
    return None


def _required_names(node):
    value = node.get("required") if isinstance(node, dict) else None
    return set(value) if isinstance(value, list) else set()


def _is_plain_field_map(node):
    return isinstance(node, dict) and not (set(node) & DESCRIPTOR_KEYS) and not any(key.startswith("$") for key in node)


def _walk(node, prefix="", parent_required=True, plain_map=False):
    """Yield {path, schema, required}; include optional declarations too."""
    fields = []
    if isinstance(node, list):
        for item in node:
            name = field_name(item)
            if not name:
                continue
            schema = item if isinstance(item, dict) else {}
            required = parent_required and bool(schema.get("required", True))
            path = prefix + str(name)
            fields.append({"path": path, "schema": schema, "required": required})
            fields.extend(_walk(schema, path + ".", required))
        return fields
    if not isinstance(node, dict):
        return fields

    if isinstance(node.get("properties"), dict):
        required_names = _required_names(node)
        for name, schema in node["properties"].items():
            if not isinstance(schema, dict):
                schema = {}
            path = prefix + str(name)
            required = parent_required and name in required_names
            fields.append({"path": path, "schema": schema, "required": required})
            fields.extend(_walk(schema, path + ".", required))
        # A custom contract may use properties and fields together.
        if "fields" not in node:
            return fields
    if "fields" in node:
        declarations = node.get("fields")
        required_names = _required_names(node)
        if isinstance(declarations, dict):
            for name, schema in declarations.items():
                if not isinstance(schema, dict):
                    schema = {"type": schema} if isinstance(schema, str) else {}
                path = prefix + str(name)
                required = parent_required and (name in required_names if required_names else bool(schema.get("required", True)))
                fields.append({"path": path, "schema": schema, "required": required})
                fields.extend(_walk(schema, path + ".", required))
        elif isinstance(declarations, list):
            for item in declarations:
                name = field_name(item)
                if not name:
                    continue
                schema = item if isinstance(item, dict) else {}
                path = prefix + str(name)
                required = parent_required and (name in required_names if required_names else bool(schema.get("required", True)))
                fields.append({"path": path, "schema": schema, "required": required})
                fields.extend(_walk(schema, path + ".", required))
        return fields

    # The parent array is already a declared field. Its item schema contributes
    # child paths only; metadata key "items" is never emitted as a field.
    if node.get("type") == "array" or "items" in node:
        items = node.get("items")
        if isinstance(items, (dict, list)):
            return fields + _walk(items, prefix.rsplit(".", 1)[0] + "[]." if prefix.endswith(".") else prefix + "[].", parent_required)
        return fields

    if plain_map or _is_plain_field_map(node):
        for name, schema in node.items():
            if name in DESCRIPTOR_KEYS or name.startswith("$"):
                continue
            if not isinstance(schema, dict):
                schema = {"type": schema} if isinstance(schema, str) else {}
            path = prefix + str(name)
            fields.append({"path": path, "schema": schema, "required": parent_required})
            fields.extend(_walk(schema, path + ".", parent_required))
    return fields


def iter_fields(contract):
    """Return all declared result fields in stable declaration order."""
    # Plain maps are the root contract form; descriptor dictionaries are schemas.
    return _walk(contract, plain_map=_is_plain_field_map(contract))


def required_paths(contract, prefix=""):
    # Kept as the public compatibility API. Prefix is useful to older callers.
    return [prefix + item["path"] for item in iter_fields(contract)]


def schema_for(contract, path):
    for item in iter_fields(contract):
        if item["path"] == path:
            return item["schema"]
    return {}


def neutral_value(schema, path):
    name = path.rsplit(".", 1)[-1].replace("[]", "")
    kind = schema.get("type") if isinstance(schema, dict) else None
    if name in ("status", "run_status"):
        return "not_started"
    if kind == "array" or name in ("sources", "source_locations", "change_records", "changes", "artifacts", "figures", "code", "uncertainties", "limitations"):
        return []
    if kind == "object":
        return {}
    if kind == "boolean":
        return False
    if kind in ("number", "integer"):
        return None
    if name in ("uncertainty", "limitations"):
        return "Not processed yet; replace this template before delivery."
    return None


def set_path_value(result, path, value):
    """Set a dot/[] path, creating one object for declared array items."""
    cursor = result
    parts = path.split(".")
    for index, raw_part in enumerate(parts):
        array_item = raw_part.endswith("[]")
        part = raw_part[:-2] if array_item else raw_part
        last = index == len(parts) - 1
        if last and not array_item:
            cursor[part] = value
            return
        if array_item:
            array = cursor.get(part)
            if not isinstance(array, list):
                array = []
                cursor[part] = array
            if not array or not isinstance(array[0], dict):
                array[:] = [{}]
            if last:
                array[0] = value
                return
            cursor = array[0]
        else:
            child = cursor.get(part)
            if not isinstance(child, dict):
                child = {}
                cursor[part] = child
            cursor = child


def build_template(case):
    result = {}
    contract = case.get("output_contract", {})
    for item in iter_fields(contract):
        value = case["case_id"] if item["path"] == "case_id" and "case_id" in case else neutral_value(item["schema"], item["path"])
        set_path_value(result, item["path"], value)
    if "case_id" in case:
        result["case_id"] = case["case_id"]
    return result


def values_at_path(result, path):
    """Return (exists, value) for every array-item match of a declared path."""
    current = [(True, result)]
    for raw_part in path.split("."):
        array_item = raw_part.endswith("[]")
        part = raw_part[:-2] if array_item else raw_part
        following = []
        for exists, value in current:
            if not exists or not isinstance(value, dict) or part not in value:
                following.append((False, None))
                continue
            child = value[part]
            if array_item:
                if not isinstance(child, list) or not child:
                    following.append((False, None))
                else:
                    following.extend((True, member) for member in child)
            else:
                following.append((True, child))
        current = following
    return current


def has_path(result, path):
    return all(exists for exists, _ in values_at_path(result, path))


def value_at(result, path):
    values = values_at_path(result, path)
    if not values or not values[0][0]:
        raise KeyError(path)
    return values[0][1]


def value_matches_type(value, kind):
    if kind is None:
        return True
    kinds = kind if isinstance(kind, list) else [kind]
    for expected in kinds:
        if expected == "null" and value is None:
            return True
        if expected == "object" and isinstance(value, dict):
            return True
        if expected == "array" and isinstance(value, list):
            return True
        if expected == "string" and isinstance(value, str):
            return True
        if expected == "boolean" and isinstance(value, bool):
            return True
        if expected == "integer" and isinstance(value, int) and not isinstance(value, bool):
            return True
        if expected == "number" and isinstance(value, (int, float)) and not isinstance(value, bool):
            return True
    return False


def validate(case, result):
    errors = []
    if not isinstance(result, dict):
        return ["result.json must contain an object"]
    if "case_id" not in case:
        errors.append("case.json has no case_id")
    elif result.get("case_id") != case.get("case_id"):
        errors.append("case_id differs from case.json")
    if "output_contract" not in case:
        errors.append("case.json has no output_contract; inspect actual task instead of assuming fields")
    status = result.get("status", result.get("run_status"))
    successful = isinstance(status, str) and (status.startswith("success") or status.lower() in ("ok", "complete", "completed"))
    for item in iter_fields(case.get("output_contract", {})):
        path, schema, required = item["path"], item["schema"], item["required"]
        values = values_at_path(result, path)
        for exists, value in values:
            if not exists:
                errors.append("missing output_contract field: " + path)
                continue
            kind = schema.get("type")
            # Honest failed/partial results may explicitly mark unavailable
            # numeric measurements null. Other declared types remain enforced.
            numeric_unavailable = value is None and not successful and kind in ("number", "integer") if isinstance(kind, str) else False
            if not numeric_unavailable and not value_matches_type(value, kind):
                errors.append("output_contract type mismatch at %s: expected %s, got %s" % (path, kind, type(value).__name__))
            if successful and required and (value is None or (isinstance(value, str) and value in PLACEHOLDERS)):
                errors.append("successful result retains null/placeholder required field: " + path)
    if status == "not_started":
        errors.append("result status is still not_started")
    return errors


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    sub = parser.add_subparsers(dest="command", required=True)
    template = sub.add_parser("template")
    template.add_argument("--case", required=True)
    template.add_argument("--output", required=True)
    check = sub.add_parser("validate")
    check.add_argument("--case", required=True)
    check.add_argument("--result", required=True)
    args = parser.parse_args()
    try:
        case = load_json(args.case)
        if args.command == "template":
            destination = Path(args.output)
            if destination.exists():
                raise ValueError("refusing to overwrite existing template: " + str(destination))
            destination.parent.mkdir(parents=True, exist_ok=True)
            destination.write_text(json.dumps(build_template(case), ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
            print(json.dumps({"template": str(destination), "required_paths": required_paths(case.get("output_contract", {}))}, ensure_ascii=False))
            return 0
        errors = validate(case, load_json(args.result))
        if errors:
            print(json.dumps({"valid": False, "errors": errors}, ensure_ascii=False, indent=2))
            return 1
        print(json.dumps({"valid": True, "required_paths": required_paths(case.get("output_contract", {}))}, ensure_ascii=False))
        return 0
    except Exception as exc:
        print(json.dumps({"valid": False, "error": type(exc).__name__ + ": " + str(exc)}, ensure_ascii=False))
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
