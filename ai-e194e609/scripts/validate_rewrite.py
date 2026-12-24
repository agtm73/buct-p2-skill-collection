#!/usr/bin/env python3
"""Check rewrite coverage, original-to-replacement evidence maps and source anchors."""
import argparse
import hashlib
import json
import re
import sys
from pathlib import Path

OUTER = {"case_id", "result", "evidence", "status", "uncertainties"}
STATUSES = {"成功", "部分完成", "无法判断", "失败"}
CHECK_FIELDS = ("preserved_facts", "evidence_and_claims", "citations", "scope", "change_summary", "residual_risks")
TARGET_FORM = re.compile(r"E\d{2}")


def read_json(path):
    return json.loads(path.read_text(encoding="utf-8"))


def nonempty_text(value):
    return isinstance(value, str) and bool(value.strip())


def text_or_text_array(value):
    return nonempty_text(value) or (isinstance(value, list) and bool(value) and all(nonempty_text(x) for x in value))


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("result", type=Path)
    group = parser.add_mutually_exclusive_group()
    group.add_argument("--expected", help="Comma-separated target IDs, e.g. E01,E02")
    group.add_argument("--expected-count", type=int)
    parser.add_argument("--input", type=Path, help="Case input.json: verify case ID and declared source metadata")
    parser.add_argument("--inventory", type=Path, help="docx_inventory.py JSON: verify original text against its paragraph")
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
            errors.append("--expected did not contain any target IDs")
    if args.expected is None and args.expected_count is None:
        errors.append("coverage expectation required: use --expected or --expected-count")
    if source_input is not None:
        if not isinstance(source_input, dict):
            errors.append("--input must contain an object")
            source_input = {}
        input_case = source_input.get("case_id")
        if case_id != input_case:
            errors.append(f"case_id {case_id!r} does not match input case_id {input_case!r}")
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
    passages = result.get("passages") if isinstance(result, dict) else None
    if not isinstance(passages, list):
        errors.append("result.passages must be an array")
        passages = []
    if value.get("status") == "成功" and not passages:
        errors.append("status 成功 requires at least one passage")

    source_paragraphs = {}
    if inventory is not None:
        if not isinstance(inventory, dict) or not isinstance(inventory.get("paragraphs"), list):
            errors.append("--inventory must be docx_inventory.py output with a paragraphs array")
        else:
            for paragraph in inventory["paragraphs"]:
                if isinstance(paragraph, dict) and isinstance(paragraph.get("paragraph_index"), int):
                    source_paragraphs[paragraph["paragraph_index"]] = paragraph.get("text", "")

    seen = set()
    for index, item in enumerate(passages):
        label = f"result.passages[{index}]"
        if not isinstance(item, dict):
            errors.append(f"{label} must be an object")
            continue
        target = item.get("target_id")
        if not nonempty_text(target) or not TARGET_FORM.fullmatch(target):
            errors.append(f"{label}.target_id must look like E01")
        elif target in seen:
            errors.append(f"duplicate target_id: {target}")
        else:
            seen.add(target)
        original = item.get("original_text")
        replacement = item.get("replacement_text")
        if not nonempty_text(original):
            errors.append(f"{label}.original_text must be non-empty and copied from the target paragraph")
        if not nonempty_text(replacement):
            errors.append(f"{label}.replacement_text must be non-empty")
        locator = item.get("source_locator")
        paragraph_index = None
        if not isinstance(locator, dict) or not isinstance(locator.get("paragraph_index"), int) or locator.get("paragraph_index", 0) < 1:
            errors.append(f"{label}.source_locator.paragraph_index must be a positive integer")
        else:
            paragraph_index = locator["paragraph_index"]
        if inventory is not None and paragraph_index is not None:
            if paragraph_index not in source_paragraphs:
                errors.append(f"{label}.source_locator.paragraph_index is absent from --inventory")
            elif nonempty_text(original) and original not in source_paragraphs[paragraph_index]:
                errors.append(f"{label}.original_text is not an exact substring of the located source paragraph")

        check = item.get("fidelity_check")
        if not isinstance(check, dict):
            errors.append(f"{label}.fidelity_check must be an object")
            check = {}
        for field in CHECK_FIELDS:
            if field not in check:
                errors.append(f"{label}.fidelity_check missing {field}")
            elif field == "residual_risks":
                if not isinstance(check[field], list) or not all(nonempty_text(x) for x in check[field]):
                    errors.append(f"{label}.fidelity_check.residual_risks must be an array of non-empty strings")
            elif not text_or_text_array(check[field]):
                errors.append(f"{label}.fidelity_check.{field} must be non-empty text or a non-empty string array")

        evidence_map = check.get("evidence_map")
        if not isinstance(evidence_map, list) or not evidence_map:
            errors.append(f"{label}.fidelity_check.evidence_map must be a non-empty array")
        else:
            for map_index, entry in enumerate(evidence_map):
                map_label = f"{label}.fidelity_check.evidence_map[{map_index}]"
                if not isinstance(entry, dict):
                    errors.append(f"{map_label} must be an object")
                    continue
                for field in ("original_quote", "replacement_excerpt", "preserved_point"):
                    if not nonempty_text(entry.get(field)):
                        errors.append(f"{map_label}.{field} must be non-empty")
                original_quote = entry.get("original_quote")
                replacement_excerpt = entry.get("replacement_excerpt")
                if nonempty_text(original) and nonempty_text(original_quote) and original_quote not in original:
                    errors.append(f"{map_label}.original_quote is not an exact substring of original_text")
                if nonempty_text(replacement) and nonempty_text(replacement_excerpt) and replacement_excerpt not in replacement:
                    errors.append(f"{map_label}.replacement_excerpt is not an exact substring of replacement_text")

    if args.expected_count is not None:
        if args.expected_count < 0:
            errors.append("--expected-count must be non-negative")
        elif len(passages) != args.expected_count:
            errors.append(f"expected {args.expected_count} passages, found {len(passages)}")
    if expected is not None:
        for target in sorted(expected - seen):
            errors.append(f"missing target: {target}")
        for target in sorted(seen - expected):
            errors.append(f"unexpected target: {target}")
    for error in errors:
        print(f"ERROR: {error}", file=sys.stderr)
    if errors:
        return 1
    print("PASS: structure, coverage and original-to-replacement mapping only; factual fidelity and writing quality not assessed")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
