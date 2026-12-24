#!/usr/bin/env python3
"""Check judgment structure, source mapping and coverage, not verdict correctness."""
import argparse
import hashlib
import json
import re
import sys
from pathlib import Path

OUTER = {"case_id", "result", "evidence", "status", "uncertainties"}
STATUSES = {"成功", "部分完成", "无法判断", "失败"}
VERDICTS = {"应修改", "应保留"}
EVIDENCE_ROLES = {"candidate", "context", "design"}
ID_FORM = re.compile(r"(?:C\d{2}|P\d{2})-\d+")


def read_json(path):
    return json.loads(path.read_text(encoding="utf-8"))


def nonempty_text(value):
    return isinstance(value, str) and bool(value.strip())


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("result", type=Path)
    group = parser.add_mutually_exclusive_group()
    group.add_argument("--expected", help="Comma-separated candidate IDs")
    group.add_argument("--expected-count", type=int)
    parser.add_argument("--input", type=Path, help="Case input.json: verify case, hashes and candidate_groups")
    parser.add_argument("--inventory", type=Path, help="docx_inventory.py JSON: verify evidence quotes against source")
    args = parser.parse_args()
    try:
        value = read_json(args.result)
        source_input = read_json(args.input) if args.input else None
        inventory = read_json(args.inventory) if args.inventory else None
    except (OSError, UnicodeError, json.JSONDecodeError) as exc:
        print(f"ERROR: cannot read JSON: {exc}", file=sys.stderr)
        return 2

    errors = []
    if not isinstance(value, dict):
        errors.append("top level must be an object")
        value = {}
    for field in sorted(OUTER - set(value)):
        errors.append(f"missing outer field: {field}")
    if set(value) - OUTER:
        errors.append(f"unexpected outer fields: {sorted(set(value) - OUTER)}")
    case_id = value.get("case_id")
    if not nonempty_text(case_id):
        errors.append("case_id must be a non-empty string")
    if value.get("status") not in STATUSES:
        errors.append("invalid status")
    if not isinstance(value.get("evidence"), (list, dict)):
        errors.append("evidence must be an array or object")
    if not isinstance(value.get("uncertainties"), list):
        errors.append("uncertainties must be an array")

    expected = None
    if args.expected is not None:
        expected = {part.strip() for part in args.expected.split(",") if part.strip()}
        if not expected:
            errors.append("--expected did not contain candidate IDs")
    if args.expected is None and args.expected_count is None:
        errors.append("coverage expectation required: use --expected or --expected-count; candidate_groups may be incomplete")
    input_group_ids = set()
    if source_input is not None:
        if not isinstance(source_input, dict):
            errors.append("--input must contain an object")
            source_input = {}
        input_case = source_input.get("case_id")
        if case_id != input_case:
            errors.append(f"case_id {case_id!r} does not match input case_id {input_case!r}")
        groups = source_input.get("candidate_groups", [])
        if not isinstance(groups, list):
            errors.append("input candidate_groups must be an array")
            groups = []
        input_ids = set()
        for index, group_value in enumerate(groups):
            if not isinstance(group_value, dict) or not nonempty_text(group_value.get("id")):
                errors.append(f"input candidate_groups[{index}].id must be non-empty")
                continue
            candidate = group_value["id"]
            if not ID_FORM.fullmatch(candidate):
                errors.append(f"input candidate_groups[{index}].id has invalid form: {candidate}")
            if candidate in input_ids:
                errors.append(f"duplicate input candidate group: {candidate}")
            input_ids.add(candidate)
        input_group_ids = input_ids
        if args.expected is not None and input_ids and not input_ids.issubset(expected):
            errors.append(f"--expected omits input candidate_groups: {sorted(input_ids - expected)}")
        outer_evidence = value.get("evidence")
        if isinstance(outer_evidence, dict):
            if "input_sha256" in outer_evidence:
                actual = hashlib.sha256(args.input.read_bytes()).hexdigest()
                if outer_evidence["input_sha256"] != actual:
                    errors.append("evidence.input_sha256 does not match --input")
            declared = outer_evidence.get("declared_material")
            if isinstance(declared, dict):
                material = source_input.get("material", {})
                if "expected_sha256" in declared and declared["expected_sha256"] != material.get("sha256"):
                    errors.append("evidence.declared_material.expected_sha256 does not match input material")
                if "availability" in declared and isinstance(material.get("path"), str):
                    material_path = (args.input.parent / material["path"]).resolve()
                    actual_availability = "present" if material_path.is_file() else "missing"
                    if declared["availability"] != actual_availability:
                        errors.append(f"evidence.declared_material.availability must be {actual_availability}")
                    if value.get("status") == "成功" and actual_availability == "missing":
                        errors.append("status cannot be 成功 when the declared Word material is missing")

    result = value.get("result")
    judgments = result.get("judgments") if isinstance(result, dict) else None
    if not isinstance(judgments, list):
        errors.append("result.judgments must be an array")
        judgments = []
    if value.get("status") == "成功" and not judgments:
        errors.append("status 成功 requires at least one judgment")

    source_paragraphs = []
    if inventory is not None:
        if not isinstance(inventory, dict) or not isinstance(inventory.get("paragraphs"), list):
            errors.append("--inventory must be docx_inventory.py output with a paragraphs array")
        else:
            source_paragraphs = [p.get("text", "") for p in inventory["paragraphs"] if isinstance(p, dict)]

    seen = set()
    for index, item in enumerate(judgments):
        label = f"result.judgments[{index}]"
        if not isinstance(item, dict):
            errors.append(f"{label} must be an object")
            continue
        candidate = item.get("candidate_id")
        if not nonempty_text(candidate) or not ID_FORM.fullmatch(candidate):
            errors.append(f"{label}.candidate_id has invalid form")
        elif candidate in seen:
            errors.append(f"duplicate candidate_id: {candidate}")
        else:
            seen.add(candidate)
        if isinstance(case_id, str) and re.fullmatch(r"(?:C|P)\d{2}", case_id) and nonempty_text(candidate):
            if not candidate.startswith(case_id + "-"):
                errors.append(f"{label}.candidate_id must start with {case_id}-")
        features = item.get("observed_features")
        if not ((nonempty_text(features)) or (isinstance(features, list) and features and all(nonempty_text(x) for x in features))):
            errors.append(f"{label}.observed_features must be non-empty text or a non-empty string array")
        if item.get("verdict") not in VERDICTS:
            errors.append(f"{label}.verdict must be exactly 应修改 or 应保留")
        if not nonempty_text(item.get("contextual_function")):
            errors.append(f"{label}.contextual_function must be non-empty")
        if not nonempty_text(item.get("handling_direction")):
            errors.append(f"{label}.handling_direction must be non-empty")
        evidence = item.get("evidence")
        if not isinstance(evidence, list) or not evidence:
            errors.append(f"{label}.evidence must be a non-empty array")
        else:
            roles = set()
            for evidence_index, entry in enumerate(evidence):
                entry_label = f"{label}.evidence[{evidence_index}]"
                if not isinstance(entry, dict):
                    errors.append(f"{entry_label} must be an object")
                    continue
                for field in ("quote", "locator"):
                    if not nonempty_text(entry.get(field)):
                        errors.append(f"{entry_label}.{field} must be non-empty")
                role = entry.get("role")
                if role not in EVIDENCE_ROLES:
                    errors.append(f"{entry_label}.role must be candidate, context or design")
                else:
                    roles.add(role)
                quote = entry.get("quote")
                if inventory is not None and nonempty_text(quote) and not any(quote in text for text in source_paragraphs):
                    errors.append(f"{entry_label}.quote is not an exact substring of the inventoried source")
            if "candidate" not in roles:
                errors.append(f"{label}.evidence needs a candidate-role source quote")
        if any(key in item for key in ("replacement_text", "rewrite", "rewritten_text", "original_text")):
            errors.append(f"{label} contains a rewrite field; this task is judgment only")

    if args.expected_count is not None:
        if args.expected_count < 0:
            errors.append("--expected-count must be non-negative")
        elif len(judgments) != args.expected_count:
            errors.append(f"expected {args.expected_count} judgments, found {len(judgments)}")
    for candidate in sorted(input_group_ids - seen):
        errors.append(f"missing input candidate group: {candidate}")
    if expected is not None:
        for candidate in sorted(expected - seen):
            errors.append(f"missing candidate: {candidate}")
        for candidate in sorted(seen - expected):
            errors.append(f"unexpected candidate: {candidate}")
    for error in errors:
        print(f"ERROR: {error}", file=sys.stderr)
    if errors:
        return 1
    print("PASS: structure, coverage, source mapping and binary values only; verdicts and contextual reasons not assessed")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
