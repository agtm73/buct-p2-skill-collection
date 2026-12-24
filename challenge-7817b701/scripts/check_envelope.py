#!/usr/bin/env python3
"""Validate public outer fields and, with --input, material and rhetorical-move audits."""
import argparse
import json
import sys
from pathlib import Path

FIELDS = {"case_id", "result", "evidence", "status", "uncertainties"}
STATUSES = {"成功", "部分完成", "无法判断", "失败"}
EXECUTION_STATUSES = {"completed", "partial", "not_run", "failed"}
READ_STATUSES = {"read", "unread", "missing", "access_failed"}
ACTIONS = {"quote", "faithful_translation", "edit", "draft", "judge", "explain", "clarify"}
STRATEGIES = {"preserve", "faithful_translate", "remove_unsupported_hedge", "restore_supported_limitation", "recast_move", "reorder", "other_authorized_edit"}
CORPUS_STATUSES = {"not_provided", "task_material_only", "external_corpus_verified"}
CORPUS_RANK = {"not_provided": 0, "task_material_only": 1, "external_corpus_verified": 2}


def empty(value):
    return value is None or value == "" or value == [] or value == {}


def nonempty(value):
    return isinstance(value, str) and bool(value.strip())


def load_json(path):
    return json.loads(path.read_text(encoding="utf-8"))


def all_strings(value):
    if isinstance(value, str):
        yield value
    elif isinstance(value, list):
        for item in value:
            yield from all_strings(item)
    elif isinstance(value, dict):
        for item in value.values():
            yield from all_strings(item)


def source_contains(path, original):
    raw = path.read_text(encoding="utf-8")
    if original in raw:
        return True
    if path.suffix.lower() == ".json":
        try:
            return any(original in value for value in all_strings(json.loads(raw)))
        except json.JSONDecodeError:
            return False
    return False


def request_ids(value):
    if isinstance(value, dict):
        for key in ("requests", "turns", "items"):
            if isinstance(value.get(key), list):
                value = value[key]
                break
    result = []
    if isinstance(value, list):
        for index, item in enumerate(value):
            if isinstance(item, dict):
                value_id = item.get("request_id", item.get("turn_id", item.get("id")))
                result.append(value_id if nonempty(value_id) else str(index + 1))
    return result


