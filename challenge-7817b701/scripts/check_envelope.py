#!/usr/bin/env python3
"""Validate only the five public outer fields of a turn result."""
import argparse
import json
import sys
from pathlib import Path

FIELDS = {"case_id", "result", "evidence", "status", "uncertainties"}
STATUSES = {"成功", "部分完成", "无法判断", "失败"}


def empty(value):
    return value is None or value == "" or value == [] or value == {}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("result", type=Path)
    args = parser.parse_args()
    try:
        value = json.loads(args.result.read_text(encoding="utf-8"))
    except (OSError, UnicodeError, json.JSONDecodeError) as exc:
        print(f"ERROR: cannot read JSON: {exc}", file=sys.stderr)
        return 2
    errors = []
    if not isinstance(value, dict):
        errors.append("top level must be an object")
    else:
        for field in sorted(FIELDS - set(value)):
            errors.append(f"missing field: {field}")
        extra = set(value) - FIELDS
        if extra:
            errors.append(f"unexpected outer fields: {sorted(extra)}")
        if not isinstance(value.get("case_id"), str) or not value.get("case_id", "").strip():
            errors.append("case_id must be a non-empty string")
        if empty(value.get("result")):
            errors.append("result must be non-empty")
        if not isinstance(value.get("evidence"), (list, dict)):
            errors.append("evidence must be an array or object")
        if value.get("status") not in STATUSES:
            errors.append(f"status must be one of {sorted(STATUSES)}")
        if not isinstance(value.get("uncertainties"), list):
            errors.append("uncertainties must be an array (empty when none)")
    for error in errors:
        print(f"ERROR: {error}", file=sys.stderr)
    if errors:
        return 1
    print("PASS: outer structure only; task routing, fidelity and scope not assessed")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
