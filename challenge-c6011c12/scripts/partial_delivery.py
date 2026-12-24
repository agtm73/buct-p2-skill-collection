#!/usr/bin/env python3
"""Write an honest partial G01 delivery without image tools; never create figure files."""
from pathlib import Path
import argparse
import hashlib
import json
import sys

from contract_utils import read_json, validate_contract


def write_json(path, value):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(value, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")


def digest(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()


def input_audit(case, case_path):
    records = []
    entries = case.get("input_files", [])
    if isinstance(entries, list):
        for entry in entries:
            if isinstance(entry, str):
                declared, expected = entry, None
            elif isinstance(entry, dict):
                declared, expected = entry.get("path"), entry.get("sha256")
            else:
                continue
            if not isinstance(declared, str) or not declared:
                continue
            path = Path(declared)
            if not path.is_absolute():
                path = case_path.parent / path
            record = {"declared_path": declared, "resolved_path": str(path), "exists": path.is_file()}
            if path.is_file():
                record["bytes"] = path.stat().st_size
                record["sha256"] = digest(path)
                record["sha256_matches_declaration"] = expected is None or expected == record["sha256"]
            else:
                record["bytes"] = None
                record["sha256"] = None
                record["sha256_matches_declaration"] = None
            records.append(record)
    return records


def requirements(contract, extra_required):
    """Reuse the checker grammar, including organizer-local direct field maps."""
    from contract_utils import _requirements

    found = list(_requirements(contract)) if isinstance(contract, dict) else []
    found.extend((name, {}) for name in extra_required)
    unique = {}
    for name, spec in found:
        if isinstance(name, str) and name:
            unique[name] = spec if isinstance(spec, dict) else {}
    return unique


def unavailable_value(name, spec, case_id, status, reasons):
    """Populate keys without inventing measurements, calls, files, or scientific content."""
    kind = spec.get("type")
    lowered = name.rsplit(".", 1)[-1].lower()
    if lowered == "case_id":
        return case_id
    if lowered in ("status", "state"):
        return status
    if lowered in ("asset_map", "asset_map_path"):
        return "asset_map.json"
    if lowered in ("style_config", "style_config_path"):
        return "style_config.json"
    if lowered in ("review", "review_path"):
        return "review.json"
    if lowered in ("limitations", "uncertainties", "errors"):
        return list(reasons) if kind != "string" else "; ".join(reasons)
    if lowered in ("figures", "artifacts", "outputs", "evidence") and kind in (None, "array"):
        return []
    if kind == "array":
        return []
    if kind == "object":
        return {}
    if kind == "string":
        return ""
    # Null is an explicit unavailable value. In particular, never use a planned
    # image path, zero, or false as if it were an observed result.
    return None


def set_path(target, dotted, value):
    parts = dotted.split(".")
    cursor = target
    for part in parts[:-1]:
        child = cursor.get(part)
        if not isinstance(child, dict):
            child = {}
            cursor[part] = child
        cursor = child
    cursor[parts[-1]] = value


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--case", required=True)
    parser.add_argument("--output", default="/app/output")
    parser.add_argument("--work", default="/app/work")
    parser.add_argument("--status", choices=("partial", "failed"), default="partial")
    parser.add_argument("--reason", action="append", default=[])
    parser.add_argument("--required", action="append", default=[], help="Mandatory dotted result field not recognized in the contract")
    args = parser.parse_args()

    case_path = Path(args.case).resolve()
    output, work = Path(args.output).resolve(), Path(args.work).resolve()
    try:
        case = read_json(case_path)
        if not isinstance(case, dict):
            raise ValueError("case JSON must contain an object")
    except (OSError, ValueError) as exc:
        print(json.dumps({"ok": False, "delivery_written": False, "error": f"cannot read case: {exc}"}, ensure_ascii=False, indent=2))
        return 2

    case_id = case.get("case_id", case.get("id"))
    reasons = args.reason or ["No usable image generation/edit tool was available; no figure generation or visual review was performed."]
    audit = input_audit(case, case_path)
    missing = [item["resolved_path"] for item in audit if not item["exists"]]
    mismatch = [item["resolved_path"] for item in audit if item["sha256_matches_declaration"] is False]
    reasons = list(dict.fromkeys(reasons + [f"Missing declared input: {path}" for path in missing] + [f"Input SHA-256 mismatch: {path}" for path in mismatch]))
    contract = case.get("output_contract", case.get("outputContract"))
    required = requirements(contract, args.required)

    output.mkdir(parents=True, exist_ok=True)
    work.mkdir(parents=True, exist_ok=True)
    existing_result_path = output / "result.json"
    if existing_result_path.exists():
        try:
            existing = read_json(existing_result_path)
            if not isinstance(existing, dict) or existing.get("status") not in ("partial", "failed") or existing.get("figures"):
                raise ValueError("refusing to overwrite a non-partial result or one that lists figures")
        except (OSError, ValueError) as exc:
            print(json.dumps({"ok": False, "delivery_written": False, "error": str(exc)}, ensure_ascii=False, indent=2))
            return 2
    for name in ("asset_map.json", "review.json"):
        path = output / name
        if not path.exists():
            continue
        try:
            previous = read_json(path)
            has_work = bool(previous.get("assets") or previous.get("figures")) if isinstance(previous, dict) else True
            calls = previous.get("tool_trace", []) if isinstance(previous, dict) else []
            has_work = has_work or any(isinstance(call, dict) and call.get("status") == "succeeded" for call in (calls if isinstance(calls, list) else []))
            if has_work:
                raise ValueError(f"refusing to overwrite existing audited/generated work in {path}")
        except (OSError, ValueError) as exc:
            print(json.dumps({"ok": False, "delivery_written": False, "error": str(exc)}, ensure_ascii=False, indent=2))
            return 2
    write_json(work / "output_contract.snapshot.json", contract)
    limitations = list(reasons)
    write_json(output / "asset_map.json", {"schema_version": "g01-partial/v1", "case_id": case_id, "status": args.status, "assets": [], "figures": [], "limitations": limitations})
    write_json(output / "style_config.json", {"style_version": "unconfirmed", "case_id": case_id, "status": args.status, "source_references": [], "palette": {}, "typography": {}, "object_styles": {}, "limitations": limitations})
    write_json(output / "review.json", {"case_id": case_id, "status": args.status, "tool_trace": [], "input_audit": audit, "render_review": {"status": "not_run", "artifact_reviews": []}, "limitations": limitations})

    result = {
        "case_id": case_id,
        "status": args.status,
        "figures": [],
        "asset_map": "asset_map.json",
        "style_config": "style_config.json",
        "review": "review.json",
        "limitations": limitations,
    }
    for name, spec in required.items():
        set_path(result, name, unavailable_value(name, spec, case_id, args.status, limitations))
    write_json(output / "result.json", result)

    contract_errors, checked = validate_contract(case, result, args.required)
    report = {
        "ok": True,
        "delivery_written": True,
        "completion": False,
        "status": args.status,
        "case_id": case_id,
        "result_path": str(output / "result.json"),
        "contract_snapshot_path": str(work / "output_contract.snapshot.json"),
        "required_fields_present": sorted(checked),
        "contract_errors_remaining": contract_errors,
        "missing_inputs": missing,
        "figure_files_created": [],
        "image_tool_called": False,
        "visual_review_performed": False,
        "note": "Exit 0 means the honest fallback was durably written, not that the case passed. Contract errors remain explicit; do not replace nulls with fabricated values.",
    }
    write_json(work / "partial_delivery_report.json", report)
    print(json.dumps(report, ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    sys.exit(main())
