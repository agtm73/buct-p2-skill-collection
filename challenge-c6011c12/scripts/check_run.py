#!/usr/bin/env python3
"""G01 structural/runtime checks. This cannot certify visual consistency."""
from pathlib import Path
import argparse
import re
import sys
from contract_utils import read_json, sha256, validate_contract, validate_artifacts, validate_evidence, emit

REVIEW_CHECKS = {"asset_identity", "object_counts", "style_consistency", "scientific_preservation", "text", "nodes_arrows", "proportion", "rendering"}

def existing_input(value, base):
    path = Path(value)
    return path if path.is_absolute() else base / path

def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--case", required=True)
    parser.add_argument("--output", required=True)
    parser.add_argument("--asset-map")
    parser.add_argument("--style")
    parser.add_argument("--review")
    parser.add_argument("--artifact", action="append", default=[])
    parser.add_argument("--required", action="append", default=[], help="Extra mandatory dotted result field from an unsupported contract notation")
    parser.add_argument("--structure-only", action="store_true", help="Synthetic configuration tests only; never use for final acceptance")
    parser.add_argument("--report")
    args = parser.parse_args()
    case_path, output = Path(args.case).resolve(), Path(args.output).resolve()
    errors, warnings = [], []
    try:
        case = read_json(case_path)
        result = read_json(output / "result.json")
        if not isinstance(case, dict) or not isinstance(result, dict):
            raise ValueError("case and result JSON must contain objects")
    except (OSError, ValueError) as exc:
        return emit({"ok": False, "mode": "structure_only" if args.structure_only else "runtime", "errors": [f"cannot read case/result: {exc}"]}, args.report)
    contract_errors, checked = validate_contract(case, result, args.required)
    errors.extend(contract_errors)
    asset_path = Path(args.asset_map) if args.asset_map else output / "asset_map.json"
    style_path = Path(args.style) if args.style else output / "style_config.json"
    review_path = Path(args.review) if args.review else output / "review.json"
    artifacts = list(args.artifact)
    figures = []
    try:
        asset_map = read_json(asset_path)
        if not isinstance(asset_map, dict):
            raise ValueError("asset map JSON must contain an object")
        assets = asset_map.get("assets", [])
        figures = asset_map.get("figures", [])
        if not isinstance(assets, list) or not assets:
            errors.append("asset_map.assets must be a non-empty list")
            assets = []
        asset_ids = set()
        for index, asset in enumerate(assets):
            if not isinstance(asset, dict):
                errors.append(f"assets[{index}] must be an object")
                continue
            asset_id = asset.get("asset_id")
            if not asset_id or asset_id in asset_ids:
                errors.append(f"assets[{index}] needs a unique asset_id")
            asset_ids.add(asset_id)
            source = existing_input(asset.get("source_path", ""), case_path.parent)
            if not source.is_file():
                errors.append(f"assets[{index}] source_path is not a real file: {source}")
            elif asset.get("sha256") != sha256(source):
                errors.append(f"assets[{index}] sha256 does not match source bytes")
        if not isinstance(figures, list) or not figures:
            errors.append("asset_map.figures must be a non-empty list")
            figures = []
        for index, figure in enumerate(figures):
            if not isinstance(figure, dict):
                errors.append(f"figures[{index}] must be an object")
                continue
            if not figure.get("figure_id"):
                errors.append(f"figures[{index}] missing figure_id")
            source = existing_input(figure.get("source_path", ""), case_path.parent)
            if not source.is_file():
                errors.append(f"figures[{index}] source_path is not a real file: {source}")
            if figure.get("output_path"):
                artifacts.append(figure["output_path"])
            else:
                errors.append(f"figures[{index}] missing output_path")
            if figure.get("orientation_after") != figure.get("orientation_before"):
                errors.append(f"figures[{index}] changed layout orientation without preservation evidence")
            if figure.get("node_count_after") != figure.get("node_count_before") or not isinstance(figure.get("node_count_before"), int):
                errors.append(f"figures[{index}] node count changed or is not recorded")
            objects = figure.get("objects", [])
            if not isinstance(objects, list) or not objects:
                errors.append(f"figures[{index}].objects must be a non-empty list")
            for obj_index, obj in enumerate(objects if isinstance(objects, list) else []):
                if obj.get("asset_id") not in asset_ids:
                    errors.append(f"figures[{index}].objects[{obj_index}] references unknown asset_id")
                if obj.get("rendered_count") != obj.get("expected_count") or not isinstance(obj.get("expected_count"), int) or obj.get("expected_count", -1) < 0:
                    errors.append(f"figures[{index}].objects[{obj_index}] count mismatch")
    except (OSError, ValueError, AttributeError) as exc:
        errors.append(f"invalid asset map: {exc}")
    try:
        style = read_json(style_path)
        if not isinstance(style, dict):
            raise ValueError("style config JSON must contain an object")
        palette = style.get("palette", {})
        if not isinstance(palette, dict) or not palette:
            errors.append("style_config.palette must define reusable color tokens")
        else:
            for token, color in palette.items():
                if not isinstance(color, str) or not re.fullmatch(r"#[0-9A-Fa-f]{6}(?:[0-9A-Fa-f]{2})?", color):
                    errors.append(f"palette.{token} must be a hex color")
        typography = style.get("typography", {})
        if not isinstance(typography, dict) or not typography:
            errors.append("style_config.typography must define reusable text roles")
        else:
            for role, spec in typography.items():
                if not isinstance(spec, dict) or not spec.get("font_family") or not isinstance(spec.get("font_size_px"), (int, float)) or spec.get("font_size_px", 0) <= 0:
                    errors.append(f"typography.{role} needs font_family and positive font_size_px")
        if not isinstance(style.get("object_styles"), dict) or not style.get("object_styles"):
            errors.append("style_config.object_styles must map scientific object roles to reusable drawing rules")
        for index, reference in enumerate(style.get("source_references", [])):
            if not isinstance(reference, dict):
                errors.append(f"source_references[{index}] must be an object")
                continue
            source = existing_input(reference.get("path", ""), case_path.parent)
            if not source.is_file():
                errors.append(f"source_references[{index}] path is not a real file: {source}")
            elif reference.get("sha256") != sha256(source):
                errors.append(f"source_references[{index}] sha256 does not match reference bytes")
        style_digest = sha256(style_path)
        for index, figure in enumerate(figures):
            if figure.get("style_config_sha256") != style_digest:
                errors.append(f"figures[{index}] style_config_sha256 does not match the confirmed style configuration")
    except (OSError, ValueError, AttributeError, TypeError) as exc:
        errors.append(f"invalid style config: {exc}")
    try:
        review = read_json(review_path)
        errors.extend(validate_evidence(review, args.structure_only, output, artifacts))
        render = review.get("render_review", {}) if isinstance(review, dict) else {}
        if not args.structure_only and isinstance(render, dict):
            for index, item in enumerate(render.get("artifact_reviews", [])):
                if not isinstance(item, dict):
                    errors.append(f"artifact_reviews[{index}] must be an object")
                    continue
                missing = REVIEW_CHECKS - set(item.get("checks", {}))
                if missing:
                    errors.append(f"artifact_reviews[{index}] missing checks: {sorted(missing)}")
    except (OSError, ValueError, AttributeError, TypeError) as exc:
        if not args.structure_only:
            errors.append(f"invalid review: {exc}")
        else:
            warnings.append("review not loaded in structure-only mode")
    if not artifacts and not args.structure_only:
        errors.append("provide every contract-required figure with --artifact")
    errors.extend(validate_artifacts(output, artifacts))
    report = {"ok": not errors, "mode": "structure_only" if args.structure_only else "runtime", "case_id": result.get("case_id"), "required_fields_checked": sorted(checked), "artifacts_checked": sorted(set(artifacts)), "visual_or_model_quality_certified": False if args.structure_only else "requires evidence; this script only checks records and file signatures", "errors": errors, "warnings": warnings}
    return emit(report, args.report)

if __name__ == "__main__":
    sys.exit(main())
