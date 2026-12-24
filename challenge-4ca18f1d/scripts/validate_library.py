#!/usr/bin/env python3
"""Structural checks for one terminology case; never judges scholarly validity."""
from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

ARRAY_FILES = ("terms.json", "pending.json", "sources.json", "evidence.json", "changes.json")
REQUIRED = {
    "terms.json": ("term_id", "zh", "en", "subfield", "definition", "usage_boundary", "aliases", "evidence_ids", "collection_status", "review_status", "origin_status"),
    "pending.json": ("pending_id", "zh", "en", "reason", "missing_evidence", "source_ids", "evidence_ids", "next_action", "status"),
    "sources.json": ("source_id", "literature_id", "read_status", "actual_reading_scope", "concept_status"),
    "evidence.json": ("evidence_id", "source_id", "related_ids", "quote", "locator", "reading_scope", "language", "supports"),
    "changes.json": ("change_id", "target_id", "change_type", "before", "after", "reason", "evidence_ids", "status"),
}
ID_FIELD = {
    "terms.json": "term_id", "pending.json": "pending_id", "sources.json": "source_id",
    "evidence.json": "evidence_id", "changes.json": "change_id",
}
RUN_REQUIRED = ("case_id", "run_status", "input_path", "executed_at", "network", "tools", "actual_steps", "unfinished")


def load_json(path: Path):
    with path.open("r", encoding="utf-8") as handle:
        return json.load(handle)


