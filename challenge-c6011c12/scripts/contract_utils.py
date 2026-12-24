#!/usr/bin/env python3
"""Stdlib helpers for runtime contract and artifact checks, not visual QA."""
from pathlib import Path
import hashlib
import json
import re

TYPE_CHECKS = {
    "object": lambda v: isinstance(v, dict),
    "array": lambda v: isinstance(v, list),
    "string": lambda v: isinstance(v, str),
    "boolean": lambda v: isinstance(v, bool),
    "number": lambda v: isinstance(v, (int, float)) and not isinstance(v, bool),
    "integer": lambda v: isinstance(v, int) and not isinstance(v, bool),
    "null": lambda v: v is None,
}

def read_json(path):
    return json.loads(Path(path).read_text(encoding="utf-8"))

def sha256(path):
    digest = hashlib.sha256()
    with Path(path).open("rb") as handle:
        for block in iter(lambda: handle.read(1024 * 1024), b""):
            digest.update(block)
    return digest.hexdigest()

def get_path(data, dotted):
    value = data
    for part in dotted.split("."):
        if not isinstance(value, dict) or part not in value:
            return False, None
        value = value[part]
    return True, value

def _requirements(schema, prefix=""):
    """Yield (dotted path, schema) from common JSON-Schema/field-list forms."""
    if not isinstance(schema, dict):
        return
    properties = schema.get("properties")
    required = schema.get("required", [])
    if isinstance(required, list) and not isinstance(properties, dict):
        field_specs = schema.get("fields") if isinstance(schema.get("fields"), dict) else {}
        for name in required:
            if isinstance(name, str):
                child = field_specs.get(name, {})
                path = f"{prefix}.{name}" if prefix else name
                yield path, child if isinstance(child, dict) else {}
    if isinstance(properties, dict) and isinstance(required, list):
        for name in required:
            if isinstance(name, str):
                child = properties.get(name, {})
                path = f"{prefix}.{name}" if prefix else name
                yield path, child if isinstance(child, dict) else {}
        for name, child in properties.items():
            if isinstance(child, dict) and child.get("type") == "object":
                yield from _requirements(child, f"{prefix}.{name}" if prefix else name)
    fields = schema.get("fields")
    if isinstance(fields, dict):
        for name, child in fields.items():
            if isinstance(child, dict) and child.get("required") is True:
                path = f"{prefix}.{name}" if prefix else str(name)
                yield path, child
    elif isinstance(fields, list):
        for child in fields:
            if isinstance(child, dict) and child.get("required") is True:
                name = child.get("path") or child.get("name") or child.get("key")
                if isinstance(name, str):
                    yield name, child
    for key in ("required_fields", "requiredFields"):
        entries = schema.get(key)
        if isinstance(entries, list):
            for entry in entries:
                if isinstance(entry, str):
                    yield entry, {}
                elif isinstance(entry, dict) and isinstance(entry.get("path") or entry.get("name"), str):
                    yield entry.get("path") or entry.get("name"), entry
    # Organizer-local contracts often map result fields directly to
    # {"type": "path", "required": true, "value": ...} specifications.
    reserved = {"type", "properties", "required", "fields", "required_fields", "requiredFields", "result", "result_json", "resultJson", "$schema", "$defs", "definitions", "items", "additionalProperties", "title", "description"}
    for name, child in schema.items():
        if name in reserved or not isinstance(child, dict):
            continue
        if child.get("required") is True and isinstance(child.get("type"), str):
            path = f"{prefix}.{name}" if prefix else str(name)
            yield path, child
    # Some contracts wrap the result schema without using JSON-Schema properties.
    for key in ("result", "result_json", "resultJson"):
        child = schema.get(key)
        if isinstance(child, dict) and child is not schema:
            yield from _requirements(child, prefix)

