#!/usr/bin/env python3
"""Preserve, explicitly fill, and validate actual case.json output_contract fields.

This helper never infers the meaning of an unknown contract field.  ``fill``
accepts only an explicit dotted-path mapping prepared after reading the case.
"""
from __future__ import annotations

import argparse
import json
from pathlib import Path


def load_json(path):
    return json.loads(Path(path).read_text(encoding="utf-8-sig"))


def write_json(path, value):
    destination = Path(path)
    destination.parent.mkdir(parents=True, exist_ok=True)
    destination.write_text(json.dumps(value, ensure_ascii=False, indent=2, allow_nan=False) + "\n", encoding="utf-8")


def field_name(item):
    if isinstance(item, str):
        return item
    if isinstance(item, dict):
        return item.get("name") or item.get("key") or item.get("field")
    return None


def required_paths(contract, prefix="", include_optional=False):
    """Return dotted paths; optionally preserve every declared optional field too."""
    paths = []
    if isinstance(contract, list):
        for item in contract:
            name = field_name(item)
            if name and (include_optional or not isinstance(item, dict) or item.get("required", True)):
                paths.append(prefix + name)
        return paths
    if not isinstance(contract, dict):
        return paths
    if isinstance(contract.get("properties"), dict):
        required = list(contract["properties"]) if include_optional else contract.get("required", list(contract["properties"]))
        for name in required:
            if name not in contract["properties"]:
                continue
            path = prefix + name
            paths.append(path)
            child = contract["properties"][name]
            if isinstance(child, dict) and isinstance(child.get("properties"), dict):
                paths.extend(p for p in required_paths(child, path + ".", include_optional) if p != path)
        return paths
    fields = contract.get("fields")
    if isinstance(fields, (list, dict)):
        return required_paths(fields, prefix, include_optional)
    reserved = {"title", "description", "type", "required", "additionalProperties", "$schema"}
    for name, child in contract.items():
        if name in reserved or name.startswith("$"):
            continue
        path = prefix + name
        if not include_optional and isinstance(child, dict) and child.get("required") is False:
            continue
        paths.append(path)
        if isinstance(child, dict) and isinstance(child.get("properties"), dict):
            paths.extend(p for p in required_paths(child, path + ".", include_optional) if p != path)
    return paths


def placeholder_for(path):
    name = path.rsplit(".", 1)[-1]
    if name in ("status", "run_status"):
        return "not_started"
    if name in ("sources", "source_locations", "change_records", "changes", "artifacts"):
        return []
    if name in ("uncertainty", "uncertainties", "limitations"):
        return []
    return None


def has_path(result, path):
    cursor = result
    for part in path.split("."):
        if not isinstance(cursor, dict) or part not in cursor:
            return False, None
        cursor = cursor[part]
    return True, cursor


def set_path(result, path, value):
    cursor = result
    parts = path.split(".")
    for part in parts[:-1]:
        if part not in cursor:
            cursor[part] = {}
        if not isinstance(cursor[part], dict):
            raise ValueError(f"cannot set nested field below non-object: {part}")
        cursor = cursor[part]
    cursor[parts[-1]] = value


def build_template(case):
    if not isinstance(case, dict):
        raise ValueError("case.json must contain an object")
    if "case_id" not in case:
        raise ValueError("case.json has no case_id")
    if "output_contract" not in case:
        raise ValueError("case.json has no output_contract; inspect actual inputs instead of assuming fields")
    result = {"case_id": case["case_id"]}
    for path in required_paths(case.get("output_contract"), include_optional=True):
        if path == "case_id":
            continue
        set_path(result, path, placeholder_for(path))
    result["case_id"] = case["case_id"]
    return result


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
    paths = required_paths(case.get("output_contract", {}))
    for path in paths:
        present, value = has_path(result, path)
        if not present:
            errors.append("missing output_contract field: " + path)
        elif value is None:
            errors.append("unresolved null output_contract field: " + path)
    status = result.get("status", result.get("run_status"))
    if status in ("not_started", "in_progress"):
        errors.append("result status is still " + status)
    unresolved = result.get("_contract", {}).get("unresolved_fields", [])
    for path in unresolved:
        errors.append("field still requires explicit semantic mapping: " + path)
    return errors


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    sub = parser.add_subparsers(dest="command", required=True)
    template = sub.add_parser("template", help="write an incomplete neutral template")
    template.add_argument("--case", required=True)
    template.add_argument("--output", required=True)
    check = sub.add_parser("validate", help="validate a completed result.json")
    check.add_argument("--case", required=True)
    check.add_argument("--result", required=True)
    fill = sub.add_parser("fill", help="apply explicit semantic mappings to unresolved fields")
    fill.add_argument("--case", required=True)
    fill.add_argument("--result", required=True)
    fill.add_argument("--mapping", required=True, help="JSON object: dotted contract path to value")
    fill.add_argument("--output", required=True)
    args = parser.parse_args()
    case = load_json(args.case)
    if args.command == "template":
        destination = Path(args.output)
        if destination.exists():
            parser.error("refusing to overwrite existing template")
        result = build_template(case)
        result["_contract"] = {"unresolved_fields": [p for p in required_paths(case["output_contract"])
                                                       if p != "case_id" and has_path(result, p)[1] is None],
                               "note": "Neutral template only; map fields from actual case semantics before final delivery."}
        write_json(destination, result)
        print(json.dumps({"template": str(destination), "required_paths": required_paths(case["output_contract"])}, ensure_ascii=False))
        return 0
    if args.command == "fill":
        result = load_json(args.result)
        mapping = load_json(args.mapping)
        if not isinstance(mapping, dict):
            raise ValueError("mapping JSON must be an object of dotted-path values")
        allowed = set(required_paths(case["output_contract"], include_optional=True))
        for path, value in mapping.items():
            if path == "case_id":
                if value != case["case_id"]:
                    raise ValueError("mapping cannot change case_id")
                continue
            if path not in allowed:
                raise ValueError("mapping path is not a declared output_contract field: " + path)
            set_path(result, path, value)
        required = set(required_paths(case["output_contract"]))
        unresolved = [p for p in required if p != "case_id" and has_path(result, p)[1] is None]
        optional_unresolved = [p for p in allowed - required if has_path(result, p)[1] is None]
        result["_contract"] = {"unresolved_fields": sorted(unresolved),
                               "unresolved_optional_fields": sorted(optional_unresolved),
                               "note": "Unknown fields remain null until explicitly mapped from actual case semantics; optional nulls are preserved, not guessed."}
        write_json(args.output, result)
        errors = validate(case, result)
        print(json.dumps({"valid": not errors, "errors": errors}, ensure_ascii=False, indent=2))
        return 1 if errors else 0
    errors = validate(case, load_json(args.result))
    print(json.dumps({"valid": not errors, "errors": errors,
                      "required_paths": required_paths(case.get("output_contract", {}))}, ensure_ascii=False, indent=2))
    return 1 if errors else 0


if __name__ == "__main__":
    raise SystemExit(main())
