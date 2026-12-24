#!/usr/bin/env python3
"""Check per-candidate output structure, not verdict correctness or contextual quality."""
import argparse
import json
import re
import sys
from pathlib import Path

OUTER = {"case_id", "result", "evidence", "status", "uncertainties"}
STATUSES = {"成功", "部分完成", "无法判断", "失败"}
VERDICTS = {"应修改", "应保留"}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("result", type=Path)
    group = parser.add_mutually_exclusive_group()
    group.add_argument("--expected", help="Comma-separated candidate IDs")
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
    judgments = result.get("judgments") if isinstance(result, dict) else None
    if not isinstance(judgments, list):
        errors.append("result.judgments must be an array")
        judgments = []
    seen = set()
    for index, item in enumerate(judgments):
        label = f"result.judgments[{index}]"
        if not isinstance(item, dict):
            errors.append(f"{label} must be an object")
            continue
        candidate = item.get("candidate_id")
        if not isinstance(candidate, str) or not re.fullmatch(r"(?:C\d{2}|P\d{2})-\d+", candidate):
            errors.append(f"{label}.candidate_id has invalid form")
        elif candidate in seen:
            errors.append(f"duplicate candidate_id: {candidate}")
        else:
            seen.add(candidate)
        features = item.get("observed_features")
        if not ((isinstance(features, str) and features.strip()) or (isinstance(features, list) and features and all(isinstance(x, str) and x.strip() for x in features))):
            errors.append(f"{label}.observed_features must be non-empty text or a non-empty string array")
        if item.get("verdict") not in VERDICTS:
            errors.append(f"{label}.verdict must be exactly 应修改 or 应保留")
        if not isinstance(item.get("contextual_function"), str) or not item.get("contextual_function", "").strip():
            errors.append(f"{label}.contextual_function must be non-empty")
        if not isinstance(item.get("handling_direction"), str) or not item.get("handling_direction", "").strip():
            errors.append(f"{label}.handling_direction must be non-empty")
        evidence = item.get("evidence")
        if not isinstance(evidence, list) or not evidence:
            errors.append(f"{label}.evidence must be a non-empty array")
        else:
            for evidence_index, entry in enumerate(evidence):
                if not isinstance(entry, dict):
                    errors.append(f"{label}.evidence[{evidence_index}] must be an object")
                    continue
                for field in ("quote", "locator"):
                    if not isinstance(entry.get(field), str) or not entry.get(field, "").strip():
                        errors.append(f"{label}.evidence[{evidence_index}].{field} must be non-empty")
        if any(key in item for key in ("replacement_text", "rewrite", "rewritten_text")):
            errors.append(f"{label} contains a rewrite field; this task is judgment only")
    expected = None
    if args.expected is not None:
        expected = {part.strip() for part in args.expected.split(",") if part.strip()}
        if not expected:
            errors.append("--expected did not contain candidate IDs")
    elif args.expected_count is not None:
        if args.expected_count < 0:
            errors.append("--expected-count must be non-negative")
        elif len(judgments) != args.expected_count:
            errors.append(f"expected {args.expected_count} judgments, found {len(judgments)}")
    if expected is not None:
        for candidate in sorted(expected - seen):
            errors.append(f"missing candidate: {candidate}")
        for candidate in sorted(seen - expected):
            errors.append(f"unexpected candidate: {candidate}")
    for error in errors:
        print(f"ERROR: {error}", file=sys.stderr)
    if errors:
        return 1
    print("PASS: structure, coverage and binary values only; verdicts and contextual reasons not assessed")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
