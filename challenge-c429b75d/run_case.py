#!/usr/bin/env python3
"""Run the S05 digitizer from Harbor's case/task inputs and verify delivery.

Default usage: python -X utf8 run_case.py
Optional --input-dir/--output-dir are for isolated, synthetic local tests only.
This entrypoint never invents image pixels or CSV/SVG data.
"""
from __future__ import annotations

import argparse
import csv
import json
import os
import subprocess
import sys
import xml.etree.ElementTree as ET
from pathlib import Path
from typing import Any

USAGE = "python -X utf8 run_case.py [--input-dir DIR] [--output-dir DIR]"
IMAGE_SUFFIXES = {".png", ".jpg", ".jpeg"}


class InputFailure(Exception):
    def __init__(self, message: str, missing_files: list[str] | None = None):
        super().__init__(message)
        self.missing_files = missing_files or []


def read_json(path: Path) -> Any:
    return json.loads(path.read_text(encoding="utf-8-sig"))


def write_json(path: Path, value: Any) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(value, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")


def unique(values: list[str]) -> list[str]:
    return list(dict.fromkeys(str(value) for value in values))


def join_field(prefix: str, name: str) -> str:
    return f"{prefix}.{name}" if prefix else name


def required_path_specs(contract: Any) -> list[dict[str, Any]]:
    """Return required path fields from plain maps, fields, or JSON-Schema forms."""
    found: list[dict[str, Any]] = []

    def add(path: str, spec: Any, required: bool = False) -> None:
        if not path or not isinstance(spec, dict):
            return
        if spec.get("type") == "path" and (required or spec.get("required") is True):
            found.append({"field": path, "spec": spec})

    def walk(node: Any, prefix: str = "") -> None:
        if isinstance(node, list):
            for item in node:
                if not isinstance(item, dict):
                    continue
                name = item.get("path") or item.get("name") or item.get("key") or item.get("field")
                if isinstance(name, str):
                    path = join_field(prefix, name)
                    add(path, item)
                    walk(item, path)
            return
        if not isinstance(node, dict):
            return
        properties = node.get("properties")
        if isinstance(properties, dict):
            required = node.get("required", [])
            required_names = set(required) if isinstance(required, list) else set()
            for name, child in properties.items():
                if not isinstance(name, str):
                    continue
                path = join_field(prefix, name)
                add(path, child, name in required_names)
                if isinstance(child, dict):
                    walk(child, path)
            return
        fields = node.get("fields")
        if isinstance(fields, (dict, list)):
            walk(fields, prefix)
        for key in ("required_fields", "requiredFields"):
            entries = node.get(key)
            if isinstance(entries, list):
                for entry in entries:
                    if isinstance(entry, dict):
                        name = entry.get("path") or entry.get("name") or entry.get("key")
                        if isinstance(name, str):
                            add(join_field(prefix, name), entry, True)
        for key in ("result", "result_json", "resultJson"):
            child = node.get(key)
            if isinstance(child, (dict, list)):
                walk(child, prefix)
        reserved = {
            "title", "description", "type", "required", "additionalProperties", "$schema",
            "properties", "fields", "required_fields", "requiredFields", "result", "result_json",
            "resultJson", "value", "enum", "default", "path", "name", "key", "field",
        }
        # Plain organizer-local field map: {field: {type: path, required: true, value: ...}}.
        for name, child in node.items():
            if name in reserved or name.startswith("$") or not isinstance(child, (dict, list)):
                continue
            path = join_field(prefix, name)
            add(path, child)
            if isinstance(child, dict) and child.get("type") != "path":
                walk(child, path)

    walk(contract)
    deduplicated: dict[str, dict[str, Any]] = {}
    for item in found:
        deduplicated.setdefault(item["field"], item)
    return list(deduplicated.values())


def set_dotted(result: dict[str, Any], path: str, value: Any) -> None:
    cursor = result
    parts = path.split(".")
    for part in parts[:-1]:
        if not isinstance(cursor.get(part), dict):
            cursor[part] = {}
        cursor = cursor[part]
    cursor[parts[-1]] = value


def output_candidate(output_dir: Path, raw_value: str) -> Path:
    """Map /app/output paths to the selected root; reject path escapes."""
    root = output_dir.resolve()
    normalized = raw_value.replace("\\", "/")
    if normalized == "/app/output":
        raise ValueError("required path names the output directory, not a file")
    if normalized.startswith("/app/output/"):
        candidate = root / normalized[len("/app/output/"):]
    else:
        raw_path = Path(raw_value)
        candidate = raw_path if raw_path.is_absolute() else root / raw_path
    resolved = candidate.resolve()
    try:
        resolved.relative_to(root)
    except ValueError as exc:
        raise ValueError(f"required path escapes output directory: {raw_value}") from exc
    return resolved


def apply_contract_paths(result: dict[str, Any], specs: list[dict[str, Any]], output_dir: Path,
                         verify_files: bool = True) -> tuple[list[str], list[str], list[str]]:
    missing_files: list[str] = []
    missing_fields: list[str] = []
    errors: list[str] = []
    for item in specs:
        field = item["field"]
        spec = item["spec"]
        raw_value = str(spec.get("value") or field.rsplit(".", 1)[-1])
        try:
            candidate = output_candidate(output_dir, raw_value)
            exists = candidate.is_file() if verify_files else False
        except (OSError, RuntimeError, ValueError) as exc:
            exists = False
            errors.append(f"{field}: {exc}")
        if exists:
            set_dotted(result, field, raw_value)
        else:
            # Null is explicit and honest; missing_required_paths carries the failure list.
            set_dotted(result, field, None)
            missing_files.append(raw_value)
            missing_fields.append(field)
            if not any(message.startswith(f"{field}:") for message in errors):
                errors.append(f"required path field {field} has no file: {raw_value}")
    return unique(missing_files), unique(missing_fields), errors


def declared_paths(input_files: Any) -> list[str]:
    paths: list[str] = []
    if isinstance(input_files, str):
        return [input_files]
    if isinstance(input_files, list):
        for item in input_files:
            paths.extend(declared_paths(item))
    elif isinstance(input_files, dict):
        for key in ("path", "file", "filename", "name"):
            value = input_files.get(key)
            if isinstance(value, str):
                paths.append(value)
        # Also accept named containers such as {image: {path: ...}, meta: {path: ...}}.
        for key, value in input_files.items():
            if key not in {"path", "file", "filename", "name", "sha256", "bytes"} and isinstance(value, (dict, list)):
                paths.extend(declared_paths(value))
    return unique(paths)


def local_declared_path(value: str, input_dir: Path) -> Path:
    root = input_dir.resolve()
    normalized = value.replace("\\", "/")
    if normalized == "/input" or normalized.startswith("/input/"):
        relative = normalized[len("/input/"):] if normalized.startswith("/input/") else ""
        candidate = root / relative
    else:
        raw_path = Path(value)
        candidate = raw_path if raw_path.is_absolute() else root / raw_path
    resolved = candidate.resolve()
    try:
        resolved.relative_to(root)
    except ValueError as exc:
        raise ValueError(f"declared input escapes input directory: {value}") from exc
    return resolved


def discover_inputs(case: dict[str, Any], input_dir: Path) -> tuple[Path, Path]:
    images: dict[Path, None] = {}
    metas: dict[Path, None] = {}
    errors: list[str] = []
    missing: list[str] = []
    try:
        files = [path for path in input_dir.rglob("*") if path.is_file()]
    except OSError as exc:
        raise InputFailure(f"cannot scan input directory {input_dir}: {exc}", [str(input_dir)]) from exc
    for path in files:
        if path.suffix.lower() in IMAGE_SUFFIXES:
            images[path.resolve()] = None
        if path.name.lower() == "meta.json":
            metas[path.resolve()] = None
    for declared in declared_paths(case.get("input_files", [])):
        suffix = Path(declared).suffix.lower()
        is_meta = declared.replace("\\", "/").rsplit("/", 1)[-1].lower() == "meta.json"
        if suffix not in IMAGE_SUFFIXES and not is_meta:
            continue
        try:
            path = local_declared_path(declared, input_dir)
        except (OSError, RuntimeError, ValueError) as exc:
            errors.append(str(exc))
            continue
        if not path.is_file():
            errors.append(f"declared input is missing: {declared}")
            continue
        if is_meta:
            metas[path] = None
        else:
            images[path] = None
    if len(images) != 1:
        if not images:
            missing.append("one PNG/JPG image")
        errors.append(f"expected exactly one PNG/JPG image; found {len(images)}")
    if len(metas) != 1:
        if not metas:
            missing.append("meta.json")
        errors.append(f"expected exactly one meta.json; found {len(metas)}")
    if errors:
        raise InputFailure("; ".join(unique(errors)), unique(missing))
    return next(iter(images)), next(iter(metas))


def base_result(case: dict[str, Any]) -> dict[str, Any]:
    return {
        "case_id": case.get("case_id"),
        "status": "failed",
        "row_count": 0,
        "series_count": 0,
        "outputs": [],
        "estimate_not_original_data": True,
        "uncertainties": ["No digitized values are claimed unless data.csv was actually produced from the input image."],
    }


def emit_failure(output_dir: Path, case: dict[str, Any], message: str,
                 missing_files: list[str] | None = None) -> int:
    result = base_result(case)
    specs = required_path_specs(case.get("output_contract"))
    contract_missing, contract_fields, contract_errors = apply_contract_paths(
        result, specs, output_dir, verify_files=False
    )
    result["errors"] = unique([message] + contract_errors)
    result["missing_files"] = unique((missing_files or []) + contract_missing)
    result["missing_required_paths"] = contract_fields
    result["validation"] = {"csv_header": False, "svg_parseable": False, "svg_has_no_image": False}
    write_json(output_dir / "result.json", result)
    print(json.dumps({"status": "failed", "errors": result["errors"],
                      "missing_files": result["missing_files"]}, ensure_ascii=False))
    return 1


def validate_core_outputs(output_dir: Path) -> tuple[list[str], dict[str, Any], int, int]:
    errors: list[str] = []
    validation = {"csv_header": False, "svg_parseable": False, "svg_has_no_image": False}
    row_count = 0
    series: set[str] = set()
    try:
        with (output_dir / "data.csv").open(encoding="utf-8-sig", newline="") as handle:
            reader = csv.reader(handle)
            header = next(reader)
            validation["csv_header"] = header == ["series", "x", "y"]
            if not validation["csv_header"]:
                errors.append(f"data.csv header must be series,x,y; got {header!r}")
            for row in reader:
                if not row:
                    continue
                row_count += 1
                if row:
                    series.add(row[0])
    except Exception as exc:
        errors.append(f"data.csv is missing or unreadable: {type(exc).__name__}: {exc}")
    if row_count == 0:
        errors.append("data.csv contains no estimated data rows")
    try:
        root = ET.parse(output_dir / "figure.svg").getroot()
        validation["svg_parseable"] = True
        validation["svg_has_no_image"] = not any(
            element.tag.rsplit("}", 1)[-1].lower() == "image" for element in root.iter()
        )
        if not validation["svg_has_no_image"]:
            errors.append("figure.svg contains a forbidden raster image element")
    except Exception as exc:
        errors.append(f"figure.svg is missing or not parseable: {type(exc).__name__}: {exc}")
    return errors, validation, row_count, len(series)


def execute(input_dir: Path, output_dir: Path) -> int:
    output_dir.mkdir(parents=True, exist_ok=True)
    case_path = input_dir / "case.json"
    if not case_path.is_file():
        print(f"run_case.py: required case file not found: {case_path}\nUsage: {USAGE}\n"
              "Defaults: --input-dir /input --output-dir /app/output", file=sys.stderr)
        return 2
    try:
        case = read_json(case_path)
        if not isinstance(case, dict):
            raise ValueError("case.json must contain a JSON object")
    except Exception as exc:
        return emit_failure(output_dir, {}, f"cannot read case.json: {type(exc).__name__}: {exc}")
    if "case_id" not in case:
        return emit_failure(output_dir, case, "case.json lacks required case_id")

    try:
        task_path = input_dir / "task.md"
        if not task_path.is_file():
            raise InputFailure("required task file not found: task.md", ["task.md"])
        # Reading is deliberate: this is the case-specific instruction mounted beside case.json.
        task_path.read_text(encoding="utf-8-sig")
        image_path, meta_path = discover_inputs(case, input_dir)
    except Exception as exc:
        if isinstance(exc, InputFailure):
            return emit_failure(output_dir, case, str(exc), exc.missing_files)
        return emit_failure(output_dir, case, f"input discovery failed: {type(exc).__name__}: {exc}")

    script = Path(__file__).resolve().with_name("digitize.py")
    command = [sys.executable, "-X", "utf8", str(script), str(image_path), str(meta_path), str(output_dir)]
    process: subprocess.CompletedProcess[str] | None = None
    execution_errors: list[str] = []
    try:
        process = subprocess.run(command, capture_output=True, text=True, encoding="utf-8",
                                 errors="replace", timeout=180, cwd=str(script.parent))
        if process.returncode != 0:
            execution_errors.append(f"digitize.py exited with status {process.returncode}")
    except Exception as exc:
        execution_errors.append(f"digitize.py could not complete: {type(exc).__name__}: {exc}")

    result_path = output_dir / "result.json"
    try:
        loaded = read_json(result_path)
        result = loaded if isinstance(loaded, dict) else None
        if result is None:
            raise ValueError("result.json must contain a JSON object")
    except Exception as exc:
        result = base_result(case)
        execution_errors.append(f"result.json is missing or invalid: {type(exc).__name__}: {exc}")
    result["case_id"] = case.get("case_id")

    core_errors, validation, row_count, series_count = validate_core_outputs(output_dir)
    specs = required_path_specs(case.get("output_contract"))
    missing_files, missing_fields, contract_errors = apply_contract_paths(result, specs, output_dir)
    errors = unique(execution_errors + core_errors + contract_errors)
    original_status = str(result.get("status", "")).lower()
    structural_complete = validation["csv_header"] and validation["svg_parseable"] and validation["svg_has_no_image"]
    if not structural_complete and row_count == 0:
        status = "failed"
    elif errors or original_status not in {"success", "complete"}:
        status = "partial"
    else:
        status = "complete"
    result["status"] = status
    result["row_count"] = row_count
    result["series_count"] = series_count
    result["errors"] = errors
    result["missing_files"] = missing_files
    result["missing_required_paths"] = missing_fields
    result["outputs"] = [name for name in ("data.csv", "figure.svg", "diagnostics.json")
                         if (output_dir / name).is_file()]
    result["validation"] = validation
    result["runner"] = {
        "entrypoint": "run_case.py",
        "task": "task.md",
        "image": image_path.name,
        "meta": meta_path.name,
        "digitizer_returncode": process.returncode if process is not None else None,
    }
    if process is not None and process.stderr.strip():
        result["digitizer_stderr"] = process.stderr.strip()[-4000:]
    result["estimate_not_original_data"] = True
    result.setdefault("uncertainties", ["CSV values are image-derived estimates; see diagnostics.json"])
    write_json(result_path, result)
    print(json.dumps({"status": status, "case_id": result["case_id"], "output_dir": str(output_dir),
                      "row_count": row_count, "errors": errors, "missing_files": missing_files,
                      "missing_required_paths": missing_fields}, ensure_ascii=False))
    return 0 if status == "complete" else 1


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--input-dir", type=Path, default=Path("/input"),
                        help="case/task/image/meta root (default: /input)")
    parser.add_argument("--output-dir", type=Path, default=Path("/app/output"),
                        help="delivery directory (default: /app/output)")
    args = parser.parse_args(argv)
    try:
        return execute(args.input_dir, args.output_dir)
    except Exception as exc:
        # Last-resort containment: never expose an unhandled traceback to the Harness.
        message = f"run_case.py controlled failure: {type(exc).__name__}: {exc}"
        print(message, file=sys.stderr)
        try:
            return emit_failure(args.output_dir, {}, message)
        except Exception as write_exc:
            print(f"run_case.py: could not write result.json: {type(write_exc).__name__}: {write_exc}", file=sys.stderr)
            return 1


if __name__ == "__main__":
    raise SystemExit(main())
