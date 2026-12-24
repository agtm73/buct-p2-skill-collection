#!/usr/bin/env python3
"""Check terminology structure and available public inputs; never judges scholarly validity."""
from __future__ import annotations

import argparse
import json
import math
import sys
from pathlib import Path

FILE_NAMES = ("terms.json", "pending.json", "sources.json", "evidence.json", "changes.json")
WRAPPERS = {
    "terms.json": "terms", "pending.json": "terms", "sources.json": "sources",
    "evidence.json": "evidence", "changes.json": "changes",
}
OFFICIAL_REQUIRED = {
    "terms.json": ("term_id", "zh", "en", "subfield", "definition", "usage_boundary", "aliases", "evidence_ids", "status", "status_reason"),
    "pending.json": ("term_id", "zh", "en", "subfield", "definition", "usage_boundary", "aliases", "evidence_ids", "status", "status_reason"),
    "sources.json": ("source_id", "work_id", "language", "read_status", "actual_reading_scope", "excerpts"),
    "evidence.json": ("evidence_id", "term_id", "source_id", "excerpt_id", "quote", "locator", "support_type", "concept_note"),
    "changes.json": ("change_id", "target_id", "change_type", "before", "after", "reason", "evidence_ids", "status", "actor"),
}
LEGACY_REQUIRED = {
    "terms.json": ("term_id", "zh", "en", "subfield", "definition", "usage_boundary", "aliases", "evidence_ids", "collection_status", "review_status", "origin_status"),
    "pending.json": ("pending_id", "zh", "en", "reason", "missing_evidence", "source_ids", "evidence_ids", "next_action", "status"),
    "sources.json": ("source_id", "literature_id", "read_status", "actual_reading_scope", "concept_status"),
    "evidence.json": ("evidence_id", "source_id", "related_ids", "quote", "locator", "reading_scope", "language", "supports"),
    "changes.json": ("change_id", "target_id", "change_type", "before", "after", "reason", "evidence_ids", "status"),
}
LEGACY_RUN_REQUIRED = ("case_id", "run_status", "input_path", "executed_at", "network", "tools", "actual_steps", "unfinished")
OFFICIAL_RUN_REQUIRED = ("case_id", "run_status", "input_path", "model", "tools", "mode", "network", "started_at", "ended_at", "human_revision", "actual_steps", "unfinished", "known_limitations", "material_audit")
INPUT_MATERIAL_FIELDS = ("source_index", "existing_library", "evidence_file", "change_requests", "instructions", "output_requirements")


def load_json(path: Path):
    with path.open("r", encoding="utf-8") as handle:
        return json.load(handle)


def nonempty(value) -> bool:
    return isinstance(value, str) and bool(value.strip())


def is_number(value) -> bool:
    return isinstance(value, (int, float)) and not isinstance(value, bool) and math.isfinite(value)


def safe_material_path(input_path: Path, relative: str) -> Path:
    """Resolve declared paths while keeping access inside the public resources tree."""
    resources = input_path.resolve().parents[2]
    target = (input_path.parent / relative).resolve()
    try:
        target.relative_to(resources)
    except ValueError as exc:
        raise ValueError(f"declared path escapes resources tree: {relative}") from exc
    return target


