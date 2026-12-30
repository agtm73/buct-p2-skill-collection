#!/usr/bin/env python3
"""Preserve, explicitly fill, finalize, and validate case.json output_contract fields.

This helper never infers the meaning of an unknown contract field. ``fill``
accepts only an explicit dotted-path mapping prepared after reading the case.
``finalize`` additionally refreshes the selected run's artifact listing and
manifest hashes, and intentionally replaces only that run's ``result.json``
and ``run_manifest.json`` after successful validation.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import math
import os
from pathlib import Path
import tempfile


_RESERVED = {"title", "description", "type", "required", "additionalProperties", "$schema"}


def load_json(path):
    return json.loads(Path(path).read_text(encoding="utf-8-sig"))


def json_bytes(value):
    return (json.dumps(value, ensure_ascii=False, indent=2, allow_nan=False) + "\n").encode("utf-8")


def write_json(path, value):
    destination = Path(path)
    destination.parent.mkdir(parents=True, exist_ok=True)
    destination.write_bytes(json_bytes(value))


def field_name(item):
    if isinstance(item, str):
        return item
    if isinstance(item, dict):
        return item.get("name") or item.get("key") or item.get("field")
    return None


def _descriptor(value):
    if isinstance(value, dict):
        return value
    if isinstance(value, str) and value in {"object", "array", "string", "number", "integer", "boolean", "null"}:
        return {"type": value}
    return {}


def _has_children(descriptor):
    return isinstance(descriptor, dict) and (
        isinstance(descriptor.get("properties"), dict) or isinstance(descriptor.get("fields"), (list, dict))
    )


def has_child_fields(descriptor):
    return _has_children(descriptor)


def _walk_contract(contract, prefix="", include_optional=False):
    """Yield concrete (dotted path, descriptor) pairs without flattening array items."""
    entries = []
    if isinstance(contract, list):
        for item in contract:
            name = field_name(item)
            if not name or (not include_optional and isinstance(item, dict) and not item.get("required", True)):
                continue
            descriptor = _descriptor(item)
            path = prefix + name
            entries.append((path, descriptor))
            if _has_children(descriptor):
                entries.extend(_walk_contract(descriptor, path + ".", include_optional))
        return entries
    if not isinstance(contract, dict):
        return entries
    if isinstance(contract.get("properties"), dict):
        properties = contract["properties"]
        required = list(properties) if include_optional else contract.get("required", list(properties))
        if not isinstance(required, list):
            required = list(properties)
        for name in required:
            if name not in properties:
                continue
            descriptor = _descriptor(properties[name])
            path = prefix + name
            entries.append((path, descriptor))
            if _has_children(descriptor):
                entries.extend(_walk_contract(descriptor, path + ".", include_optional))
        return entries
    fields = contract.get("fields")
    if isinstance(fields, (list, dict)):
        return _walk_contract(fields, prefix, include_optional)
    for name, child in contract.items():
        if name in _RESERVED or name.startswith("$"):
            continue
        descriptor = _descriptor(child)
        if not include_optional and isinstance(child, dict) and child.get("required") is False:
            continue
        path = prefix + name
        entries.append((path, descriptor))
        if _has_children(descriptor):
            entries.extend(_walk_contract(descriptor, path + ".", include_optional))
    return entries


def required_paths(contract, prefix="", include_optional=False):
    """Return concrete dotted paths; optionally preserve declared optional fields too.

    Object containers precede their children. Array item descriptors are checked
    recursively by :func:`validate`, not exposed as fictitious concrete paths.
    """
    return [path for path, _ in _walk_contract(contract, prefix, include_optional)]


def path_descriptors(contract, include_optional=True):
    return {path: descriptor for path, descriptor in _walk_contract(contract, "", include_optional)}


def declared_types(descriptor):
    if not isinstance(descriptor, dict):
        return []
    declared = descriptor.get("type")
    if declared is None:
        if _has_children(descriptor):
            return ["object"]
        if "items" in descriptor:
            return ["array"]
        return []
    if isinstance(declared, str):
        return [declared]
    if isinstance(declared, list) and all(isinstance(item, str) for item in declared):
        return declared
    return ["<invalid>"]


def _matches_json_type(value, declared):
    if declared == "object":
        return isinstance(value, dict)
    if declared == "array":
        return isinstance(value, list)
    if declared == "string":
        return isinstance(value, str)
    if declared == "number":
        return isinstance(value, (int, float)) and not isinstance(value, bool) and math.isfinite(value)
    if declared == "integer":
        return ((isinstance(value, int) and not isinstance(value, bool)) or
                (isinstance(value, float) and math.isfinite(value) and value.is_integer()))
    if declared == "boolean":
        return isinstance(value, bool)
    if declared == "null":
        return value is None
    return False


def descriptor_errors(value, descriptor, path):
    """Validate declared types and recursively inspect object/array descriptors."""
    if not isinstance(descriptor, dict):
        return []
    types = declared_types(descriptor)
    errors = []
    if types and not any(_matches_json_type(value, item) for item in types):
        errors.append(f"output_contract type mismatch at {path}: declared {'|'.join(types)}, got {type(value).__name__}")
        return errors
    if isinstance(value, dict) and isinstance(descriptor.get("properties"), dict):
        required = descriptor.get("required", [])
        if isinstance(required, list):
            for name in required:
                if name not in descriptor["properties"]:
                    continue
                child_path = f"{path}.{name}"
                if name not in value:
                    errors.append("missing output_contract field: " + child_path)
                elif value[name] is None:
                    errors.append("unresolved null output_contract field: " + child_path)
        for name, child in descriptor["properties"].items():
            if name in value and value[name] is not None:
                errors.extend(descriptor_errors(value[name], _descriptor(child), f"{path}.{name}"))
    if isinstance(value, dict) and isinstance(descriptor.get("fields"), (list, dict)):
        for relative, child in _walk_contract(descriptor["fields"], "", False):
            child_path = f"{path}.{relative}"
            present, child_value = has_path(value, relative)
            if not present:
                errors.append("missing output_contract field: " + child_path)
            elif child_value is None:
                errors.append("unresolved null output_contract field: " + child_path)
            else:
                errors.extend(descriptor_errors(child_value, child, child_path))
    if isinstance(value, list) and isinstance(descriptor.get("items"), dict):
        for index, item in enumerate(value):
            errors.extend(descriptor_errors(item, descriptor["items"], f"{path}[{index}]"))
    return errors


def placeholder_for(path, descriptor=None):
    name = path.rsplit(".", 1)[-1]
    types = declared_types(descriptor or {})
    if name in ("status", "run_status") and (not types or "string" in types):
        return "not_started"
    if name in ("sources", "source_locations", "change_records", "changes", "artifacts",
                "uncertainty", "uncertainties", "limitations") and (not types or "array" in types):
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
        if part not in cursor or cursor[part] is None:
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
    for path, descriptor in _walk_contract(case.get("output_contract"), include_optional=True):
        if path == "case_id":
            continue
        value = {} if _has_children(descriptor) else placeholder_for(path, descriptor)
        if _has_children(descriptor) and declared_types(descriptor) and "object" not in declared_types(descriptor):
            raise ValueError("nested contract fields require an object descriptor at " + path)
        set_path(result, path, value)
    result["case_id"] = case["case_id"]
    return result


def automatic_value(value, descriptor, path):
    """Return a type-faithful known mapping, or ``None`` for honest resolution later."""
    types = declared_types(descriptor)
    leaf = path.rsplit(".", 1)[-1]
    if (not types or "string" in types) and leaf in ("uncertainty", "uncertainties", "limitations"):
        if isinstance(value, list) and all(isinstance(item, str) for item in value):
            return "\n".join(value)
    if descriptor_errors(value, descriptor, path):
        return None
    return value


def unresolved_paths(case, result, optional=False):
    required = set(required_paths(case["output_contract"]))
    all_paths = path_descriptors(case["output_contract"], include_optional=True)
    selected = ({path: descriptor for path, descriptor in all_paths.items() if path not in required}
                if optional else {path: all_paths[path] for path in required if path in all_paths})
    unresolved = []
    for path, descriptor in selected.items():
        if path == "case_id":
            continue
        present, value = has_path(result, path)
        if not present or value is None or descriptor_errors(value, descriptor, path):
            unresolved.append(path)
    return sorted(unresolved)


def validate(case, result):
    errors = []
    if not isinstance(result, dict):
        return ["result.json must contain an object"]
    if not isinstance(case, dict):
        return ["case.json must contain an object"]
    if "case_id" not in case:
        errors.append("case.json has no case_id")
    elif result.get("case_id") != case.get("case_id"):
        errors.append("case_id differs from case.json")
    if "output_contract" not in case:
        errors.append("case.json has no output_contract; inspect the actual task instead of assuming fields")
        return errors
    descriptors = path_descriptors(case["output_contract"], include_optional=False)
    for path, descriptor in descriptors.items():
        present, value = has_path(result, path)
        if not present:
            errors.append("missing output_contract field: " + path)
        elif value is None:
            errors.append("unresolved null output_contract field: " + path)
        else:
            errors.extend(descriptor_errors(value, descriptor, path))
    # Optional values, when supplied, must still honor their declared descriptor.
    optional = path_descriptors(case["output_contract"], include_optional=True)
    for path, descriptor in optional.items():
        if path in descriptors:
            continue
        present, value = has_path(result, path)
        if present and value is not None:
            errors.extend(descriptor_errors(value, descriptor, path))
    status = result.get("status", result.get("run_status"))
    if status in ("not_started", "in_progress"):
        errors.append("result status is still " + status)
    for path in optional:
        if path.rsplit(".", 1)[-1] in ("status", "run_status"):
            present, value = has_path(result, path)
            if present and value in ("not_started", "in_progress"):
                errors.append(f"result status is still {value} at {path}")
    unresolved = result.get("_contract", {}).get("unresolved_fields", [])
    for path in unresolved:
        errors.append("field still requires explicit semantic mapping: " + path)
    return list(dict.fromkeys(errors))


def apply_mapping(case, result, mapping):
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
    result["_contract"] = {
        "unresolved_fields": unresolved_paths(case, result),
        "unresolved_optional_fields": unresolved_paths(case, result, optional=True),
        "note": "Unknown fields remain null until explicitly mapped from actual case semantics; optional nulls are preserved, not guessed.",
    }
    return result


def sha256_bytes(data):
    return hashlib.sha256(data).hexdigest()


def finalize_run(case, run_dir, mapping):
    """Validate first, then explicitly replace result.json and its run manifest."""
    directory = Path(run_dir).resolve()
    result_path = directory / "result.json"
    manifest_path = directory / "run_manifest.json"
    if not directory.is_dir() or not result_path.is_file() or not manifest_path.is_file():
        raise ValueError("finalize requires an existing run directory containing result.json and run_manifest.json")
    result = apply_mapping(case, load_json(result_path), mapping)
    files = sorted(path for path in directory.rglob("*") if path.is_file())
    if any(path.is_symlink() for path in directory.rglob("*")):
        raise ValueError("finalize refuses symlink entries in a run directory")
    artifacts = [path.relative_to(directory).as_posix() for path in files]
    for path, descriptor in path_descriptors(case["output_contract"], include_optional=True).items():
        if path.rsplit(".", 1)[-1] == "artifacts":
            mapped = automatic_value(artifacts, descriptor, path)
            if mapped is not None:
                set_path(result, path, mapped)
    result["_contract"]["unresolved_fields"] = unresolved_paths(case, result)
    result["_contract"]["unresolved_optional_fields"] = unresolved_paths(case, result, optional=True)
    errors = validate(case, result)
    if errors:
        return {"valid": False, "errors": errors, "finalized": False}

    result_data = json_bytes(result)
    old_result_data = result_path.read_bytes()
    old_manifest_data = manifest_path.read_bytes()
    manifest = load_json(manifest_path)
    if not isinstance(manifest, dict):
        raise ValueError("run_manifest.json must contain an object")
    hashes = {}
    for name in artifacts:
        if name == "run_manifest.json":
            continue
        data = result_data if name == "result.json" else (directory / name).read_bytes()
        hashes[name] = sha256_bytes(data)
    manifest["artifact_sha256"] = {name: hashes[name] for name in sorted(hashes)}
    manifest["artifact_files"] = artifacts
    manifest["finalization"] = {"result_sha256": sha256_bytes(result_data), "hashed_artifacts": len(hashes)}
    manifest_data = json_bytes(manifest)

    result_temp = manifest_temp = None
    try:
        result_fd, result_temp = tempfile.mkstemp(prefix=".finalize_result_", dir=directory)
        with os.fdopen(result_fd, "wb") as handle:
            handle.write(result_data)
        manifest_fd, manifest_temp = tempfile.mkstemp(prefix=".finalize_manifest_", dir=directory)
        with os.fdopen(manifest_fd, "wb") as handle:
            handle.write(manifest_data)
        os.replace(result_temp, result_path)
        result_temp = None
        os.replace(manifest_temp, manifest_path)
        manifest_temp = None
    except Exception:
        # Best-effort rollback keeps the explicitly selected run internally consistent.
        result_path.write_bytes(old_result_data)
        manifest_path.write_bytes(old_manifest_data)
        raise
    finally:
        for temporary in (result_temp, manifest_temp):
            if temporary and Path(temporary).exists():
                Path(temporary).unlink()
    return {"valid": True, "errors": [], "finalized": True, "result": str(result_path),
            "result_sha256": sha256_bytes(result_data), "artifacts_listed": len(artifacts),
            "artifact_hashes_regenerated": len(hashes)}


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
    finalize = sub.add_parser("finalize", help="explicitly finalize result.json and regenerate run manifest hashes")
    finalize.add_argument("--case", required=True)
    finalize.add_argument("--run-dir", required=True, help="Existing analysis run to finalize; result.json is intentionally replaced")
    finalize.add_argument("--mapping", required=True, help="JSON object: dotted contract path to value")
    args = parser.parse_args()
    case = load_json(args.case)
    if args.command == "template":
        destination = Path(args.output)
        if destination.exists():
            parser.error("refusing to overwrite existing template")
        result = build_template(case)
        result["_contract"] = {"unresolved_fields": unresolved_paths(case, result),
                               "note": "Neutral template only; map fields from actual case semantics before final delivery."}
        write_json(destination, result)
        print(json.dumps({"template": str(destination), "required_paths": required_paths(case["output_contract"])}, ensure_ascii=False))
        return 0
    if args.command == "fill":
        result = apply_mapping(case, load_json(args.result), load_json(args.mapping))
        write_json(args.output, result)
        errors = validate(case, result)
        print(json.dumps({"valid": not errors, "errors": errors}, ensure_ascii=False, indent=2))
        return 1 if errors else 0
    if args.command == "finalize":
        report = finalize_run(case, args.run_dir, load_json(args.mapping))
        print(json.dumps(report, ensure_ascii=False, indent=2))
        return 0 if report["finalized"] else 1
    errors = validate(case, load_json(args.result))
    print(json.dumps({"valid": not errors, "errors": errors,
                      "required_paths": required_paths(case.get("output_contract", {}))}, ensure_ascii=False, indent=2))
    return 1 if errors else 0


if __name__ == "__main__":
    raise SystemExit(main())