def nonempty(value) -> bool:
    return isinstance(value, str) and bool(value.strip())


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("case_dir", type=Path)
    args = parser.parse_args()
    root = args.case_dir.resolve()
    errors: list[str] = []
    warnings: list[str] = []
    if not root.is_dir():
        print(f"ERROR: not a directory: {root}", file=sys.stderr)
        return 2
    data = {}
    for name in ARRAY_FILES + ("run-log.json",):
        path = root / name
        if not path.is_file():
            errors.append(f"missing file: {name}")
            continue
        try:
            data[name] = load_json(path)
        except (OSError, UnicodeError, json.JSONDecodeError) as exc:
            errors.append(f"cannot read {name}: {exc}")
    if not (root / "summary.md").is_file():
        errors.append("missing file: summary.md")
    for name in ARRAY_FILES:
        value = data.get(name)
        if value is None:
            continue
        if not isinstance(value, list):
            errors.append(f"{name}: top level must be an array")
            continue
        seen = set()
        id_field = ID_FIELD[name]
        for index, item in enumerate(value):
            label = f"{name}[{index}]"
            if not isinstance(item, dict):
                errors.append(f"{label}: must be an object")
                continue
            for field in REQUIRED[name]:
                if field not in item:
                    errors.append(f"{label}: missing field {field}")
            item_id = item.get(id_field)
            if not nonempty(item_id):
                errors.append(f"{label}: {id_field} must be a non-empty string")
            elif item_id in seen:
                errors.append(f"{label}: duplicate {id_field} {item_id}")
            else:
                seen.add(item_id)
    terms = data.get("terms.json") if isinstance(data.get("terms.json"), list) else []
    pending = data.get("pending.json") if isinstance(data.get("pending.json"), list) else []
    sources = data.get("sources.json") if isinstance(data.get("sources.json"), list) else []
    evidence = data.get("evidence.json") if isinstance(data.get("evidence.json"), list) else []
    changes = data.get("changes.json") if isinstance(data.get("changes.json"), list) else []
    source_by_id = {x.get("source_id"): x for x in sources if isinstance(x, dict) and nonempty(x.get("source_id"))}
    term_ids = {x.get("term_id") for x in terms if isinstance(x, dict) and nonempty(x.get("term_id"))}
    pending_ids = {x.get("pending_id") for x in pending if isinstance(x, dict) and nonempty(x.get("pending_id"))}
    evidence_ids = {x.get("evidence_id") for x in evidence if isinstance(x, dict) and nonempty(x.get("evidence_id"))}
    all_target_ids = term_ids | pending_ids
    for index, term in enumerate(terms):
        if not isinstance(term, dict):
            continue
        if term.get("collection_status") != "collected":
            errors.append(f"terms.json[{index}]: collection_status must be 'collected'")
        if term.get("origin_status") not in {"existing", "supplemented", "new"}:
            errors.append(f"terms.json[{index}]: invalid origin_status")
        for field in ("zh", "en", "subfield", "definition", "usage_boundary"):
            if not nonempty(term.get(field)):
                errors.append(f"terms.json[{index}]: {field} must be non-empty")
        refs = term.get("evidence_ids")
        if not isinstance(refs, list) or not refs:
            errors.append(f"terms.json[{index}]: collected term needs evidence_ids")
        elif not set(refs).issubset(evidence_ids):
            errors.append(f"terms.json[{index}]: unknown evidence_ids {sorted(set(refs) - evidence_ids)}")
        if not isinstance(term.get("aliases"), list):
            errors.append(f"terms.json[{index}]: aliases must be an array")
    normalized = {}
    for term in terms:
        if isinstance(term, dict) and nonempty(term.get("zh")) and nonempty(term.get("en")):
            key = (term["zh"].strip().casefold(), term["en"].strip().casefold())
            if key in normalized:
                warnings.append(f"possible duplicate expressions: {normalized[key]} and {term.get('term_id')}; require an explicit merge rationale")
            normalized[key] = term.get("term_id")
    for index, item in enumerate(sources):
        if not isinstance(item, dict):
            continue
        if item.get("read_status") not in {"read", "unread", "missing", "access_failed"}:
            errors.append(f"sources.json[{index}]: invalid read_status")
        if item.get("concept_status") not in {"corresponding", "concept_mismatch", "undetermined"}:
            errors.append(f"sources.json[{index}]: invalid concept_status")
    for index, item in enumerate(evidence):
        if not isinstance(item, dict):
            continue
        for field in ("quote", "locator", "reading_scope", "language", "supports"):
            if not nonempty(item.get(field)):
                errors.append(f"evidence.json[{index}]: {field} must be a non-empty string")
        source = source_by_id.get(item.get("source_id"))
        if source is None:
            errors.append(f"evidence.json[{index}]: unknown source_id {item.get('source_id')}")
        elif source.get("read_status") != "read":
            errors.append(f"evidence.json[{index}]: evidence attached to non-read source {item.get('source_id')}")
        related = item.get("related_ids")
        if not isinstance(related, list) or not related:
            errors.append(f"evidence.json[{index}]: related_ids must be non-empty")
        elif not set(related).issubset(all_target_ids):
            errors.append(f"evidence.json[{index}]: unknown related_ids {sorted(set(related) - all_target_ids)}")
    for index, item in enumerate(changes):
        if not isinstance(item, dict):
            continue
        refs = item.get("evidence_ids")
        if not isinstance(refs, list):
            errors.append(f"changes.json[{index}]: evidence_ids must be an array")
        elif not set(refs).issubset(evidence_ids):
            errors.append(f"changes.json[{index}]: unknown evidence_ids {sorted(set(refs) - evidence_ids)}")
        if item.get("change_type") == "merge" and not nonempty(item.get("merged_into")):
            errors.append(f"changes.json[{index}]: merge requires merged_into")
    run = data.get("run-log.json")
    if isinstance(run, dict):
        for field in RUN_REQUIRED:
            if field not in run:
                errors.append(f"run-log.json: missing field {field}")
        if run.get("run_status") not in {"completed", "partial", "not_run", "failed"}:
            errors.append("run-log.json: invalid run_status")
        if run.get("run_status") == "not_run" and (terms or evidence):
            errors.append("run-log.json: not_run cannot contain terms or evidence")
        if run.get("run_status") == "completed" and run.get("unfinished") not in ([], "", None):
            warnings.append("run-log.json: completed run still lists unfinished work")
    elif run is not None:
        errors.append("run-log.json: top level must be an object")
    for message in warnings:
        print(f"WARNING: {message}")
    for message in errors:
        print(f"ERROR: {message}", file=sys.stderr)
    if errors:
        print(f"FAILED: {len(errors)} error(s), {len(warnings)} warning(s)", file=sys.stderr)
        return 1
    print(f"PASS: structural checks only; {len(warnings)} warning(s); scholarly verification not assessed")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
