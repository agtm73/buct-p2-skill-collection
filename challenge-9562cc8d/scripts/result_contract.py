#!/usr/bin/env python3
"""Create an incomplete work template or validate result.json field presence.

This utility never creates scientific results. It accepts JSON-Schema-like
objects, {"fields": ...}, lists, and plain field maps. All declared properties,
including optional ones, are included in templates and checked.
"""
import argparse
import json
from pathlib import Path


def load_json(path):
    return json.loads(Path(path).read_text(encoding="utf-8-sig"))


def field_name(item):
    if isinstance(item, str):
        return item
    if isinstance(item, dict):
        return item.get("name") or item.get("key") or item.get("field")
    return None


def schema_for(contract, name):
    if isinstance(contract, dict):
        if isinstance(contract.get("properties"), dict):
            return contract["properties"].get(name, {})
        fields = contract.get("fields")
        if isinstance(fields, dict):
            return fields.get(name, {})
        if isinstance(fields, list):
            for item in fields:
                if field_name(item) == name and isinstance(item, dict):
                    return item
        value = contract.get(name, {})
        return value if isinstance(value, dict) else {}
    return {}


def required_paths(contract, prefix=""):
    paths = []
    if isinstance(contract, list):
        for item in contract:
            name = field_name(item)
            if name:
                paths.append(prefix + name)
                child = required_paths(item, prefix + name + ".")
                paths.extend(p for p in child if p != prefix + name)
        return paths
    if not isinstance(contract, dict):
        return paths
    if isinstance(contract.get("properties"), dict):
        for name in contract["properties"]:
            path = prefix + name
            paths.append(path)
            paths.extend(p for p in required_paths(contract["properties"][name], path + ".") if p != path)
        return paths
    if isinstance(contract.get("fields"), (list, dict)):
        return required_paths(contract["fields"], prefix)
    reserved = {"title", "description", "type", "required", "additionalProperties", "$schema", "default", "enum"}
    for name, child in contract.items():
        if name in reserved or name.startswith("$"):
            continue
        path = prefix + name
        paths.append(path)
        if isinstance(child, dict):
            paths.extend(p for p in required_paths(child, path + ".") if p != path)
    return paths


def neutral_value(schema, path):
    name = path.rsplit(".", 1)[-1]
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


def build_template(case):
    result = {}
    contract = case.get("output_contract", {})
    for path in required_paths(contract):
        cursor = result
        parts = path.split(".")
        for index, part in enumerate(parts[:-1]):
            if not isinstance(cursor.get(part), dict):
                cursor[part] = {}
            cursor = cursor[part]
        if path == "case_id" and "case_id" in case:
            cursor[parts[-1]] = case["case_id"]
        else:
            cursor[parts[-1]] = neutral_value(schema_for(contract, parts[0]), path)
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


def value_at(result, path):
    cursor = result
    for part in path.split("."):
        cursor = cursor[part]
    return cursor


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
    contract = case.get("output_contract", {})
    for path in required_paths(contract):
        if not has_path(result, path):
            errors.append("missing output_contract field: " + path)
    status = result.get("status", result.get("run_status"))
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
