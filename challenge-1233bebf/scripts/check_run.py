#!/usr/bin/env python3
"""G02 graph/layout structure checks; rendered arrows still require visual review."""
from pathlib import Path
import argparse
import sys
from contract_utils import read_json, sha256, validate_contract, validate_artifacts, validate_evidence, emit

REVIEW_CHECKS = {"nodes_labels", "edge_endpoints", "arrow_direction", "layout_orientation", "overlaps", "scientific_preservation", "rendering"}

def inside(box, width, height):
    return isinstance(box, list) and len(box) == 4 and all(isinstance(v, (int, float)) for v in box) and box[2] > 0 and box[3] > 0 and box[0] >= 0 and box[1] >= 0 and box[0] + box[2] <= width and box[1] + box[3] <= height

def overlaps(a, b):
    return min(a[0] + a[2], b[0] + b[2]) > max(a[0], b[0]) and min(a[1] + a[3], b[1] + b[3]) > max(a[1], b[1])

def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--case", required=True)
    parser.add_argument("--output", required=True)
    parser.add_argument("--graph")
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
    graph_path = Path(args.graph) if args.graph else output / "graph_plan.json"
    review_path = Path(args.review) if args.review else output / "review.json"
    artifacts = list(args.artifact)
    try:
        graph = read_json(graph_path)
        source_value = graph.get("source_image", "")
        source = Path(source_value) if Path(source_value).is_absolute() else case_path.parent / source_value
        if not source.is_file():
            errors.append(f"source_image is not a real file: {source}")
        elif graph.get("source_sha256") != sha256(source):
            errors.append("source_sha256 does not match source image bytes")
        nodes, edges = graph.get("nodes", []), graph.get("edges", [])
        if not isinstance(nodes, list) or not nodes:
            errors.append("nodes must be a non-empty list")
            nodes = []
        if not isinstance(edges, list):
            errors.append("edges must be a list")
            edges = []
        if graph.get("source_node_count") != len(nodes) or not isinstance(graph.get("source_node_count"), int):
            errors.append("source_node_count must equal the preserved output node inventory length")
        if graph.get("source_edge_count") != len(edges) or not isinstance(graph.get("source_edge_count"), int):
            errors.append("source_edge_count must equal the preserved output edge inventory length")
        layout = graph.get("layout", {})
        width, height = layout.get("width_px"), layout.get("height_px")
        if not isinstance(width, int) or not isinstance(height, int) or width <= 0 or height <= 0:
            errors.append("layout needs positive integer width_px and height_px")
            width = height = 1
        orientation = layout.get("orientation_after")
        derived = "landscape" if width > height else "portrait" if height > width else "square"
        if orientation != derived or orientation != layout.get("target_orientation"):
            errors.append("layout orientation_after must match both canvas ratio and target_orientation")
        ids, boxes = set(), []
        for index, node in enumerate(nodes):
            node_id = node.get("node_id") if isinstance(node, dict) else None
            if not node_id or node_id in ids:
                errors.append(f"nodes[{index}] needs a unique node_id")
            ids.add(node_id)
            if not isinstance(node.get("label_before"), str) or node.get("label_after") != node.get("label_before"):
                errors.append(f"nodes[{index}] exact label is missing or changed")
            box = node.get("bbox_after")
            if not inside(box, width, height):
                errors.append(f"nodes[{index}].bbox_after is outside canvas or invalid")
            else:
                boxes.append((node_id, box))
            if not inside(node.get("label_bbox_after"), width, height):
                errors.append(f"nodes[{index}].label_bbox_after is outside canvas or invalid")
        for i, (id_a, box_a) in enumerate(boxes):
            for id_b, box_b in boxes[i + 1:]:
                if overlaps(box_a, box_b):
                    errors.append(f"node boxes overlap: {id_a} and {id_b}")
        edge_ids = set()
        for index, edge in enumerate(edges):
            if not isinstance(edge, dict):
                errors.append(f"edges[{index}] must be an object")
                continue
            if not edge.get("edge_id") or edge.get("edge_id") in edge_ids:
                errors.append(f"edges[{index}] needs a unique edge_id")
            edge_ids.add(edge.get("edge_id"))
            if edge.get("source") not in ids or edge.get("target") not in ids:
                errors.append(f"edges[{index}] has unknown source/target")
            kind = edge.get("kind")
            if kind == "directed":
                if edge.get("direction") != "source_to_target" or edge.get("arrowhead_at") != "target":
                    errors.append(f"edges[{index}] directed edge must point source_to_target with arrowhead_at=target")
            elif kind == "undirected":
                if edge.get("direction") != "none" or edge.get("arrowhead_at") != "none":
                    errors.append(f"edges[{index}] undirected edge must not declare an arrowhead")
            elif kind == "bidirectional":
                if edge.get("arrowhead_at") != "both":
                    errors.append(f"edges[{index}] bidirectional edge needs arrowhead_at=both")
            elif kind == "inhibition":
                if edge.get("direction") != "source_to_target" or edge.get("arrowhead_at") != "target_bar":
                    errors.append(f"edges[{index}] inhibition must point to target_bar")
            else:
                errors.append(f"edges[{index}] unsupported kind; encode the case-defined endpoint semantics explicitly")
            if not edge.get("meaning"):
                errors.append(f"edges[{index}] missing case-provided meaning")
        if graph.get("output_path"):
            artifacts.append(graph["output_path"])
        else:
            errors.append("graph_plan.output_path is required")
    except (OSError, ValueError, AttributeError, TypeError) as exc:
        errors.append(f"invalid graph plan: {exc}")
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
        errors.append("provide every contract-required image/notes file with --artifact")
    errors.extend(validate_artifacts(output, artifacts))
    report = {"ok": not errors, "mode": "structure_only" if args.structure_only else "runtime", "case_id": result.get("case_id"), "required_fields_checked": sorted(checked), "artifacts_checked": sorted(set(artifacts)), "visual_or_model_quality_certified": False if args.structure_only else "records/file signatures only; visual evidence remains necessary", "errors": errors, "warnings": warnings}
    return emit(report, args.report)

if __name__ == "__main__":
    sys.exit(main())