def validate_contract(case, result, extra_required=()):
    errors, checked = [], set()
    contract = case.get("output_contract", case.get("outputContract"))
    if contract is None:
        return ["case.json lacks output_contract/outputContract"], checked
    requirements = list(_requirements(contract)) if isinstance(contract, dict) else []
    requirements.extend((name, {}) for name in extra_required)
    if not requirements:
        errors.append("no machine-readable required fields; repeat every mandatory result field with --required")
    for path, schema in requirements:
        if path in checked:
            continue
        checked.add(path)
        exists, value = get_path(result, path)
        if not exists:
            errors.append(f"result.json missing required field: {path}")
            continue
        expected = schema.get("type")
        if isinstance(expected, list):
            if not any(TYPE_CHECKS.get(kind, lambda _: True)(value) for kind in expected):
                errors.append(f"{path}: expected one of {expected}")
        elif expected in TYPE_CHECKS and not TYPE_CHECKS[expected](value):
            errors.append(f"{path}: expected {expected}")
        if "enum" in schema and value not in schema["enum"]:
            errors.append(f"{path}: value not in enum")
        if isinstance(value, str) and schema.get("minLength", 0) > len(value):
            errors.append(f"{path}: shorter than minLength")
        if isinstance(value, list) and schema.get("minItems", 0) > len(value):
            errors.append(f"{path}: fewer than minItems")
        if isinstance(value, str) and schema.get("pattern") and not re.search(schema["pattern"], value):
            errors.append(f"{path}: does not match pattern")
    case_id = case.get("case_id", case.get("id"))
    if case_id is not None and result.get("case_id") != case_id:
        errors.append("result.case_id does not equal case case_id/id")
    elif "case_id" not in result:
        errors.append("result.json missing case_id")
    return errors, checked

def validate_artifacts(output_dir, artifacts):
    errors = []
    root = Path(output_dir).resolve()
    for item in artifacts:
        candidate = (root / item).resolve() if not Path(item).is_absolute() else Path(item).resolve()
        try:
            candidate.relative_to(root)
        except ValueError:
            errors.append(f"artifact escapes output directory: {item}")
            continue
        if not candidate.is_file() or candidate.stat().st_size == 0:
            errors.append(f"missing or empty artifact: {item}")
            continue
        suffix = candidate.suffix.lower()
        data = candidate.read_bytes()
        if suffix == ".png" and not data.startswith(b"\x89PNG\r\n\x1a\n"):
            errors.append(f"not a PNG: {item}")
        elif suffix in (".jpg", ".jpeg") and not (data.startswith(b"\xff\xd8") and data.endswith(b"\xff\xd9")):
            errors.append(f"not a complete JPEG: {item}")
        elif suffix == ".svg" and b"<svg" not in data[:8192]:
            errors.append(f"not an SVG document: {item}")
        elif suffix == ".pdf" and not data.startswith(b"%PDF-"):
            errors.append(f"not a PDF: {item}")
    return errors

def validate_evidence(review, structure_only=False, output_dir=None, artifacts=()):
    if structure_only:
        return []
    errors = []
    if not isinstance(review, dict):
        return ["review file must contain a JSON object"]
    render = review.get("render_review")
    if not isinstance(render, dict) or render.get("status") != "pass":
        errors.append("render_review.status must be pass only after opening the actual rendered outputs")
    reviews = render.get("artifact_reviews", []) if isinstance(render, dict) else []
    if not isinstance(reviews, list) or not reviews:
        errors.append("render_review.artifact_reviews must list every visually opened output")
    for index, item in enumerate(reviews if isinstance(reviews, list) else []):
        if not isinstance(item, dict) or not item.get("path") or item.get("viewed_at_native_size") is not True:
            errors.append(f"artifact_reviews[{index}] needs path and viewed_at_native_size=true")
        if not isinstance(item, dict) or not isinstance(item.get("checks"), dict) or any(v != "pass" for v in item.get("checks", {}).values()):
            errors.append(f"artifact_reviews[{index}].checks must record explicit pass results")
    calls = review.get("tool_trace")
    successful = [c for c in calls if isinstance(c, dict) and c.get("status") == "succeeded"] if isinstance(calls, list) else []
    if not successful:
        errors.append("tool_trace needs at least one actually succeeded image generation/edit call")
    for index, call in enumerate(calls if isinstance(calls, list) else []):
        if not isinstance(call, dict) or not call.get("tool_name") or call.get("operation") not in ("generate", "edit"):
            errors.append(f"tool_trace[{index}] needs actual tool_name and generate/edit operation")
    if output_dir is not None:
        root = Path(output_dir).resolve()
        def normalized(value):
            path = Path(str(value))
            return str((path if path.is_absolute() else root / path).resolve())
        reviewed = {normalized(item.get("path")) for item in reviews if isinstance(item, dict) and item.get("path")}
        visual_suffixes = {".png", ".jpg", ".jpeg", ".svg", ".webp", ".pdf"}
        for artifact in artifacts:
            if Path(str(artifact)).suffix.lower() in visual_suffixes and normalized(artifact) not in reviewed:
                errors.append(f"visual artifact lacks a corresponding rendered review: {artifact}")
    return errors

def emit(report, report_path=None):
    text = json.dumps(report, ensure_ascii=False, indent=2) + "\n"
    if report_path:
        Path(report_path).write_text(text, encoding="utf-8")
    print(text, end="")
    return 0 if report["ok"] else 1
