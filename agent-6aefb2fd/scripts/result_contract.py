#!/usr/bin/env python3
"""Create a neutral template and validate result.json against actual case.json.

The validator supports JSON-Schema-like properties/required/type/items, fields
lists/maps, nested descriptors, and plain field maps. Every declared field is
preserved. Successful required values cannot be null or placeholders; failed
and partial records may leave required scientific values null only while also
providing an honest failure/limitation explanation.
"""
import argparse
import json
import math
from pathlib import Path


RESERVED = {
    "title", "description", "type", "required", "additionalProperties",
    "$schema", "properties", "fields", "items", "name", "key", "field",
    "enum", "const", "nullable", "default", "examples",
}
PLACEHOLDERS = {
    "", "n/a", "na", "none", "null", "unknown", "tbd", "todo",
    "placeholder", "not available", "not_started", "not started",
}


def load_json(path):
    return json.loads(Path(path).read_text(encoding="utf-8-sig"))


def field_name(item):
    if isinstance(item, str):
        return item
    if isinstance(item, dict):
        return item.get("name") or item.get("key") or item.get("field")
    return None


def _plain_children(node):
    if not isinstance(node, dict):
        return {}
    return {name: child for name, child in node.items() if name not in RESERVED and not name.startswith("$")}


def required_paths(contract, prefix=""):
    """Return all declared output fields, including optional schema properties."""
    paths = []
    if isinstance(contract, list):
        for item in contract:
            name = field_name(item)
            if not name:
                continue
            path = prefix + name
            paths.append(path)
            if isinstance(item, dict):
                paths.extend(required_paths(item, path + "."))
        return paths
    if not isinstance(contract, dict):
        return paths
    if isinstance(contract.get("properties"), dict):
        for name, child in contract["properties"].items():
            path = prefix + name
            paths.append(path)
            paths.extend(required_paths(child, path + "."))
        return paths
    fields = contract.get("fields")
    if isinstance(fields, (list, dict)):
        return required_paths(fields, prefix)
    for name, child in _plain_children(contract).items():
        path = prefix + name
        paths.append(path)
        paths.extend(required_paths(child, path + "."))
    return paths


def value_for(path):
    name = path.rsplit(".", 1)[-1]
    if name in ("status", "run_status"):
        return "not_started"
    if name in ("sources", "source_locations", "change_records", "changes", "artifacts", "figures", "checkpoints"):
        return []
    if name in ("uncertainty", "uncertainties", "limitations"):
        return ["Not processed yet; replace this template before submission."]
    return None


def set_path(result, path, value):
    cursor = result
    parts = path.split(".")
    for part in parts[:-1]:
        if not isinstance(cursor.get(part), dict):
            cursor[part] = {}
        cursor = cursor[part]
    cursor[parts[-1]] = value


def build_template(case):
    result = {}
    for path in required_paths(case.get("output_contract", {})):
        set_path(result, path, value_for(path))
    if "case_id" in case:
        result["case_id"] = case["case_id"]
    return result


def has_path(result, path):
    cursor = result
    for part in path.split("."):
        if not isinstance(cursor, dict) or part not in cursor:
            return False
        cursor = cursor[part]
    return True


def _declared_types(declaration):
    if isinstance(declaration, str):
        return [declaration]
    if not isinstance(declaration, dict):
        return []
    declared = declaration.get("type")
    if declared is None:
        if declaration.get("nullable") is True:
            return ["null"]
        return []
    return declared if isinstance(declared, list) else [declared]


def _type_matches(value, expected):
    if expected == "object":
        return isinstance(value, dict)
    if expected == "array":
        return isinstance(value, list)
    if expected == "string":
        return isinstance(value, str)
    if expected == "boolean":
        return isinstance(value, bool)
    if expected == "integer":
        return isinstance(value, int) and not isinstance(value, bool)
    if expected == "number":
        return isinstance(value, (int, float)) and not isinstance(value, bool) and math.isfinite(value)
    if expected == "null":
        return value is None
    return None


def _placeholder(value):
    if not isinstance(value, str):
        return False
    text = value.strip().casefold()
    return text in PLACEHOLDERS or text.startswith("not processed yet") or text.startswith("replace this template")


