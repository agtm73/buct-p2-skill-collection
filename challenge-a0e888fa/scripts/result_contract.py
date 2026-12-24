#!/usr/bin/env python3
"""Create a neutral work template and validate result.json against case.json.

This helper does not generate scientific results. It preserves case_id and checks
that fields required by common output_contract encodings are present.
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


def required_paths(contract, prefix=""):
    """Return dotted paths for JSON Schema, fields lists, or plain field maps."""
    paths = []
    if isinstance(contract, list):
        for item in contract:
            name = field_name(item)
            if name and (not isinstance(item, dict) or item.get("required", True)):
                paths.append(prefix + name)
        return paths
    if not isinstance(contract, dict):
        return paths
    if isinstance(contract.get("properties"), dict):
        required = contract.get("required", list(contract["properties"]))
        for name in required:
            if name not in contract["properties"]:
                continue
            path = prefix + name
            paths.append(path)
            child = contract["properties"][name]
            if isinstance(child, dict) and isinstance(child.get("properties"), dict):
                paths.extend(p for p in required_paths(child, path + ".") if p != path)
        return paths
    fields = contract.get("fields")
    if isinstance(fields, (list, dict)):
        return required_paths(fields, prefix)
    reserved = {"title", "description", "type", "required", "additionalProperties", "$schema"}
    for name, child in contract.items():
        if name in reserved or name.startswith("$"):
            continue
        path = prefix + name
        if isinstance(child, dict) and child.get("required") is False:
            continue
        paths.append(path)
        if isinstance(child, dict) and isinstance(child.get("properties"), dict):
            paths.extend(p for p in required_paths(child, path + ".") if p != path)
    return paths


def value_for(path):
    name = path.rsplit(".", 1)[-1]
    if name in ("status", "run_status"):
        return "not_started"
    if name in ("sources", "source_locations", "change_records", "changes", "artifacts"):
        return []
    if name in ("uncertainty", "uncertainties", "limitations"):
        return ["Not processed yet; replace this template before submission."]
    return None


def build_template(case):
    contract = case.get("output_contract", {})
    result = {}
    if "case_id" in case:
        result["case_id"] = case["case_id"]
    for path in required_paths(contract):
        cursor = result
        parts = path.split(".")
        for part in parts[:-1]:
            if not isinstance(cursor.get(part), dict):
                cursor[part] = {}
            cursor = cursor[part]
        if parts[0] == "case_id" and len(parts) == 1 and "case_id" in case:
            continue
        cursor[parts[-1]] = value_for(path)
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
    for path in required_paths(case.get("output_contract", {})):
        if not has_path(result, path):
            errors.append("missing output_contract field: " + path)
    status = result.get("status", result.get("run_status"))
    if status == "not_started":
        errors.append("result status is still not_started")
    return errors


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    sub = parser.add_subparsers(dest="command", required=True)
    template = sub.add_parser("template", help="write an incomplete template under /app/work")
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