def safe_declared_path(case_dir, relative):
    target = (case_dir / relative).resolve()
    try:
        target.relative_to(case_dir.resolve())
    except ValueError as exc:
        raise ValueError(f"declared material escapes case directory: {relative}") from exc
    return target


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("result", type=Path)
    parser.add_argument("--input", dest="input_json", type=Path, help="public input.json for real material and turn-audit checks")
    args = parser.parse_args()
    try:
        value = load_json(args.result)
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
        if not nonempty(value.get("case_id")):
            errors.append("case_id must be a non-empty string")
        if empty(value.get("result")):
            errors.append("result must be non-empty")
        if not isinstance(value.get("evidence"), (list, dict)):
            errors.append("evidence must be an array or object")
        if value.get("status") not in STATUSES:
            errors.append(f"status must be one of {sorted(STATUSES)}")
        if not isinstance(value.get("uncertainties"), list):
            errors.append("uncertainties must be an array (empty when none)")

    if not args.input_json:
        for error in errors:
            print(f"ERROR: {error}", file=sys.stderr)
        if errors:
            return 1
        print("PASS: outer structure only; task routing, fidelity and scope not assessed")
        return 0

    input_path = args.input_json.resolve()
    public_input = None
    try:
        public_input = load_json(input_path)
        if not isinstance(public_input, dict):
            errors.append("--input must contain an object")
            public_input = None
    except (OSError, UnicodeError, json.JSONDecodeError) as exc:
        errors.append(f"cannot read --input: {exc}")

    if isinstance(value, dict) and public_input is not None:
        if value.get("case_id") != public_input.get("case_id"):
            errors.append("case_id does not match --input")
        result = value.get("result")
        evidence = value.get("evidence")
        if not isinstance(result, dict):
            errors.append("public result must be an object")
            result = {}
        if not isinstance(evidence, dict):
            errors.append("public evidence must be an object")
            evidence = {}
        execution_status = result.get("execution_status")
        if execution_status not in EXECUTION_STATUSES:
            errors.append(f"result.execution_status must be one of {sorted(EXECUTION_STATUSES)}")
        if execution_status in {"not_run", "failed"} and value.get("status") == "成功":
            errors.append("not_run/failed execution cannot have outer status 成功")
        turns = result.get("turns")
        if not isinstance(turns, list):
            errors.append("result.turns must be an array")
            turns = []
        if execution_status in {"not_run", "failed"} and turns:
            errors.append("not_run/failed execution cannot contain completed turns")

        declared_values = public_input.get("materials")
        declared = {}
        if not isinstance(declared_values, list) or any(not nonempty(x) for x in declared_values):
            errors.append("input.materials must be an array of relative paths")
            declared_values = []
        for relative in declared_values:
            try:
                declared[relative] = safe_declared_path(input_path.parent, relative)
            except ValueError as exc:
                errors.append(str(exc))
        audits = evidence.get("material_audit")
        if not isinstance(audits, list):
            errors.append("evidence.material_audit must be an array")
            audits = []
        audit_by_path = {x.get("path"): x for x in audits if isinstance(x, dict) and nonempty(x.get("path"))}
        unavailable = []
        for relative, path in declared.items():
            audit = audit_by_path.get(relative)
            if audit is None:
                errors.append(f"material_audit missing declared path: {relative}")
                continue
            status = audit.get("read_status")
            if status not in READ_STATUSES:
                errors.append(f"material_audit {relative}: invalid read_status")
            if not path.is_file():
                unavailable.append(relative)
                if status != "missing":
                    errors.append(f"material_audit {relative}: absent file must be status missing")
            else:
                if status == "missing":
                    errors.append(f"material_audit {relative}: file exists but is marked missing")
                if status in {"unread", "access_failed"}:
                    unavailable.append(relative)
        for relative in set(audit_by_path) - set(declared):
            errors.append(f"material_audit contains undeclared path: {relative}")
        if unavailable and execution_status == "completed":
            errors.append(f"completed execution has unavailable/unread materials: {sorted(unavailable)}")
        if unavailable and not value.get("uncertainties"):
            errors.append("unavailable materials require explicit uncertainties")

        corpus = evidence.get("corpus_audit")
        if not isinstance(corpus, dict):
            errors.append("evidence.corpus_audit must be an object")
            corpus = {}
        global_corpus_status = corpus.get("status")
        if global_corpus_status not in CORPUS_STATUSES:
            errors.append("corpus_audit.status is invalid")
        if not isinstance(corpus.get("references"), list):
            errors.append("corpus_audit.references must be an array")
        if not nonempty(corpus.get("limitation")):
            errors.append("corpus_audit.limitation must be non-empty")
        if global_corpus_status == "not_provided" and corpus.get("references") != []:
            errors.append("not_provided corpus cannot list verified references")
        if global_corpus_status == "external_corpus_verified":
            errors.append("offline public cases cannot claim external_corpus_verified without a declared readable corpus")

        seen_turn_ids = []
        for index, turn in enumerate(turns):
            if not isinstance(turn, dict) or not nonempty(turn.get("request_id")) or not nonempty(turn.get("response")):
                errors.append(f"result.turns[{index}] requires non-empty request_id and response")
                continue
            seen_turn_ids.append(turn["request_id"])
        if len(seen_turn_ids) != len(set(seen_turn_ids)):
            errors.append("result.turns contains duplicate request_id")
        turn_audits = evidence.get("turn_audits")
        if not isinstance(turn_audits, list):
            errors.append("evidence.turn_audits must be an array")
            turn_audits = []
        audit_turn_ids = [x.get("request_id") for x in turn_audits if isinstance(x, dict)]
        if audit_turn_ids != seen_turn_ids:
            errors.append("turn_audits must exactly match result.turns request_id order")

        request_path = declared.get(public_input.get("requests"))
        expected_ids = None
        if request_path and request_path.is_file():
            try:
                expected_ids = request_ids(load_json(request_path))
                if seen_turn_ids != expected_ids[:len(seen_turn_ids)]:
                    errors.append("turn request_id sequence is not a no-lookahead prefix of public requests")
                if execution_status == "completed" and seen_turn_ids != expected_ids:
                    errors.append("completed execution must contain every public request exactly once")
            except (OSError, UnicodeError, json.JSONDecodeError) as exc:
                errors.append(f"cannot read public requests: {exc}")

        deliverable_ids = set()
        for turn_index, audit in enumerate(turn_audits):
            if not isinstance(audit, dict):
                errors.append(f"turn_audits[{turn_index}] must be an object")
                continue
            deliverables = audit.get("deliverables")
            if not isinstance(deliverables, list) or not deliverables:
                errors.append(f"turn_audits[{turn_index}].deliverables must be a non-empty array")
                continue
            for deliverable_index, deliverable in enumerate(deliverables):
                label = f"turn_audits[{turn_index}].deliverables[{deliverable_index}]"
                if not isinstance(deliverable, dict):
                    errors.append(f"{label} must be an object")
                    continue
                for field in ("deliverable_id", "action", "source_object", "source_version", "source_path", "purpose", "authorized_scope", "main_output_ref", "rhetorical_moves"):
                    if field not in deliverable:
                        errors.append(f"{label}: missing field {field}")
                deliverable_id = deliverable.get("deliverable_id")
                if not nonempty(deliverable_id):
                    errors.append(f"{label}: deliverable_id must be non-empty")
                elif deliverable_id in deliverable_ids:
                    errors.append(f"{label}: duplicate deliverable_id {deliverable_id}")
                else:
                    deliverable_ids.add(deliverable_id)
                action = deliverable.get("action")
                if action not in ACTIONS:
                    errors.append(f"{label}: invalid action")
                if not nonempty(deliverable.get("purpose")) or not nonempty(deliverable.get("authorized_scope")) or not nonempty(deliverable.get("main_output_ref")):
                    errors.append(f"{label}: purpose, authorized_scope and main_output_ref must be non-empty")
                source_path_value = deliverable.get("source_path")
                source_path = declared.get(source_path_value)
                if source_path_value is not None and source_path is None:
                    errors.append(f"{label}: source_path is not a declared material")
                groups = deliverable.get("rhetorical_moves")
                if not isinstance(groups, list):
                    errors.append(f"{label}: rhetorical_moves must be an array")
                    groups = []
                if action in {"quote", "faithful_translation", "edit", "draft"} and not groups:
                    errors.append(f"{label}: {action} requires at least one rhetorical-move group")
                if not groups and not nonempty(deliverable.get("no_moves_reason")):
                    errors.append(f"{label}: empty rhetorical_moves requires no_moves_reason")
                group_ids = set()
                for group_index, group in enumerate(groups):
                    group_label = f"{label}.rhetorical_moves[{group_index}]"
                    if not isinstance(group, dict):
                        errors.append(f"{group_label} must be an object")
                        continue
                    required = ("group_id", "original_text", "revised_text", "move_before", "move_after", "strategy", "strategy_reason", "evidence_refs", "corpus_basis")
                    for field in required:
                        if field not in group:
                            errors.append(f"{group_label}: missing field {field}")
                    group_id = group.get("group_id")
                    if not nonempty(group_id) or group_id in group_ids:
                        errors.append(f"{group_label}: group_id must be non-empty and unique within deliverable")
                    group_ids.add(group_id)
                    original = group.get("original_text")
                    revised = group.get("revised_text")
                    if not isinstance(original, str) or not isinstance(revised, str):
                        errors.append(f"{group_label}: original_text and revised_text must be strings")
                        continue
                    if action in {"quote", "faithful_translation", "edit"} and not original:
                        errors.append(f"{group_label}: {action} requires non-empty original_text")
                    for field in ("move_before", "move_after", "strategy_reason"):
                        if not nonempty(group.get(field)):
                            errors.append(f"{group_label}: {field} must be non-empty")
                    strategy = group.get("strategy")
                    if strategy not in STRATEGIES:
                        errors.append(f"{group_label}: invalid strategy")
                    if strategy == "preserve" and revised != original:
                        errors.append(f"{group_label}: preserve requires revised_text == original_text")
                    if action == "quote" and strategy != "preserve":
                        errors.append(f"{group_label}: quote groups must use preserve")
                    if action == "faithful_translation" and strategy not in {"faithful_translate", "preserve"}:
                        errors.append(f"{group_label}: faithful translation cannot use an editing strategy")
                    if original != revised and not nonempty(group.get("change_reason")) and strategy != "faithful_translate":
                        errors.append(f"{group_label}: changed text requires change_reason")
                    refs = group.get("evidence_refs")
                    if not isinstance(refs, list):
                        errors.append(f"{group_label}: evidence_refs must be an array")
                        refs = []
                    if strategy in {"remove_unsupported_hedge", "restore_supported_limitation"} and not refs:
                        errors.append(f"{group_label}: {strategy} requires evidence_refs")
                    group_corpus = group.get("corpus_basis")
                    if not isinstance(group_corpus, dict):
                        errors.append(f"{group_label}: corpus_basis must be an object")
                    else:
                        group_status = group_corpus.get("status")
                        if group_status not in CORPUS_STATUSES:
                            errors.append(f"{group_label}: invalid corpus status")
                        elif global_corpus_status in CORPUS_RANK and CORPUS_RANK[group_status] > CORPUS_RANK[global_corpus_status]:
                            errors.append(f"{group_label}: group corpus claim exceeds global corpus_audit")
                        if not isinstance(group_corpus.get("references"), list):
                            errors.append(f"{group_label}: corpus references must be an array")
                        if group_status == "not_provided" and group_corpus.get("references") != []:
                            errors.append(f"{group_label}: not_provided corpus cannot list references")
                        if not nonempty(group_corpus.get("claim")):
                            errors.append(f"{group_label}: corpus claim/limitation must be non-empty")
                    if original and source_path_value is not None:
                        if source_path is None or not source_path.is_file():
                            errors.append(f"{group_label}: cannot verify original_text against unavailable source")
                        else:
                            try:
                                if not source_contains(source_path, original):
                                    errors.append(f"{group_label}: original_text is not verbatim in {source_path_value}")
                            except (OSError, UnicodeError) as exc:
                                errors.append(f"{group_label}: cannot read source: {exc}")
                    elif original and source_path_value is None:
                        errors.append(f"{group_label}: source_path is required when original_text is non-empty")

    for error in errors:
        print(f"ERROR: {error}", file=sys.stderr)
    if errors:
        print(f"FAILED: {len(errors)} public audit error(s)", file=sys.stderr)
        return 1
    print("PASS: outer structure, declared materials and auditable text relations; semantic routing, fidelity, move labels and scope still require review")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
