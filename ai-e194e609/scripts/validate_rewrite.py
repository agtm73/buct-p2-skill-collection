#!/usr/bin/env python3
"""Check rewrite output coverage and fields, not scientific fidelity or style."""
import argparse
import json
import re
import sys
from pathlib import Path

OUTER = {"case_id", "result", "evidence", "status", "uncertainties"}
STATUSES = {"成功", "部分完成", "无法判断", "失败"}
CHECK_FIELDS = ("preserved_facts", "evidence_and_claims", "citations", "scope", "change_summary", "residual_risks")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("result", type=Path)
    group = parser.add_mutually_exclusive_group()
    group.add_argument("--expected", help="Comma-separated target IDs, e.g. E01,E02")
    group.add_argument("--expected-count", type=int)
    args = parser.parse_args()
    try:
        value = json.loads(args.result.read_text(encoding="utf-8"))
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
    if not isinstance(value.get("case_id"), str) or not value.get("case_id", "").strip():
        errors.append("case_id must be a non-empty string")
    if value.get("status") not in STATUSES:
        errors.append("invalid status")
    if not isinstance(value.get("evidence"), (list, dict)):
        errors.append("evidence must be an array or object")
    if not isinstance(value.get("uncertainties"), list):
        errors.append("uncertainties must be an array")
    result = value.get("result")
    passages = result.get("passages") if isinstance(result, dict) else None
    if not isinstance(passages, list):
        errors.append("result.passages must be an array")
        passages = []
    seen = set()
    for index, item in enumerate(passages):
        label = f"result.passages[{index}]"
        if not isinstance(item, dict):
            errors.append(f"{label} must be an object")
            continue
        target = item.get("target_id")
        if not isinstance(target, str) or not re.fullmatch(r"E\d{2}", target):
            errors.append(f"{label}.target_id must look like E01")
        elif target in seen:
            errors.append(f"duplicate target_id: {target}")
        else:
            seen.add(target)
        if not isinstance(item.get("replacement_text"), str) or not item.get("replacement_text", "").strip():
            errors.append(f"{label}.replacement_text must be non-empty")
        check = item.get("fidelity_check")
        if not isinstance(check, dict):
            errors.append(f"{label}.fidelity_check must be an object")
        else:
            for field in CHECK_FIELDS:
                if field not in check:
                    errors.append(f"{label}.fidelity_check missing {field}")
            if not isinstance(check.get("residual_risks"), list):
                errors.append(f"{label}.fidelity_check.residual_risks must be an array")
    expected = None
    if args.expected is not None:
        expected = {part.strip() for part in args.expected.split(",") if part.strip()}
        if not expected:
            errors.append("--expected did not contain any target IDs")
    elif args.expected_count is not None:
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
    print("PASS: structure and target coverage only; factual fidelity and writing quality not assessed")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