def _validate_node(declaration, value, path, required, successful, errors):
    if isinstance(declaration, str):
        declaration = {"type": declaration}
    if not isinstance(declaration, dict):
        return
    types = _declared_types(declaration)
    inferred_object = isinstance(declaration.get("properties"), dict) or isinstance(declaration.get("fields"), (list, dict)) or bool(_plain_children(declaration))
    if not types and inferred_object:
        types = ["object"]
    protected = path in ("case_id", "status", "run_status")
    if value is None:
        # Only failed/partial scientific fields receive the null exception.
        if not successful and required and not protected:
            return
        if required and successful:
            errors.append(f"successful required field is null: {path}")
        elif types and "null" not in types:
            errors.append(f"type mismatch at {path}: expected {' or '.join(types)}, got null")
        return
    if types:
        matches = [_type_matches(value, item) for item in types]
        if any(item is None for item in matches):
            unknown = [item for item in types if _type_matches(value, item) is None]
            errors.append(f"unsupported declared type at {path}: {unknown}")
        elif not any(matches):
            errors.append(f"type mismatch at {path}: expected {' or '.join(types)}, got {type(value).__name__}")
            return
    if required and successful and _placeholder(value):
        errors.append(f"successful required field is a placeholder: {path}")
    if isinstance(value, float) and not math.isfinite(value):
        errors.append(f"non-finite number at {path}")
    if isinstance(value, dict):
        properties = declaration.get("properties")
        if isinstance(properties, dict):
            required_names = set(declaration.get("required", []))
            for name, child in properties.items():
                if name in value:
                    child_path = f"{path}.{name}" if path else name
                    _validate_node(child, value[name], child_path, name in required_names, successful, errors)
            return
        fields = declaration.get("fields")
        if isinstance(fields, (list, dict)):
            _validate_fields(fields, value, path, successful, errors)
            return
        for name, child in _plain_children(declaration).items():
            if name in value:
                child_path = f"{path}.{name}" if path else name
                _validate_node(child, value[name], child_path, True, successful, errors)
    elif isinstance(value, list) and "items" in declaration:
        items = declaration["items"]
        if isinstance(items, list):
            for index, child in enumerate(items):
                if index < len(value):
                    _validate_node(child, value[index], f"{path}[{index}]", False, successful, errors)
        else:
            for index, item in enumerate(value):
                _validate_node(items, item, f"{path}[{index}]", False, successful, errors)


def _validate_fields(fields, value, path, successful, errors):
    if isinstance(fields, dict):
        for name, child in fields.items():
            if name in value:
                child_path = f"{path}.{name}" if path else name
                required = child.get("required", True) if isinstance(child, dict) else True
                _validate_node(child, value[name], child_path, required, successful, errors)
        return
    for item in fields:
        name = field_name(item)
        if name and name in value:
            child_path = f"{path}.{name}" if path else name
            required = item.get("required", True) if isinstance(item, dict) else True
            declaration = item if isinstance(item, dict) else {}
            _validate_node(declaration, value[name], child_path, required, successful, errors)


def _meaningful(value):
    if value is None:
        return False
    if isinstance(value, str):
        return not _placeholder(value)
    if isinstance(value, (list, tuple)):
        return any(_meaningful(item) for item in value)
    if isinstance(value, dict):
        return any(_meaningful(item) for item in value.values())
    return True


def validate(case, result):
    errors = []
    if not isinstance(result, dict):
        return ["result.json must contain an object"]
    if "case_id" not in case:
        errors.append("case.json has no case_id")
    elif result.get("case_id") != case.get("case_id"):
        errors.append("case_id differs from case.json")
    if "output_contract" not in case:
        errors.append("case.json has no output_contract; inspect the actual task instead of assuming fields")
    contract = case.get("output_contract", {})
    for path in required_paths(contract):
        if not has_path(result, path):
            errors.append("missing output_contract field: " + path)
    status = result.get("status", result.get("run_status"))
    successful = status not in ("failed", "partial")
    if isinstance(contract, list):
        _validate_fields(contract, result, "", successful, errors)
    else:
        _validate_node(contract, result, "", True, successful, errors)
    if status == "not_started":
        errors.append("result status is still not_started")
    if status in ("failed", "partial"):
        explanations = [result.get(name) for name in ("uncertainty", "uncertainties", "limitations", "failure", "error")]
        if not any(_meaningful(item) for item in explanations):
            errors.append("failed/partial result needs a meaningful uncertainty, limitation, failure, or error explanation")
    return errors


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    sub = parser.add_subparsers(dest="command", required=True)
    template = sub.add_parser("template", help="write an incomplete template")
    template.add_argument("--case", required=True)
    template.add_argument("--output", required=True)
    check = sub.add_parser("validate", help="validate completed result.json")
    check.add_argument("--case", required=True)
    check.add_argument("--result", required=True)
    args = parser.parse_args()
    case = load_json(args.case)
    if args.command == "template":
        destination = Path(args.output)
        if destination.exists():
            parser.error("refusing to overwrite existing template")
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


if __name__ == "__main__":
    raise SystemExit(main())
