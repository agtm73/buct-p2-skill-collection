#!/usr/bin/env python3
"""G03 hash-chain/local-edit checks; pixels and blending require rendered review."""
from pathlib import Path
import argparse
import sys
from contract_utils import read_json, sha256, validate_contract, validate_artifacts, validate_evidence, emit

REVIEW_CHECKS = {"target_change", "protected_regions", "prior_changes", "version_base", "visual_blending", "scientific_preservation", "rendering"}

def resolve_path(value, base, case_dir, output):
    path = Path(value)
    if path.is_absolute():
        return path
    return (case_dir if base == "input" else output) / path

def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--case", required=True)
    parser.add_argument("--output", required=True)
    parser.add_argument("--ledger")
    parser.add_argument("--rounds")
    parser.add_argument("--review")
    parser.add_argument("--artifact", action="append", default=[])
    parser.add_argument("--required", action="append", default=[])
    parser.add_argument("--structure-only", action="store_true")
    parser.add_argument("--report")
    args = parser.parse_args()
    case_path, output = Path(args.case).resolve(), Path(args.output).resolve()
    errors, warnings = [], []
    try:
        case, result = read_json(case_path), read_json(output / "result.json")
    except (OSError, ValueError) as exc:
        return emit({"ok": False, "errors": [f"cannot read case/result: {exc}"]}, args.report)
    contract_errors, checked = validate_contract(case, result, args.required)
    errors.extend(contract_errors)
    ledger_path = Path(args.ledger) if args.ledger else output / "version_ledger.json"
    rounds_path = Path(args.rounds) if args.rounds else output / "edit_rounds.json"
    review_path = Path(args.review) if args.review else output / "review.json"
    artifacts = list(args.artifact)
    versions, version_paths = {}, set()
    try:
        ledger = read_json(ledger_path)
        entries = ledger.get("versions", [])
        if not isinstance(entries, list) or not entries:
            errors.append("version_ledger.versions must be a non-empty list")
            entries = []
        for index, version in enumerate(entries):
            if not isinstance(version, dict):
                errors.append(f"versions[{index}] must be an object")
                continue
            version_id = version.get("version_id")
            if not version_id or version_id in versions:
                errors.append(f"versions[{index}] needs a unique version_id")
                continue
            versions[version_id] = version
            path = resolve_path(version.get("path", ""), version.get("path_base", "output"), case_path.parent, output)
            if not path.is_file():
                errors.append(f"versions[{index}] path is not a real file: {path}")
            elif version.get("sha256") != sha256(path):
                errors.append(f"versions[{index}] sha256 does not match immutable version bytes")
            normalized = str(path.resolve())
            if normalized in version_paths:
                errors.append(f"versions[{index}] reuses/overwrites another version path")
            version_paths.add(normalized)
            if version.get("path_base") == "output" and version.get("path") and version.get("status") == "accepted":
                artifacts.append(version["path"])
        for version_id, version in versions.items():
            parent = version.get("parent_version")
            if parent is not None and parent not in versions:
                errors.append(f"{version_id} has unknown parent_version: {parent}")
            if parent == version_id:
                errors.append(f"{version_id} cannot be its own parent")
    except (OSError, ValueError) as exc:
        errors.append(f"invalid version ledger: {exc}")
    try:
        edit_rounds = read_json(rounds_path)
        rounds = edit_rounds.get("rounds", [])
        if not isinstance(rounds, list) or not rounds:
            errors.append("edit_rounds.rounds must be a non-empty list")
            rounds = []
        round_ids, expected_order = set(), []
        for index, item in enumerate(rounds):
            if not isinstance(item, dict):
                errors.append(f"rounds[{index}] must be an object")
                continue
            round_id = item.get("round_id")
            if not round_id or round_id in round_ids:
                errors.append(f"rounds[{index}] needs a unique round_id")
            round_ids.add(round_id)
            if item.get("round_index") != index + 1:
                errors.append(f"rounds[{index}] round_index must be contiguous and start at 1")
            base_id, output_id = item.get("base_version"), item.get("output_version")
            base, produced = versions.get(base_id), versions.get(output_id)
            if base is None or produced is None:
                errors.append(f"rounds[{index}] base_version/output_version must exist in ledger")
                continue
            if item.get("base_sha256") != base.get("sha256"):
                errors.append(f"rounds[{index}] selected base hash differs from ledger")
            if produced.get("parent_version") != base_id or produced.get("created_by_round") != round_id:
                errors.append(f"rounds[{index}] output version must point to selected base and creating round")
            if base.get("path") == produced.get("path") and base.get("path_base") == produced.get("path_base"):
                errors.append(f"rounds[{index}] must not overwrite its base image")
            if not item.get("target_object") or not item.get("requested_change"):
                errors.append(f"rounds[{index}] needs target_object and exact requested_change")
            protected = item.get("protected_regions")
            if not isinstance(protected, list) or not protected:
                errors.append(f"rounds[{index}] must enumerate protected regions including background/non-target content")
            mask = resolve_path(item.get("mask_path", ""), item.get("mask_path_base", "output"), case_path.parent, output)
            if not mask.is_file() or mask.stat().st_size == 0:
                errors.append(f"rounds[{index}] mask_path must be a real saved mask/region file")
            elif item.get("mask_sha256") != sha256(mask):
                errors.append(f"rounds[{index}] mask_sha256 mismatch")
            # Every accepted change on the selected ancestry branch must be declared inherited.
            ancestors, cursor, visited = [], base_id, set()
            while cursor is not None and cursor not in visited and cursor in versions:
                visited.add(cursor)
                creator = versions[cursor].get("created_by_round")
                if creator:
                    ancestors.append(creator)
                cursor = versions[cursor].get("parent_version")
            if set(item.get("inherits_rounds", [])) != set(ancestors):
                errors.append(f"rounds[{index}] inherits_rounds must equal all edits on the selected base ancestry: {ancestors}")
            for key in ("comparison_path", "log_path"):
                if not item.get(key):
                    errors.append(f"rounds[{index}] missing {key}")
                else:
                    artifacts.append(item[key])
            expected_order.append(round_id)
        if set(item.get("inherits_rounds", []) if rounds and isinstance(rounds[-1], dict) else []) - round_ids:
            errors.append("inherits_rounds references an unknown round")
    except (OSError, ValueError) as exc:
        errors.append(f"invalid edit rounds: {exc}")
    try:
        review = read_json(review_path)
        errors.extend(validate_evidence(review, args.structure_only, output, artifacts))
        if not args.structure_only and isinstance(review, dict):
            for index, item in enumerate(review.get("render_review", {}).get("artifact_reviews", [])):
                missing = REVIEW_CHECKS - set(item.get("checks", {}))
                if missing:
                    errors.append(f"artifact_reviews[{index}] missing checks: {sorted(missing)}")
    except (OSError, ValueError) as exc:
        if not args.structure_only:
            errors.append(f"invalid review: {exc}")
        else:
            warnings.append("review not loaded in structure-only mode")
    if not artifacts and not args.structure_only:
        errors.append("provide every contract-required image/comparison/log with --artifact")
    errors.extend(validate_artifacts(output, artifacts))
    report = {"ok": not errors, "mode": "structure_only" if args.structure_only else "runtime", "case_id": result.get("case_id"), "required_fields_checked": sorted(checked), "artifacts_checked": sorted(set(artifacts)), "visual_or_model_quality_certified": False if args.structure_only else "hash lineage and records only; pixels/blending need visual evidence", "errors": errors, "warnings": warnings}
    return emit(report, args.report)

if __name__ == "__main__":
    sys.exit(main())
