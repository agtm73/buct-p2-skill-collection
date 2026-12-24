#!/usr/bin/env python3
"""G04 exact-text/layout checks; actual glyphs and readability need visual review."""
from pathlib import Path
import argparse
import sys
from contract_utils import read_json, sha256, validate_contract, validate_artifacts, validate_evidence, emit

REVIEW_CHECKS = {"exact_text", "numbers_units_symbols", "language_version", "line_breaks", "font_glyphs", "readability", "non_target_preservation", "rendering"}

def codepoints(text):
    return [f"U+{ord(char):04X}" for char in text]

def inside(box, width, height):
    return isinstance(box, list) and len(box) == 4 and all(isinstance(v, (int, float)) for v in box) and box[2] > 0 and box[3] > 0 and box[0] >= 0 and box[1] >= 0 and box[0] + box[2] <= width and box[1] + box[3] <= height

def overlaps(a, b):
    return min(a[0] + a[2], b[0] + b[2]) > max(a[0], b[0]) and min(a[1] + a[3], b[1] + b[3]) > max(a[1], b[1])

def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--case", required=True)
    parser.add_argument("--output", required=True)
    parser.add_argument("--labels")
    parser.add_argument("--layout")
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
    labels_path = Path(args.labels) if args.labels else output / "label_audit.json"
    layout_path = Path(args.layout) if args.layout else output / "layout_config.json"
    review_path = Path(args.review) if args.review else output / "review.json"
    artifacts, labels, label_map = list(args.artifact), [], {}
    try:
        audit = read_json(labels_path)
        source_value = audit.get("source_image", "")
        source = Path(source_value) if Path(source_value).is_absolute() else case_path.parent / source_value
        if not source.is_file():
            errors.append(f"source_image is not a real file: {source}")
        elif audit.get("source_sha256") != sha256(source):
            errors.append("source_sha256 does not match source image bytes")
        labels = audit.get("labels", [])
        if not isinstance(labels, list) or not labels:
            errors.append("label_audit.labels must be a non-empty list")
            labels = []
        for index, label in enumerate(labels):
            if not isinstance(label, dict):
                errors.append(f"labels[{index}] must be an object")
                continue
            label_id = label.get("label_id")
            if not label_id or label_id in label_map:
                errors.append(f"labels[{index}] needs a unique label_id")
                continue
            label_map[label_id] = label
            target = label.get("target", {})
            language = target.get("language")
            if language not in ("zh", "en", "bilingual"):
                errors.append(f"labels[{index}] target.language must be zh, en or bilingual")
                continue
            required_languages = ("zh", "en") if language == "bilingual" else (language,)
            if set(target.get("translations", {})) != set(required_languages):
                errors.append(f"labels[{index}] translations must contain exactly {required_languages}; no extra language")
            exact_parts = []
            for lang in required_languages:
                text = target.get("translations", {}).get(lang)
                if not isinstance(text, str) or not text:
                    errors.append(f"labels[{index}] missing non-empty exact {lang} text")
                    continue
                if "\ufffd" in text or "\x00" in text:
                    errors.append(f"labels[{index}] contains replacement/null character")
                expected_codepoints = target.get("codepoints", {}).get(lang)
                if expected_codepoints != codepoints(text):
                    errors.append(f"labels[{index}] {lang} codepoints must exactly match the authoritative text without normalization")
                exact_parts.append(text)
            lines = target.get("lines")
            if not isinstance(lines, list) or not lines or any(not isinstance(line, str) or not line for line in lines):
                errors.append(f"labels[{index}] target.lines must be explicit non-empty strings")
            elif "\n".join(lines) != "\n".join(exact_parts):
                errors.append(f"labels[{index}] explicit lines do not reproduce the exact target text")
            if language == "bilingual" and isinstance(lines, list) and len(lines) < 2:
                errors.append(f"labels[{index}] bilingual label needs at least two explicit lines")
            if not args.structure_only:
                observation = label.get("rendered_observation")
                if not isinstance(observation, dict) or observation.get("status") != "pass" or observation.get("lines") != lines:
                    errors.append(f"labels[{index}] needs per-label visual observation whose lines exactly match the target after real rendering")
            if not isinstance(label.get("source_text"), str) or not label.get("object_id"): 
                errors.append(f"labels[{index}] needs source_text and object_id")
    except (OSError, ValueError) as exc:
        errors.append(f"invalid label audit: {exc}")
    try:
        layout = read_json(layout_path)
        required_versions = layout.get("required_language_versions")
        outputs = layout.get("outputs", [])
        if not isinstance(required_versions, list) or not required_versions:
            errors.append("layout.required_language_versions must list only case-requested versions")
            required_versions = []
        if not isinstance(outputs, list) or not outputs:
            errors.append("layout.outputs must be a non-empty list")
            outputs = []
        actual_versions = [item.get("language_version") for item in outputs if isinstance(item, dict)]
        if len(actual_versions) != len(set(actual_versions)) or set(actual_versions) != set(required_versions):
            errors.append("outputs must contain each requested language version exactly once and no extra version")
        assigned = []
        for out_index, item in enumerate(outputs):
            if not isinstance(item, dict):
                errors.append(f"outputs[{out_index}] must be an object")
                continue
            if item.get("output_path"):
                artifacts.append(item["output_path"])
            else:
                errors.append(f"outputs[{out_index}] missing output_path")
            width, height = item.get("width_px"), item.get("height_px")
            if not isinstance(width, int) or not isinstance(height, int) or width <= 0 or height <= 0:
                errors.append(f"outputs[{out_index}] needs positive integer canvas dimensions")
                width = height = 1
            placed = item.get("labels", [])
            if not isinstance(placed, list) or not placed:
                errors.append(f"outputs[{out_index}].labels must be a non-empty list")
                placed = []
            boxes = []
            for label_index, place in enumerate(placed):
                label_id = place.get("label_id")
                assigned.append(label_id)
                source_label = label_map.get(label_id)
                if source_label is None:
                    errors.append(f"outputs[{out_index}].labels[{label_index}] unknown label_id")
                    continue
                box = place.get("bbox")
                if not inside(box, width, height):
                    errors.append(f"outputs[{out_index}] label {label_id} bbox invalid/outside canvas")
                else:
                    boxes.append((label_id, box))
                if not isinstance(place.get("font_size_px"), (int, float)) or place.get("font_size_px", 0) <= 0 or not isinstance(place.get("line_height_px"), (int, float)) or place.get("line_height_px", 0) < place.get("font_size_px", 1):
                    errors.append(f"outputs[{out_index}] label {label_id} needs positive font size and adequate line height")
                if not place.get("font_family") or place.get("glyph_support_verified") is not True:
                    errors.append(f"outputs[{out_index}] label {label_id} needs actual font family and verified glyph support")
            for i, (id_a, box_a) in enumerate(boxes):
                for id_b, box_b in boxes[i + 1:]:
                    if overlaps(box_a, box_b):
                        errors.append(f"outputs[{out_index}] label boxes overlap: {id_a} and {id_b}")
        if set(assigned) != set(label_map) or len(assigned) != len(set(assigned)):
            errors.append("every target label must be placed exactly once across the requested outputs")
    except (OSError, ValueError) as exc:
        errors.append(f"invalid layout config: {exc}")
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
        errors.append("provide every contract-required image/audit file with --artifact")
    errors.extend(validate_artifacts(output, artifacts))
    report = {"ok": not errors, "mode": "structure_only" if args.structure_only else "runtime", "case_id": result.get("case_id"), "required_fields_checked": sorted(checked), "artifacts_checked": sorted(set(artifacts)), "visual_or_model_quality_certified": False if args.structure_only else "exact strings and boxes only; actual glyphs/readability need visual evidence", "errors": errors, "warnings": warnings}
    return emit(report, args.report)

if __name__ == "__main__":
    sys.exit(main())