def request_ids(value) -> list[str]:
    if isinstance(value, dict):
        for key in ("requests", "change_requests", "items"):
            if isinstance(value.get(key), list):
                value = value[key]
                break
    ids = []
    if isinstance(value, list):
        for index, item in enumerate(value):
            if isinstance(item, dict):
                item_id = item.get("request_id", item.get("id", item.get("change_id")))
                if nonempty(item_id):
                    ids.append(item_id)
                else:
                    ids.append(str(index + 1))
    return ids


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("case", type=Path, help="case directory or work result.json")
    parser.add_argument("--input", dest="input_json", type=Path, help="public input.json for material and request checks")
    args = parser.parse_args()
    case_path = args.case.resolve()
    errors: list[str] = []
    warnings: list[str] = []
    data: dict[str, object] = {}
    formats: dict[str, str] = {}
    envelope = None

    if case_path.is_file():
        try:
            envelope = load_json(case_path)
        except (OSError, UnicodeError, json.JSONDecodeError) as exc:
            print(f"ERROR: cannot read result JSON: {exc}", file=sys.stderr)
            return 2
        if not isinstance(envelope, dict) or not isinstance(envelope.get("artifacts"), dict):
            print("ERROR: result.json must contain an artifacts object", file=sys.stderr)
            return 2
        for field in ("case_id", "status", "input_path"):
            if not nonempty(envelope.get(field)):
                errors.append(f"result.json: {field} must be a non-empty string")
        for name in FILE_NAMES + ("run-log.json", "summary.md"):
            if name not in envelope["artifacts"]:
                errors.append(f"result.json artifacts: missing {name}")
            else:
                data[name] = envelope["artifacts"][name]
        root = case_path.parent
    elif case_path.is_dir():
        root = case_path
        for name in FILE_NAMES + ("run-log.json",):
            path = root / name
            if not path.is_file():
                errors.append(f"missing file: {name}")
                continue
            try:
                data[name] = load_json(path)
            except (OSError, UnicodeError, json.JSONDecodeError) as exc:
                errors.append(f"cannot read {name}: {exc}")
        summary_path = root / "summary.md"
        if not summary_path.is_file():
            errors.append("missing file: summary.md")
        else:
            try:
                data["summary.md"] = summary_path.read_text(encoding="utf-8")
            except (OSError, UnicodeError) as exc:
                errors.append(f"cannot read summary.md: {exc}")
    else:
        print(f"ERROR: not a case directory or result.json: {case_path}", file=sys.stderr)
        return 2

    lists: dict[str, list] = {}
    for name in FILE_NAMES:
        value = data.get(name)
        if value is None:
            lists[name] = []
            continue
        wrapper = WRAPPERS[name]
        if isinstance(value, dict):
            formats[name] = "official"
            if wrapper not in value or not isinstance(value.get(wrapper), list):
                errors.append(f"{name}: top-level {wrapper} must be an array")
                lists[name] = []
                continue
            if name == "terms.json" and not nonempty(value.get("library_version")):
                errors.append("terms.json: library_version must be a non-empty string")
            lists[name] = value[wrapper]
        elif isinstance(value, list):
            formats[name] = "legacy"
            warnings.append(f"{name}: deprecated v1 top-level array; use official object wrapper")
            lists[name] = value
        else:
            errors.append(f"{name}: top level must be an object (official) or array (legacy)")
            lists[name] = []

        seen = set()
        required = OFFICIAL_REQUIRED[name] if formats.get(name) == "official" else LEGACY_REQUIRED[name]
        id_field = ("pending_id" if name == "pending.json" and formats.get(name) == "legacy" else
                    "term_id" if name in ("terms.json", "pending.json") else
                    "source_id" if name == "sources.json" else
                    "evidence_id" if name == "evidence.json" else "change_id")
        for index, item in enumerate(lists[name]):
            label = f"{name}[{index}]"
            if not isinstance(item, dict):
                errors.append(f"{label}: must be an object")
                continue
            for field in required:
                if field not in item:
                    errors.append(f"{label}: missing field {field}")
            item_id = item.get(id_field)
            if not nonempty(item_id):
                errors.append(f"{label}: {id_field} must be a non-empty string")
            elif item_id in seen:
                errors.append(f"{label}: duplicate {id_field} {item_id}")
            else:
                seen.add(item_id)

    terms = lists["terms.json"]
    pending = lists["pending.json"]
    sources = lists["sources.json"]
    evidence = lists["evidence.json"]
    changes = lists["changes.json"]
    term_ids = {x.get("term_id") for x in terms if isinstance(x, dict) and nonempty(x.get("term_id"))}
    pending_ids = {x.get("term_id" if formats.get("pending.json") == "official" else "pending_id") for x in pending if isinstance(x, dict)}
    pending_ids.discard(None)
    all_target_ids = term_ids | pending_ids
    evidence_ids = {x.get("evidence_id") for x in evidence if isinstance(x, dict) and nonempty(x.get("evidence_id"))}
    source_by_id = {x.get("source_id"): x for x in sources if isinstance(x, dict) and nonempty(x.get("source_id"))}
    target_by_id = {x.get("term_id"): x for x in terms + pending if isinstance(x, dict) and nonempty(x.get("term_id"))} if formats.get("pending.json") == "official" else {x.get("term_id"): x for x in terms if isinstance(x, dict) and nonempty(x.get("term_id"))}

    for index, term in enumerate(terms):
        if not isinstance(term, dict):
            continue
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
        if formats.get("terms.json") == "official":
            if term.get("status") != "collected":
                errors.append(f"terms.json[{index}]: status must be 'collected'")
            if not nonempty(term.get("status_reason")):
                errors.append(f"terms.json[{index}]: status_reason must explain the collection decision")
            audit = term.get("concept_audit")
            if not isinstance(audit, dict):
                errors.append(f"terms.json[{index}]: collected term requires concept_audit")
            else:
                direction = audit.get("direction")
                if not isinstance(direction, dict):
                    errors.append(f"terms.json[{index}]: concept_audit.direction must be an object")
                else:
                    for field in ("zh_to_en", "en_to_zh"):
                        if not nonempty(direction.get(field)):
                            errors.append(f"terms.json[{index}]: direction.{field} must be non-empty")
                    if direction.get("same_referent") is not True:
                        errors.append(f"terms.json[{index}]: direction.same_referent must be true")
                mapping_refs = audit.get("mapping_evidence_ids")
                if not isinstance(mapping_refs, list) or not mapping_refs:
                    errors.append(f"terms.json[{index}]: mapping_evidence_ids must be non-empty")
                elif isinstance(refs, list) and not set(mapping_refs).issubset(set(refs)):
                    errors.append(f"terms.json[{index}]: mapping_evidence_ids must be a subset of evidence_ids")
                boundary = audit.get("boundary")
                if not isinstance(boundary, dict):
                    errors.append(f"terms.json[{index}]: concept_audit.boundary must be an object")
                else:
                    kind = boundary.get("kind")
                    if kind not in {"numeric", "categorical"}:
                        errors.append(f"terms.json[{index}]: collected boundary.kind must be numeric or categorical")
                    if not nonempty(boundary.get("quantity")):
                        errors.append(f"terms.json[{index}]: boundary.quantity must be non-empty")
                    boundary_refs = boundary.get("source_evidence_ids")
                    if not isinstance(boundary_refs, list) or not boundary_refs:
                        errors.append(f"terms.json[{index}]: boundary.source_evidence_ids must be non-empty")
                    elif isinstance(refs, list) and not set(boundary_refs).issubset(set(refs)):
                        errors.append(f"terms.json[{index}]: boundary.source_evidence_ids must be a subset of evidence_ids")
                    if kind == "numeric":
                        if not nonempty(boundary.get("unit")):
                            errors.append(f"terms.json[{index}]: numeric boundary.unit must be non-empty")
                        lower, upper = boundary.get("lower"), boundary.get("upper")
                        if lower is not None and not is_number(lower):
                            errors.append(f"terms.json[{index}]: boundary.lower must be finite numeric or null")
                        if upper is not None and not is_number(upper):
                            errors.append(f"terms.json[{index}]: boundary.upper must be finite numeric or null")
                        if lower is None and upper is None:
                            errors.append(f"terms.json[{index}]: numeric boundary needs at least one endpoint")
                        if is_number(lower) and is_number(upper) and lower > upper:
                            errors.append(f"terms.json[{index}]: boundary.lower cannot exceed upper")
                        for field in ("lower_inclusive", "upper_inclusive"):
                            if boundary.get(field) is not None and not isinstance(boundary.get(field), bool):
                                errors.append(f"terms.json[{index}]: {field} must be boolean or null")
                    elif kind == "categorical":
                        if not isinstance(boundary.get("categories"), list) or not boundary.get("categories"):
                            errors.append(f"terms.json[{index}]: categorical boundary.categories must be non-empty")
                    normalization = boundary.get("normalization")
                    if normalization is not None:
                        if not isinstance(normalization, dict) or any(not nonempty(normalization.get(field)) for field in ("original_text", "original_unit", "conversion_formula", "normalized_unit")):
                            errors.append(f"terms.json[{index}]: normalization requires original text/unit, formula and normalized unit")
        else:
            if term.get("collection_status") != "collected":
                errors.append(f"terms.json[{index}]: collection_status must be 'collected'")
            if term.get("origin_status") not in {"existing", "supplemented", "new"}:
                errors.append(f"terms.json[{index}]: invalid origin_status")

    for index, item in enumerate(pending):
        if not isinstance(item, dict):
            continue
        if formats.get("pending.json") == "official":
            if item.get("status") != "pending":
                errors.append(f"pending.json[{index}]: status must be 'pending'")
            if not nonempty(item.get("status_reason")):
                errors.append(f"pending.json[{index}]: status_reason must be non-empty")
            if not isinstance(item.get("evidence_ids"), list) or not set(item.get("evidence_ids", [])).issubset(evidence_ids):
                errors.append(f"pending.json[{index}]: evidence_ids must be an array of known IDs")
            if not isinstance(item.get("aliases"), list):
                errors.append(f"pending.json[{index}]: aliases must be an array")

    normalized = {}
    for term in terms:
        if isinstance(term, dict) and nonempty(term.get("zh")) and nonempty(term.get("en")):
            key = (term["zh"].strip().casefold(), term["en"].strip().casefold())
            if key in normalized:
                warnings.append(f"possible duplicate expressions: {normalized[key]} and {term.get('term_id')}; require an explicit merge rationale")
            normalized[key] = term.get("term_id")

    excerpts = {}
    for index, source in enumerate(sources):
        if not isinstance(source, dict):
            continue
        if source.get("read_status") not in {"read", "unread", "missing", "access_failed"}:
            errors.append(f"sources.json[{index}]: invalid read_status")
        if formats.get("sources.json") == "official":
            values = source.get("excerpts")
            if not isinstance(values, list):
                errors.append(f"sources.json[{index}]: excerpts must be an array")
                values = []
            if source.get("read_status") != "read" and values:
                errors.append(f"sources.json[{index}]: non-read source cannot contain excerpts")
            local_ids = set()
            for excerpt in values:
                if not isinstance(excerpt, dict) or any(field not in excerpt for field in ("excerpt_id", "quote", "locator")):
                    errors.append(f"sources.json[{index}]: every excerpt needs excerpt_id, quote and locator")
                    continue
                excerpt_id = excerpt.get("excerpt_id")
                if not nonempty(excerpt_id) or excerpt_id in local_ids:
                    errors.append(f"sources.json[{index}]: excerpt_id must be non-empty and unique within source")
                local_ids.add(excerpt_id)
                excerpts[(source.get("source_id"), excerpt_id)] = excerpt
        elif source.get("concept_status") not in {"corresponding", "concept_mismatch", "undetermined"}:
            errors.append(f"sources.json[{index}]: invalid concept_status")

    for index, item in enumerate(evidence):
        if not isinstance(item, dict):
            continue
        for field in ("quote", "locator"):
            if not nonempty(item.get(field)):
                errors.append(f"evidence.json[{index}]: {field} must be a non-empty string")
        source = source_by_id.get(item.get("source_id"))
        if source is None:
            errors.append(f"evidence.json[{index}]: unknown source_id {item.get('source_id')}")
        elif source.get("read_status") != "read":
            errors.append(f"evidence.json[{index}]: evidence attached to non-read source {item.get('source_id')}")
        if formats.get("evidence.json") == "official":
            if item.get("support_type") not in {"term_usage", "definition", "bilingual_mapping"}:
                errors.append(f"evidence.json[{index}]: invalid support_type")
            if not nonempty(item.get("concept_note")):
                errors.append(f"evidence.json[{index}]: concept_note must be non-empty")
            target_id = item.get("term_id")
            if target_id not in all_target_ids:
                errors.append(f"evidence.json[{index}]: unknown term_id {target_id}")
            else:
                target = target_by_id.get(target_id)
                if target is not None and item.get("evidence_id") not in target.get("evidence_ids", []):
                    errors.append(f"evidence.json[{index}]: target {target_id} does not reciprocally list this evidence_id")
            excerpt = excerpts.get((item.get("source_id"), item.get("excerpt_id")))
            if excerpt is None:
                errors.append(f"evidence.json[{index}]: unknown source/excerpt_id pair")
            elif item.get("quote") != excerpt.get("quote") or item.get("locator") != excerpt.get("locator"):
                errors.append(f"evidence.json[{index}]: quote/locator differ from the cited source excerpt")
        else:
            if not nonempty(item.get("reading_scope")) or not nonempty(item.get("language")) or not nonempty(item.get("supports")):
                errors.append(f"evidence.json[{index}]: reading_scope, language and supports must be non-empty")
            related = item.get("related_ids")
            if not isinstance(related, list) or not related:
                errors.append(f"evidence.json[{index}]: related_ids must be non-empty")
            elif not set(related).issubset(all_target_ids):
                errors.append(f"evidence.json[{index}]: unknown related_ids {sorted(set(related) - all_target_ids)}")

    for index, term in enumerate(terms):
        if isinstance(term, dict) and formats.get("evidence.json") == "official":
            related = [x for x in evidence if isinstance(x, dict) and x.get("term_id") == term.get("term_id")]
            support_types = {x.get("support_type") for x in related}
            missing = {"term_usage", "definition", "bilingual_mapping"} - support_types
            if missing:
                errors.append(f"terms.json[{index}]: missing support_type coverage {sorted(missing)}")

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
        if formats.get("changes.json") == "official":
            if item.get("actor") not in {"agent", "human"}:
                errors.append(f"changes.json[{index}]: actor must be agent or human")
            if item.get("change_type") == "modify":
                if not nonempty(item.get("field")):
                    errors.append(f"changes.json[{index}]: modify requires field")
                if item.get("status") == "applied" and item.get("before") == item.get("after"):
                    errors.append(f"changes.json[{index}]: applied modify must have different before/after values")

    run = data.get("run-log.json")
    run_is_official = False
    if isinstance(run, dict):
        run_is_official = "material_audit" in run or "started_at" in run
        required = OFFICIAL_RUN_REQUIRED if run_is_official else LEGACY_RUN_REQUIRED
        for field in required:
            if field not in run:
                errors.append(f"run-log.json: missing field {field}")
        if run.get("run_status") not in {"completed", "partial", "not_run", "failed"}:
            errors.append("run-log.json: invalid run_status")
        if run.get("run_status") == "not_run" and (terms or evidence or changes):
            errors.append("run-log.json: not_run cannot contain terms, evidence or changes")
        if run.get("run_status") == "completed" and run.get("unfinished") not in ([], "", None):
            warnings.append("run-log.json: completed run still lists unfinished work")
        if run_is_official and not isinstance(run.get("material_audit"), list):
            errors.append("run-log.json: material_audit must be an array")
    elif run is not None:
        errors.append("run-log.json: top level must be an object")
    if not nonempty(data.get("summary.md")):
        errors.append("summary.md: must be non-empty UTF-8 Markdown")

    input_path = args.input_json.resolve() if args.input_json else None
    public_input = None
    if input_path:
        try:
            public_input = load_json(input_path)
        except (OSError, UnicodeError, json.JSONDecodeError) as exc:
            errors.append(f"cannot read --input: {exc}")
        if not isinstance(public_input, dict):
            errors.append("--input must contain an object")
            public_input = None
    if public_input is not None:
        case_id = public_input.get("case_id")
        if envelope is not None and envelope.get("case_id") != case_id:
            errors.append("result.json case_id does not match --input")
        if isinstance(run, dict):
            if run.get("case_id") != case_id:
                errors.append("run-log.json case_id does not match --input")
            if run_is_official and run.get("mode") != public_input.get("mode"):
                errors.append("run-log.json mode does not match --input")
        if envelope is not None and isinstance(run, dict) and envelope.get("status") != run.get("run_status"):
            errors.append("result.json status must match run-log run_status")

        declared = {}
        for field in INPUT_MATERIAL_FIELDS:
            relative = public_input.get(field)
            if nonempty(relative):
                try:
                    declared[relative] = safe_material_path(input_path, relative)
                except ValueError as exc:
                    errors.append(str(exc))
        audits = run.get("material_audit", []) if isinstance(run, dict) else []
        audit_by_path = {x.get("path"): x for x in audits if isinstance(x, dict) and nonempty(x.get("path"))} if isinstance(audits, list) else {}
        missing_required = []
        for relative, target in declared.items():
            audit = audit_by_path.get(relative)
            if audit is None:
                errors.append(f"run-log.json material_audit missing declared path: {relative}")
                continue
            exists = target.is_file()
            status = audit.get("read_status")
            if not exists:
                missing_required.append(relative)
                if status != "missing":
                    errors.append(f"material_audit {relative}: absent file must be status missing")
            elif status == "missing":
                errors.append(f"material_audit {relative}: file exists but is marked missing")
            elif status not in {"read", "unread", "access_failed"}:
                errors.append(f"material_audit {relative}: invalid read_status for existing file")
            if status == "unread" or status == "access_failed":
                missing_required.append(relative)
        for relative in set(audit_by_path) - set(declared):
            errors.append(f"material_audit contains undeclared path: {relative}")
        if isinstance(run, dict) and run.get("run_status") == "completed" and missing_required:
            errors.append(f"completed run has unavailable/unread required materials: {sorted(missing_required)}")

        source_index_rel = public_input.get("source_index")
        if nonempty(source_index_rel) and source_index_rel in declared and declared[source_index_rel].is_file() and formats.get("sources.json") == "official":
            try:
                index_value = load_json(declared[source_index_rel])
                index_sources = index_value.get("sources", []) if isinstance(index_value, dict) else index_value
                index_by_id = {x.get("source_id"): x for x in index_sources if isinstance(x, dict) and nonempty(x.get("source_id"))} if isinstance(index_sources, list) else {}
                for source in sources:
                    if not isinstance(source, dict):
                        continue
                    original = index_by_id.get(source.get("source_id"))
                    if original is None:
                        errors.append(f"sources.json: source_id absent from public source index: {source.get('source_id')}")
                        continue
                    original_excerpts = {x.get("excerpt_id"): x for x in original.get("excerpts", []) if isinstance(x, dict)}
                    for excerpt in source.get("excerpts", []):
                        if not isinstance(excerpt, dict):
                            continue
                        old = original_excerpts.get(excerpt.get("excerpt_id"))
                        if old is None or excerpt.get("quote") != old.get("quote") or excerpt.get("locator") != old.get("locator"):
                            errors.append(f"sources.json: excerpt is not verbatim in public source index: {source.get('source_id')}/{excerpt.get('excerpt_id')}")
            except (OSError, UnicodeError, json.JSONDecodeError) as exc:
                errors.append(f"cannot verify public source index: {exc}")

        if public_input.get("mode") == "maintain" and nonempty(public_input.get("change_requests")):
            request_path = declared.get(public_input["change_requests"])
            if request_path and request_path.is_file():
                try:
                    expected = set(request_ids(load_json(request_path)))
                    actual = {x.get("request_id") for x in changes if isinstance(x, dict) and nonempty(x.get("request_id"))}
                    if expected - actual:
                        errors.append(f"changes.json: unaddressed change request IDs {sorted(expected - actual)}")
                except (OSError, UnicodeError, json.JSONDecodeError) as exc:
                    errors.append(f"cannot read public change requests: {exc}")

        old_library_rel = public_input.get("existing_library")
        if nonempty(old_library_rel) and old_library_rel in declared and declared[old_library_rel].is_file() and formats.get("changes.json") == "official":
            try:
                old_value = load_json(declared[old_library_rel])
                old_terms = old_value.get("terms", []) if isinstance(old_value, dict) else old_value
                old_by_id = {x.get("term_id"): x for x in old_terms if isinstance(x, dict) and nonempty(x.get("term_id"))} if isinstance(old_terms, list) else {}
                for change in changes:
                    if not isinstance(change, dict) or change.get("change_type") != "modify" or change.get("status") != "applied":
                        continue
                    target_id, field = change.get("target_id"), change.get("field")
                    old = old_by_id.get(target_id)
                    if old is not None and field in old and change.get("before") != old.get(field):
                        errors.append(f"changes.json {change.get('change_id')}: before differs from old table {target_id}.{field}")
                    current = target_by_id.get(target_id)
                    if current is not None and field in current and change.get("after") != current.get(field):
                        errors.append(f"changes.json {change.get('change_id')}: after differs from new table {target_id}.{field}")
            except (OSError, UnicodeError, json.JSONDecodeError) as exc:
                errors.append(f"cannot verify old library before/after values: {exc}")

    for message in warnings:
        print(f"WARNING: {message}")
    for message in errors:
        print(f"ERROR: {message}", file=sys.stderr)
    if errors:
        print(f"FAILED: {len(errors)} error(s), {len(warnings)} warning(s)", file=sys.stderr)
        return 1
    print(f"PASS: structural and available-material checks only; {len(warnings)} warning(s); scholarly verification not assessed")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
