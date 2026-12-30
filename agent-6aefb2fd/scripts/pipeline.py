#!/usr/bin/env python3
"""Deterministic, checkpointed five-stage scientific tabular analysis.

Stages: ingest+align, clean, analyze, visualize, report. Inputs and previous run
outputs are never overwritten. All scientific report values are rendered from
results.json. See README.md and schemas/pipeline_config.schema.json.
"""
import argparse
import csv
import hashlib
import json
import os
import re
import shutil
import sqlite3
import sys
from decimal import Decimal, InvalidOperation
from pathlib import Path

import matplotlib
matplotlib.use("Agg")
matplotlib.rcParams["svg.hashsalt"] = "checkpointed-pipeline"
import matplotlib.pyplot as plt
import numpy as np
import pandas as pd
import scipy
from scipy import stats

from result_contract import build_template, load_json, required_paths, set_path, validate

STAGES = ["ingest_align", "clean", "analyze", "visualize", "report"]
DIRS = {name: f"{i:02d}_{name}" for i, name in enumerate(STAGES, 1)}
PIPELINE_VERSION = "1.0.0"


class PipelineError(Exception):
    def __init__(self, category, message, stage=None, hint=None):
        super().__init__(message)
        self.category = category
        self.message = message
        self.stage = stage
        self.hint = hint or "Inspect the failed stage, correct the input/config, and resume in a new output directory."

    def record(self):
        return {"category": self.category, "message": self.message, "stage": self.stage, "hint": self.hint}


def canonical(value):
    return json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":"), allow_nan=False)


def digest_bytes(data):
    return hashlib.sha256(data).hexdigest()


def digest_text(value):
    return digest_bytes(canonical(value).encode("utf-8"))


def sha256(path):
    h = hashlib.sha256()
    with Path(path).open("rb") as handle:
        for block in iter(lambda: handle.read(1024 * 1024), b""):
            h.update(block)
    return h.hexdigest()


def jsonable(value):
    if isinstance(value, dict):
        return {str(k): jsonable(v) for k, v in value.items()}
    if isinstance(value, (list, tuple)):
        return [jsonable(v) for v in value]
    if isinstance(value, (np.integer,)):
        return int(value)
    if isinstance(value, (np.floating,)):
        value = float(value)
    if isinstance(value, float):
        if not np.isfinite(value):
            raise PipelineError("non_finite_numeric", "A non-finite numeric result cannot be serialized or concealed as null")
        return float(value)
    if isinstance(value, Decimal):
        if not value.is_finite():
            raise PipelineError("non_finite_numeric", "A non-finite decimal result cannot be serialized")
        return format(value, "f")
    if isinstance(value, Path):
        return str(value)
    return value


def write_text(path, text):
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary = path.with_name(path.name + ".tmp")
    temporary.write_text(text, encoding="utf-8", newline="\n")
    os.replace(temporary, path)


def save_json(path, value):
    write_text(path, json.dumps(jsonable(value), ensure_ascii=False, indent=2, allow_nan=False) + "\n")


def read_csv(path):
    return pd.read_csv(path, dtype=str, keep_default_na=False, encoding="utf-8")


def write_csv(frame, path):
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary = path.with_name(path.name + ".tmp")
    frame.to_csv(temporary, index=False, encoding="utf-8", lineterminator="\n")
    os.replace(temporary, path)


def artifact_record(root, path):
    path = Path(path)
    return {"path": path.relative_to(root).as_posix(), "sha256": sha256(path), "bytes": path.stat().st_size}


def artifacts_under(root, directory):
    return [artifact_record(root, p) for p in sorted(Path(directory).rglob("*")) if p.is_file() and not p.name.endswith(".tmp")]


def resolve_input(value, config_path, skill_root):
    text = str(value).replace("${SKILL_ROOT}", str(skill_root))
    path = Path(text)
    return path.resolve() if path.is_absolute() else (config_path.parent / path).resolve()


def decimal_string(value):
    value = Decimal(value)
    text = format(value, "f")
    if "." in text:
        text = text.rstrip("0").rstrip(".")
    return text or "0"


def p_record(test, statistic, pvalue, **extra):
    result = {"test": test, "statistic": float(statistic), "p_value": float(pvalue)}
    result.update(extra)
    return jsonable(result)


def mean_ci(values, alpha):
    values = np.asarray(values, dtype=float)
    n = len(values)
    if n < 2:
        return [None, None]
    mean = float(np.mean(values))
    sd = float(np.std(values, ddof=1))
    half = float(stats.t.ppf(1 - alpha / 2, n - 1) * sd / np.sqrt(n))
    return [mean - half, mean + half]


def describe(values, alpha):
    values = np.asarray(values, dtype=float)
    n = len(values)
    if not n:
        return {"n": 0, "mean": None, "sd": None, "median": None, "min": None, "q1": None, "q3": None, "max": None, "mean_ci95": [None, None]}
    return jsonable({
        "n": n,
        "mean": float(np.mean(values)),
        "sd": float(np.std(values, ddof=1)) if n >= 2 else None,
        "median": float(np.median(values)),
        "min": float(np.min(values)),
        "q1": float(np.quantile(values, 0.25)),
        "q3": float(np.quantile(values, 0.75)),
        "max": float(np.max(values)),
        "mean_ci95": mean_ci(values, alpha),
    })


def holm_adjust(pvalues):
    pvalues = np.asarray(pvalues, dtype=float)
    order = np.argsort(pvalues)
    adjusted = np.empty(len(pvalues), dtype=float)
    running = 0.0
    m = len(pvalues)
    for rank, index in enumerate(order):
        running = max(running, (m - rank) * pvalues[index])
        adjusted[index] = min(1.0, running)
    return adjusted.tolist()


class Runner:
    def __init__(self, args):
        self.config_path = Path(args.config).resolve()
        self.case_path = Path(args.case).resolve()
        self.output = Path(args.output).resolve()
        self.resume_from = Path(args.resume_from).resolve() if args.resume_from else None
        self.skill_root = Path(__file__).resolve().parent.parent
        self.config = None
        self.case = None
        self.source_info = []
        self.signatures = {}
        self.checkpoints = {}
        self.reused = []
        self.executed = []
        self.current_stage = None
        self.output_owned = False
        self.status = "running"
        self.uncertainties = []
        self.code_sha = digest_text({"pipeline": sha256(__file__), "result_contract": sha256(Path(__file__).with_name("result_contract.py"))})
        self.environment = {
            "python": sys.version.split()[0],
            "numpy": np.__version__,
            "pandas": pd.__version__,
            "scipy": scipy.__version__,
            "matplotlib": matplotlib.__version__,
        }

    def initialize(self):
        if self.output.exists():
            if not self.output.is_dir() or any(self.output.iterdir()):
                raise PipelineError("output_exists", f"Output path is not an empty directory: {self.output}", hint="Choose a new/empty output path; no files were changed.")
        else:
            self.output.mkdir(parents=True)
        self.output_owned = True
        (self.output / "checkpoints").mkdir()
        self.config = load_json(self.config_path)
        self.case = load_json(self.case_path)
        if self.config.get("schema_version") != "1.0":
            raise PipelineError("invalid_config", "schema_version must be '1.0'")
        if not isinstance(self.config.get("sources"), list) or not self.config["sources"]:
            raise PipelineError("invalid_config", "sources must be a non-empty list")
        if "case_id" not in self.case or "output_contract" not in self.case:
            raise PipelineError("invalid_case", "case.json must contain case_id and output_contract")
        save_json(self.output / "config.snapshot.json", self.config)
        save_json(self.output / "case.snapshot.json", self.case)
        self.source_info = self.inspect_sources()
        self.compute_signatures()
        self.write_run_state()
        self.write_provisional_result("running", ["Run is incomplete; result.json is an honest provisional contract record."])
        if self.resume_from:
            self.copy_valid_prefix()

    def inspect_sources(self):
        info = []
        names = set()
        for source in self.config["sources"]:
            name = source.get("name")
            if not name or not re.fullmatch(r"[A-Za-z0-9_-]+", name) or name in names:
                raise PipelineError("invalid_config", f"Invalid or duplicate source name: {name!r}", "ingest_align")
            names.add(name)
            if source.get("type") not in ("csv", "json", "sqlite"):
                raise PipelineError("invalid_config", f"Unsupported source type for {name}: {source.get('type')}", "ingest_align")
            if not isinstance(source.get("fields"), dict) or not source["fields"]:
                raise PipelineError("invalid_config", f"Source {name} needs a non-empty fields mapping", "ingest_align")
            path = resolve_input(source.get("path", ""), self.config_path, self.skill_root)
            try:
                source_hash = sha256(path)
            except FileNotFoundError:
                category = "database_connection_failed" if source["type"] == "sqlite" else "input_not_found"
                raise PipelineError(category, f"Input does not exist: {path}", "ingest_align")
            except PermissionError as exc:
                raise PipelineError("permission_denied", str(exc), "ingest_align")
            info.append({"name": name, "type": source["type"], "configured_path": source["path"], "resolved_path": str(path), "sha256": source_hash})
        return info

    def compute_signatures(self):
        base = {
            "pipeline_version": PIPELINE_VERSION,
            "code_sha256": self.code_sha,
            "environment": self.environment,
            "sources": [{k: v for k, v in item.items() if k != "resolved_path"} for item in self.source_info],
        }
        running = base
        sections = {
            "ingest_align": {"sources": self.config["sources"], "joins": self.config.get("joins", [])},
            "clean": {"cleaning": self.config.get("cleaning", {})},
            "analyze": {"analysis": {k: v for k, v in self.config.get("analysis", {}).items() if k != "plot"}},
            "visualize": {"plot": self.config.get("analysis", {}).get("plot", {})},
            "report": {"report": self.config.get("report", {}), "case_id": self.case["case_id"], "output_contract": self.case["output_contract"]},
        }
        for stage in STAGES:
            running = {"previous": running, "section": sections[stage]}
            self.signatures[stage] = digest_text(running)

    def checkpoint_path(self, stage):
        return self.output / "checkpoints" / f"{DIRS[stage]}.json"

    def write_run_state(self):
        save_json(self.output / "run_state.json", {
            "pipeline_version": PIPELINE_VERSION,
            "case_id": self.case.get("case_id") if self.case else None,
            "status": self.status,
            "completed_stages": list(self.checkpoints),
            "reused_stages": self.reused,
            "executed_stages": self.executed,
            "failed_stage": self.current_stage if self.status in ("failed", "partial") else None,
            "environment": self.environment,
        })

    def verify_old_checkpoint(self, stage):
        path = self.resume_from / "checkpoints" / f"{DIRS[stage]}.json"
        if not path.is_file():
            return None
        try:
            checkpoint = load_json(path)
        except Exception:
            return None
        if not checkpoint.get("valid") or checkpoint.get("status") not in ("success", "success_with_review", "success_with_limitations"):
            return None
        if checkpoint.get("signature") != self.signatures[stage]:
            return None
        for artifact in checkpoint.get("outputs", []):
            old = self.resume_from / artifact["path"]
            if not old.is_file() or sha256(old) != artifact["sha256"]:
                return None
        if stage == "report":
            try:
                result_path = self.resume_from / "result.json"
                old_result = load_json(result_path)
                old_report = self.resume_from / "report.md"
                staged_report = self.resume_from / "stages" / DIRS[stage] / "report.md"
                root_result_hash = checkpoint.get("root_result_sha256")
                root_report_hash = checkpoint.get("root_report_sha256")
                if (old_result.get("provisional") or validate(self.case, old_result)
                        or not root_result_hash or sha256(result_path) != root_result_hash
                        or not root_report_hash or not old_report.is_file() or sha256(old_report) != root_report_hash
                        or sha256(old_report) != sha256(staged_report)):
                    return None
            except Exception:
                return None
        return checkpoint

    def copy_valid_prefix(self):
        if not self.resume_from.is_dir():
            raise PipelineError("resume_not_found", f"Resume directory does not exist: {self.resume_from}")
        for stage in STAGES:
            checkpoint = self.verify_old_checkpoint(stage)
            if checkpoint is None:
                break
            source_dir = self.resume_from / "stages" / DIRS[stage]
            target_dir = self.output / "stages" / DIRS[stage]
            shutil.copytree(source_dir, target_dir)
            shutil.copy2(self.resume_from / "checkpoints" / f"{DIRS[stage]}.json", self.checkpoint_path(stage))
            self.checkpoints[stage] = checkpoint
            self.uncertainties = list(checkpoint.get("provenance", {}).get("cumulative_uncertainties", self.uncertainties))
            self.reused.append(stage)
        if len(self.reused) == len(STAGES):
            shutil.copyfile(self.resume_from / "report.md", self.output / "report.md")
            shutil.copyfile(self.resume_from / "result.json", self.output / "result.json")
        save_json(self.output / "resume_manifest.json", {
            "resume_from": str(self.resume_from),
            "reused_stages": self.reused,
            "first_invalid_or_missing_stage": STAGES[len(self.reused)] if len(self.reused) < len(STAGES) else None,
            "rule": "Only the contiguous prefix with matching signatures and verified output hashes is reused; all later stages are invalidated.",
        })
        self.write_run_state()

    def previous_inputs(self, stage):
        index = STAGES.index(stage)
        if index == 0:
            return [{k: v for k, v in item.items() if k != "resolved_path"} for item in self.source_info]
        previous = self.checkpoints.get(STAGES[index - 1])
        return previous.get("outputs", []) if previous else []

    def complete_stage(self, stage, status, rows, rules, summary=None):
        stage_dir = self.output / "stages" / DIRS[stage]
        checkpoint = {
            "stage": stage,
            "status": status,
            "valid": True,
            "pipeline_version": PIPELINE_VERSION,
            "signature": self.signatures[stage],
            "code_sha256": self.code_sha,
            "inputs": self.previous_inputs(stage),
            "outputs": artifacts_under(self.output, stage_dir),
            "rows": rows,
            "rules": rules,
            "summary": summary or {},
            "provenance": {"cumulative_uncertainties": sorted(set(self.uncertainties))},
        }
        save_json(self.checkpoint_path(stage), checkpoint)
        self.checkpoints[stage] = checkpoint
        self.executed.append(stage)
        self.write_run_state()

    def fail_stage(self, stage, error):
        stage_dir = self.output / "stages" / DIRS[stage]
        checkpoint = {
            "stage": stage,
            "status": "failed",
            "valid": False,
            "signature": self.signatures.get(stage),
            "inputs": self.previous_inputs(stage),
            "outputs": artifacts_under(self.output, stage_dir) if stage_dir.exists() else [],
            "error": error.record(),
        }
        save_json(self.checkpoint_path(stage), checkpoint)
        save_json(self.output / "failure.json", error.record())

    def import_dataframe(self, source, path):
        encoding = source.get("encoding", "utf-8-sig" if source["type"] == "csv" else "utf-8")
        try:
            if source["type"] == "csv":
                with path.open("r", encoding=encoding, newline="") as handle:
                    reader = csv.reader(handle, delimiter=source.get("delimiter", ","), strict=True)
                    rows = list(reader)
                if not rows or not rows[0]:
                    raise PipelineError("empty_input", f"CSV has no header: {path}", "ingest_align")
                header = rows[0]
                if len(set(header)) != len(header):
                    raise PipelineError("input_corrupt", f"Duplicate CSV headers in {path}", "ingest_align")
                for number, row in enumerate(rows[1:], 2):
                    if len(row) != len(header):
                        raise PipelineError("input_corrupt", f"CSV row {number} has {len(row)} cells; expected {len(header)}", "ingest_align")
                return pd.DataFrame(rows[1:], columns=header)
            if source["type"] == "json":
                data = json.loads(path.read_text(encoding=encoding))
                if isinstance(data, dict) and isinstance(data.get("records"), list):
                    data = data["records"]
                if not isinstance(data, list) or any(not isinstance(row, dict) for row in data):
                    raise PipelineError("input_corrupt", "JSON must be an array of objects or {records: [...]}", "ingest_align")
                return pd.DataFrame(data, dtype=str).fillna("")
            query = source.get("query")
            if not query:
                raise PipelineError("invalid_config", f"SQLite source {source['name']} needs query", "ingest_align")
            try:
                connection = sqlite3.connect(path.as_uri() + "?mode=ro", uri=True)
                try:
                    connection.execute("PRAGMA query_only=ON")
                    cursor = connection.execute(query)
                    columns = [item[0] for item in cursor.description or []]
                    if not columns:
                        raise PipelineError("query_failed", "SQLite query returned no columns", "ingest_align")
                    return pd.DataFrame(cursor.fetchall(), columns=columns, dtype=str).fillna("")
                finally:
                    connection.close()
            except PipelineError:
                raise
            except (sqlite3.Error, OSError) as exc:
                raise PipelineError("database_connection_failed", f"SQLite open/query failed for {source['name']}: {exc}", "ingest_align")
        except PipelineError:
            raise
        except UnicodeDecodeError as exc:
            raise PipelineError("encoding_error", f"Strict {encoding} decoding failed for {path}: {exc}", "ingest_align", "Confirm the actual encoding from the data dictionary; never decode with errors=ignore.")
        except PermissionError as exc:
            raise PipelineError("permission_denied", str(exc), "ingest_align")
        except (csv.Error, json.JSONDecodeError) as exc:
            raise PipelineError("input_corrupt", str(exc), "ingest_align")

    def normalize(self, source, frame):
        missing = [name for name in source["fields"] if name not in frame.columns]
        if missing:
            raise PipelineError("missing_column", f"Source {source['name']} lacks mapped columns: {missing}", "ingest_align")
        output = pd.DataFrame(index=frame.index)
        mappings = []
        conversions = []
        canonical_names = []
        for raw_name, rule in source["fields"].items():
            name = rule.get("name")
            kind = rule.get("type", "string")
            if not name or name.startswith("__") or name in canonical_names:
                raise PipelineError("invalid_config", f"Invalid/duplicate canonical field {name!r} in {source['name']}", "ingest_align")
            canonical_names.append(name)
            values = []
            for index, raw in frame[raw_name].items():
                raw = "" if raw is None else str(raw)
                value = raw.strip() if rule.get("trim") else raw
                if value != "" and kind in ("number", "integer"):
                    try:
                        number = Decimal(value)
                    except InvalidOperation:
                        raise PipelineError("type_error", f"Source {source['name']} row {index + 2}, column {raw_name}: {raw!r} is not {kind}", "ingest_align")
                    if not number.is_finite():
                        raise PipelineError("non_finite_numeric", f"Source {source['name']} row {index + 2}, column {raw_name}: {raw!r} is non-finite; numeric inputs must be finite", "ingest_align")
                    if kind == "integer" and number != number.to_integral_value():
                        raise PipelineError("type_error", f"Source {source['name']} row {index + 2}, column {raw_name}: {raw!r} is not an integer", "ingest_align")
                    unit = rule.get("unit")
                    if unit:
                        scale = Decimal(str(unit.get("scale", "1")))
                        offset = Decimal(str(unit.get("offset", "0")))
                        if not scale.is_finite() or not offset.is_finite():
                            raise PipelineError("non_finite_numeric", f"Unit scale/offset must be finite for {name}", "ingest_align")
                        if scale == 0:
                            raise PipelineError("invalid_config", f"Unit scale is zero for {name}", "ingest_align")
                        original = number
                        number = number * scale + offset
                        reverse = (number - offset) / scale
                        if reverse != original:
                            raise PipelineError("unit_conversion_error", f"Non-reversible conversion at {source['name']} row {index + 2}, {raw_name}", "ingest_align")
                        conversions.append({"source": source["name"], "source_row": index + 2, "field": raw_name, "canonical_field": name, "raw_value": raw, "converted_value": decimal_string(number), "source_unit": unit.get("source"), "target_unit": unit.get("target"), "formula": "target=source*scale+offset", "scale": str(scale), "offset": str(offset), "reverse_value": decimal_string(reverse)})
                    value = decimal_string(number)
                values.append(value)
            output[name] = values
            mappings.append({"source": source["name"], "raw_field": raw_name, "canonical_field": name, "type": kind, "unit": rule.get("unit"), "trim": bool(rule.get("trim"))})
        output[f"__source_row_{source['name']}"] = [str(i + 2) for i in range(len(frame))]
        return output, mappings, conversions, [c for c in frame.columns if c not in source["fields"]]

    def stage_ingest(self):
        stage = "ingest_align"
        stage_dir = self.output / "stages" / DIRS[stage]
        snapshots = stage_dir / "snapshots"
        snapshots.mkdir(parents=True)
        normalized = {}
        mappings, conversions, unmapped, row_counts = [], [], {}, {}
        for source, info in zip(self.config["sources"], self.source_info):
            path = Path(info["resolved_path"])
            suffix = path.suffix or ".bin"
            shutil.copyfile(path, snapshots / f"{source['name']}{suffix}")
            frame = self.import_dataframe(source, path)
            if len(frame) == 0 and not source.get("allow_empty", False):
                raise PipelineError("empty_input", f"Source {source['name']} contains zero data rows", "ingest_align")
            clean, source_map, source_conversions, ignored = self.normalize(source, frame)
            normalized[source["name"]] = clean
            mappings.extend(source_map)
            conversions.extend(source_conversions)
            unmapped[source["name"]] = ignored
            row_counts[source["name"]] = len(frame)
            write_csv(clean, stage_dir / f"normalized_{source['name']}.csv")
        joins = self.config.get("joins", [])
        if len(normalized) == 1 and not joins:
            aligned = next(iter(normalized.values())).copy()
            joined_name = next(iter(normalized))
        else:
            if not joins:
                raise PipelineError("invalid_config", "Multiple sources require explicit joins", stage)
            aligned = None
            joined_name = None
            for join in joins:
                left_name, right_name = join.get("left"), join.get("right")
                if aligned is None:
                    if left_name not in normalized:
                        raise PipelineError("invalid_config", f"Unknown left source {left_name}", stage)
                    aligned = normalized[left_name]
                    joined_name = left_name
                if left_name != joined_name or right_name not in normalized:
                    raise PipelineError("invalid_config", f"Join order/name mismatch: {left_name} + {right_name}; expected left {joined_name}", stage)
                keys = join.get("on")
                if not keys or any(not isinstance(k, str) for k in keys):
                    raise PipelineError("invalid_config", "Each join needs on: [shared canonical fields]", stage)
                right = normalized[right_name]
                for key in keys:
                    if key not in aligned or key not in right:
                        raise PipelineError("missing_column", f"Join key {key} absent after alignment", stage)
                    if (aligned[key] == "").any() or (right[key] == "").any():
                        raise PipelineError("key_missing", f"Blank join key {key} is not allowed; clean source keys explicitly first", stage)
                collisions = [c for c in right.columns if c in aligned.columns and c not in keys]
                if collisions:
                    raise PipelineError("field_collision", f"Non-key canonical field collisions in join: {collisions}", stage)
                before = len(aligned)
                try:
                    aligned = aligned.merge(right, on=keys, how=join.get("how", "inner"), validate=join.get("validate"), sort=False)
                except Exception as exc:
                    raise PipelineError("join_validation_failed", f"Join {left_name}+{right_name} failed: {exc}", stage)
                joined_name = f"{joined_name}+{right_name}"
                row_counts[f"after_join_{joined_name}"] = len(aligned)
                if before > 0 and len(aligned) == 0:
                    raise PipelineError("empty_join", f"Join {left_name}+{right_name} produced zero rows", stage)
        aligned.insert(0, "__row_id", [str(i + 1) for i in range(len(aligned))])
        write_csv(aligned, stage_dir / "aligned.csv")
        save_json(stage_dir / "field_mapping.json", {"mappings": mappings, "unmapped_columns_retained_in_snapshots_only": unmapped, "joins": joins})
        save_json(stage_dir / "unit_conversions.json", conversions)
        save_json(stage_dir / "import_summary.json", {"sources": [{k: v for k, v in item.items() if k != "resolved_path"} for item in self.source_info], "row_counts": row_counts, "aligned_rows": len(aligned), "unmapped_columns": unmapped})
        if any(unmapped.values()):
            self.uncertainties.append("Unmapped source columns were preserved only in snapshots and excluded from analysis; see field_mapping.json.")
        return {"status": "success", "rows": {"before": row_counts, "after": len(aligned), "change": "Imported sources, mapped fields/units, then applied explicit validated joins."}, "rules": {"fields": "field_mapping.json", "joins": joins}, "summary": {"aligned_rows": len(aligned), "source_count": len(normalized)}}

    def stage_clean(self):
        stage = "clean"
        stage_dir = self.output / "stages" / DIRS[stage]
        stage_dir.mkdir(parents=True)
        frame = read_csv(self.output / "stages" / DIRS["ingest_align"] / "aligned.csv")
        original = frame.copy(deep=True)
        rules = self.config.get("cleaning", {})
        field_rules = rules.get("fields", {})
        issues = []
        events = [{"operation": "aligned_input", "before": len(frame), "after": len(frame), "removed": 0}]
        quarantine_parts = []

        def log_issue(row, field, category, action, raw, detail):
            issues.append({"row_id": row.get("__row_id"), "field": field, "category": category, "action": action, "raw_value": raw, "detail": detail})

        for field, rule in field_rules.items():
            if field not in frame:
                raise PipelineError("missing_column", f"Cleaning field {field} is absent", stage)
            tokens = set(str(v) for v in rule.get("missing_tokens", [""]))
            mask = frame[field].isin(tokens)
            for _, row in frame[mask].iterrows():
                log_issue(row, field, "missing", rule.get("missing_action", "drop" if rule.get("required") else "flag"), row[field], "Exact configured missing token")
            action = rule.get("missing_action", "drop" if rule.get("required") else "flag")
            if action == "error" and mask.any():
                raise PipelineError("missing_required", f"Required field {field} has {int(mask.sum())} missing values", stage)
            if action == "drop" and mask.any():
                before = len(frame)
                dropped = frame[mask].copy()
                dropped["__quarantine_reason"] = f"missing:{field}"
                quarantine_parts.append(dropped)
                frame = frame[~mask].copy()
                events.append({"operation": f"drop_missing:{field}", "before": before, "after": len(frame), "removed": before - len(frame), "rule": {"tokens": sorted(tokens)}})

        for field, rule in field_rules.items():
            if field not in frame or ("valid_min" not in rule and "valid_max" not in rule and "outlier" not in rule):
                continue
            numeric = pd.to_numeric(frame[field].replace("", np.nan), errors="coerce")
            bad_numeric = frame[field].ne("") & numeric.isna()
            if bad_numeric.any():
                raise PipelineError("type_error", f"Numeric cleaning field {field} contains invalid values", stage)
            if (numeric.notna() & ~np.isfinite(numeric)).any():
                raise PipelineError("non_finite_numeric", f"Numeric cleaning field {field} contains NaN or infinity", stage)
            masks = []
            if "valid_min" in rule:
                masks.append(numeric < float(rule["valid_min"]))
            if "valid_max" in rule:
                masks.append(numeric > float(rule["valid_max"]))
            range_mask = pd.Series(np.logical_or.reduce(masks), index=frame.index) if masks else pd.Series(False, index=frame.index)
            action = rule.get("out_of_range_action", "flag")
            for _, row in frame[range_mask.fillna(False)].iterrows():
                log_issue(row, field, "out_of_range", action, row[field], f"Target-unit inclusive bounds [{rule.get('valid_min')}, {rule.get('valid_max')}]")
            self.apply_quality_mask(frame, quarantine_parts, events, range_mask, field, "out_of_range", action)
            if action == "null":
                frame.loc[range_mask.fillna(False), field] = ""
            outlier = rule.get("outlier")
            if outlier and outlier.get("method") == "iqr":
                k = float(outlier.get("k", 1.5))
                group_by = outlier.get("group_by", [])
                outlier_mask = pd.Series(False, index=frame.index)
                groups = [([], frame)] if not group_by else list(frame.groupby(group_by, dropna=False))
                for _, subset in groups:
                    values = pd.to_numeric(subset[field].replace("", np.nan), errors="coerce").dropna()
                    if len(values) < 4:
                        continue
                    q1, q3 = values.quantile([0.25, 0.75])
                    low, high = q1 - k * (q3 - q1), q3 + k * (q3 - q1)
                    mask = subset.index[(pd.to_numeric(subset[field], errors="coerce") < low) | (pd.to_numeric(subset[field], errors="coerce") > high)]
                    outlier_mask.loc[mask] = True
                out_action = outlier.get("action", "flag")
                for _, row in frame[outlier_mask].iterrows():
                    log_issue(row, field, "iqr_outlier", out_action, row[field], f"IQR k={k}; flag does not delete by default")
                self.apply_quality_mask(frame, quarantine_parts, events, outlier_mask, field, "iqr_outlier", out_action)
                if out_action == "null":
                    frame.loc[outlier_mask, field] = ""

        duplicate_rules = rules.get("duplicates", {})
        keys = duplicate_rules.get("key", [])
        if keys:
            if any(k not in frame for k in keys):
                raise PipelineError("missing_column", f"Duplicate key absent: {keys}", stage)
            scientific = [c for c in original.columns if not c.startswith("__")]
            blank_key = frame[keys].eq("").any(axis=1)
            for _, row in frame[blank_key].iterrows():
                log_issue(row, ",".join(keys), "key_missing", "not_deduplicated", "", "Blank keys are not grouped as duplicates")
            candidates = frame[~blank_key]
            drop_indices = []
            grouped = candidates.groupby(keys, sort=False, dropna=False)
            for key, subset in grouped:
                if len(subset) < 2:
                    continue
                identical = subset[scientific].drop_duplicates().shape[0] == 1
                policy = duplicate_rules.get("identical_policy" if identical else "conflicting_policy", "keep_first" if identical else "error")
                if policy == "error":
                    raise PipelineError("conflicting_duplicates", f"Conflicting duplicate key {key}; explicit policy required", stage)
                if policy == "keep_first":
                    chosen = list(subset.index[1:])
                    reason = "identical_duplicate" if identical else "conflicting_duplicate_keep_first"
                elif policy == "quarantine_all" and not identical:
                    chosen = list(subset.index)
                    reason = "conflicting_duplicate_quarantine_all"
                else:
                    raise PipelineError("invalid_config", f"Unsupported duplicate policy {policy} for key {key}", stage)
                drop_indices.extend(chosen)
                for index in chosen:
                    log_issue(frame.loc[index], ",".join(keys), "duplicate", reason, str(key), f"Policy={policy}; group rows={list(subset['__row_id'])}")
            if drop_indices:
                before = len(frame)
                dropped = frame.loc[sorted(set(drop_indices))].copy()
                dropped["__quarantine_reason"] = "duplicate"
                quarantine_parts.append(dropped)
                frame = frame.drop(index=sorted(set(drop_indices)))
                events.append({"operation": "deduplicate", "before": before, "after": len(frame), "removed": before - len(frame), "rule": duplicate_rules})

        quarantine = pd.concat(quarantine_parts, ignore_index=True) if quarantine_parts else frame.iloc[0:0].copy()
        if "__quarantine_reason" not in quarantine:
            quarantine["__quarantine_reason"] = pd.Series(dtype=str)
        write_csv(frame, stage_dir / "cleaned.csv")
        write_csv(quarantine, stage_dir / "quarantine.csv")
        with (stage_dir / "issues.jsonl").open("w", encoding="utf-8", newline="\n") as handle:
            for issue in issues:
                handle.write(canonical(issue) + "\n")
        categories = {}
        for issue in issues:
            categories[issue["category"]] = categories.get(issue["category"], 0) + 1
        summary = {"input_rows": len(original), "cleaned_rows": len(frame), "quarantined_rows": len(quarantine), "issue_counts": categories, "issues_total": len(issues), "row_events": events, "accounting": {"aligned_rows": len(original), "cleaned_plus_unique_quarantine_rows": len(frame) + len(quarantine.drop_duplicates(subset=["__row_id"])) if "__row_id" in quarantine else len(frame) + len(quarantine)}, "issues_path": "issues.jsonl"}
        if summary["accounting"]["cleaned_plus_unique_quarantine_rows"] != len(original):
            raise PipelineError("row_accounting_error", "Cleaned/quarantine row accounting does not reconcile", stage)
        save_json(stage_dir / "cleaning_summary.json", summary)
        status = "success_with_review" if issues else "success"
        if issues:
            self.uncertainties.append("Flagged and quarantined records require domain review; statistical results use cleaned.csv only.")
        return {"status": status, "rows": {"before": len(original), "after": len(frame), "quarantined": len(quarantine), "events": events}, "rules": rules, "summary": summary}

    @staticmethod
    def apply_quality_mask(frame, quarantine_parts, events, mask, field, category, action):
        mask = pd.Series(mask, index=frame.index).fillna(False)
        if action == "error" and mask.any():
            raise PipelineError("quality_rule_error", f"{field} has {int(mask.sum())} {category} values", "clean")
        if action == "drop" and mask.any():
            before = len(frame)
            dropped = frame[mask].copy()
            dropped["__quarantine_reason"] = f"{category}:{field}"
            quarantine_parts.append(dropped)
            frame.drop(index=mask[mask].index, inplace=True)
            events.append({"operation": f"drop_{category}:{field}", "before": before, "after": len(frame), "removed": before - len(frame)})

    def analysis_values(self, frame, value, group=None):
        numeric = pd.to_numeric(frame[value].replace("", np.nan), errors="coerce")
        if (frame[value].ne("") & numeric.isna()).any():
            raise PipelineError("type_error", f"Analysis value {value} contains non-numeric data", "analyze")
        if (numeric.notna() & ~np.isfinite(numeric)).any():
            raise PipelineError("non_finite_numeric", f"Analysis value {value} contains NaN or infinity; strict analysis requires finite numeric input", "analyze")
        valid = numeric.notna()
        if group:
            valid &= frame[group].ne("")
        subset = frame[valid].copy()
        subset["__numeric_value"] = numeric[valid].astype(float)
        return subset

    def stage_analyze(self):
        stage = "analyze"
        stage_dir = self.output / "stages" / DIRS[stage]
        stage_dir.mkdir(parents=True)
        cleaned_path = self.output / "stages" / DIRS["clean"] / "cleaned.csv"
        frame = read_csv(cleaned_path)
        analysis = self.config.get("analysis", {})
        value = analysis.get("value")
        group = analysis.get("group")
        if not value or value not in frame:
            raise PipelineError("invalid_config", f"analysis.value must name an aligned column; got {value}", stage)
        if group and group not in frame:
            raise PipelineError("invalid_config", f"analysis.group column absent: {group}", stage)
        alpha = float(analysis.get("alpha", 0.05))
        if not 0 < alpha < 1:
            raise PipelineError("invalid_config", "alpha must be between 0 and 1", stage)
        subset = self.analysis_values(frame, value, group)
        groups = sorted(subset[group].unique().tolist()) if group else []
        descriptive = {"overall": describe(subset["__numeric_value"], alpha), "by_group": {name: describe(subset.loc[subset[group] == name, "__numeric_value"], alpha) for name in groups}, "excluded_missing_or_group_rows": len(frame) - len(subset)}
        inference = {"status": "not_requested" if not group else "pending", "design": analysis.get("design", "unknown"), "alpha": alpha}
        uncertainties = list(self.uncertainties)
        assumptions = {}
        if group:
            design = analysis.get("design", "unknown")
            arrays = [subset.loc[subset[group] == name, "__numeric_value"].to_numpy(float) for name in groups]
            if design not in ("independent", "paired"):
                inference = {"status": "not_performed", "reason": "Design is unknown; declare independent or paired only when supported by the study design.", "design": design}
                uncertainties.append("No inferential test: experimental independence/pairing could not be established from the data alone.")
            elif design == "paired":
                pair_id = analysis.get("pair_id")
                if not pair_id or pair_id not in frame:
                    inference = {"status": "not_performed", "reason": "Paired design requires analysis.pair_id."}
                    uncertainties.append("Paired inference unavailable: no valid pair identifier.")
                elif len(groups) != 2:
                    inference = {"status": "not_performed", "reason": "This first version supports paired inference only for exactly two conditions."}
                    uncertainties.append("Multi-condition repeated-measures inference not performed; descriptive results remain available.")
                else:
                    wide = subset.pivot_table(index=pair_id, columns=group, values="__numeric_value", aggfunc="size")
                    complete = wide.dropna()
                    complete = complete[(complete[groups] == 1).all(axis=1)]
                    if len(complete) < 3:
                        inference = {"status": "not_performed", "reason": "Fewer than three complete unique pairs."}
                        uncertainties.append("Paired inference unavailable due to insufficient complete pairs.")
                    else:
                        values = subset.pivot(index=pair_id, columns=group, values="__numeric_value").loc[complete.index, groups]
                        difference = values[groups[0]] - values[groups[1]]
                        shapiro_p = float(stats.shapiro(difference).pvalue) if len(difference) >= 3 else None
                        assumptions["difference_shapiro_p"] = shapiro_p
                        if np.allclose(difference, 0):
                            inference = {"status": "not_performed", "reason": "All paired differences are zero; paired t and Wilcoxon inference are undefined."}
                            uncertainties.append("Zero paired differences prevent the configured inference.")
                        elif shapiro_p is not None and shapiro_p > alpha and np.std(difference, ddof=1) > 0:
                            result = stats.ttest_rel(values[groups[0]], values[groups[1]])
                            effect = float(np.mean(difference) / np.std(difference, ddof=1))
                            inference = p_record("paired_t", result.statistic, result.pvalue, groups=groups, pairs=len(difference), effect_size={"name": "Cohen dz", "value": effect}, mean_difference=float(np.mean(difference)), mean_difference_ci95=mean_ci(difference, alpha))
                        else:
                            result = stats.wilcoxon(difference)
                            inference = p_record("wilcoxon_signed_rank", result.statistic, result.pvalue, groups=groups, pairs=len(difference), median_difference=float(np.median(difference)))
                        if inference.get("status") != "not_performed":
                            inference["status"] = "performed"
                        inference["complete_pairs"] = len(difference)
                        inference["excluded_incomplete_pair_ids"] = int(len(wide) - len(complete))
            elif len(groups) < 2 or any(len(a) < 2 for a in arrays):
                inference = {"status": "not_performed", "reason": "Need at least two groups with two observations each."}
                uncertainties.append("Inference not performed because group sample size is insufficient.")
            else:
                normality = {name: (float(stats.shapiro(a).pvalue) if 3 <= len(a) <= 5000 and np.std(a) > 0 else None) for name, a in zip(groups, arrays)}
                normal = all(p is not None and p > alpha for p in normality.values())
                levene_p = float(stats.levene(*arrays).pvalue) if any(np.std(a) > 0 for a in arrays) else None
                assumptions = {"shapiro_p_by_group": normality, "levene_p": levene_p, "interpretation": "Auto uses normality only as a diagnostic with the declared design; small samples limit diagnostic power."}
                requested = analysis.get("test", "auto")
                if len(groups) == 2:
                    if requested == "auto":
                        method = "student_t" if normal and levene_p is not None and levene_p > alpha else ("welch_t" if normal else "mann_whitney")
                    else:
                        method = requested
                    a, b = arrays
                    if method in ("student_t", "welch_t") and float(np.var(a, ddof=1) / len(a) + np.var(b, ddof=1) / len(b)) == 0:
                        inference = {"status": "not_performed", "reason": "Zero standard error makes the requested two-group t statistic/interval undefined."}
                        uncertainties.append("Zero within-group variance prevented the requested t inference.")
                    elif method in ("student_t", "welch_t"):
                        equal = method == "student_t"
                        result = stats.ttest_ind(a, b, equal_var=equal)
                        difference = float(np.mean(a) - np.mean(b))
                        na, nb = len(a), len(b)
                        var_a, var_b = float(np.var(a, ddof=1)), float(np.var(b, ddof=1))
                        pooled_sd = np.sqrt(((na-1)*var_a+(nb-1)*var_b)/(na+nb-2))
                        if equal:
                            # Student's equal-variance interval uses the pooled SD,
                            # not Welch's separate-variance standard error.
                            df = na + nb - 2
                            se = float(pooled_sd * np.sqrt(1/na + 1/nb))
                        else:
                            se = float(np.sqrt(var_a/na + var_b/nb))
                            df = float((var_a/na + var_b/nb)**2 / ((var_a/na)**2/(na-1) + (var_b/nb)**2/(nb-1)))
                        ci = (difference + np.array([-1, 1]) * stats.t.ppf(1-alpha/2, df) * se).tolist()
                        effect = float(difference / pooled_sd) if pooled_sd > 0 else None
                        inference = p_record("student_independent_t" if equal else "welch_independent_t", result.statistic, result.pvalue, groups=groups, n=[na, nb], degrees_of_freedom=df, mean_difference=difference, mean_difference_ci95=ci, effect_size={"name": "Cohen d (pooled SD)", "value": effect})
                    elif method == "mann_whitney":
                        result = stats.mannwhitneyu(a, b, alternative="two-sided", method="auto")
                        effect = float(2 * result.statistic / (len(a)*len(b)) - 1)
                        rng = np.random.default_rng(int(analysis.get("bootstrap_seed", 20261230)))
                        boot = []
                        for _ in range(int(analysis.get("bootstrap_iterations", 1000))):
                            aa = rng.choice(a, len(a), replace=True)
                            bb = rng.choice(b, len(b), replace=True)
                            u = stats.mannwhitneyu(aa, bb, alternative="two-sided", method="asymptotic").statistic
                            boot.append(2*u/(len(a)*len(b))-1)
                        inference = p_record("mann_whitney_u", result.statistic, result.pvalue, groups=groups, n=[len(a), len(b)], effect_size={"name": "rank_biserial_correlation", "value": effect, "bootstrap_percentile_ci95": np.quantile(boot, [0.025, 0.975]).tolist(), "bootstrap_iterations": len(boot), "bootstrap_seed": int(analysis.get("bootstrap_seed", 20261230))})
                    else:
                        raise PipelineError("invalid_config", f"Unsupported two-group test {method}", stage)
                    if inference.get("status") != "not_performed":
                        inference["status"] = "performed"
                else:
                    if requested == "auto":
                        method = "anova" if normal and levene_p is not None and levene_p > alpha else "kruskal"
                    else:
                        method = requested
                    if method == "anova" and len(np.unique(np.concatenate(arrays))) == 1:
                        inference = {"status": "not_performed", "reason": "All values are identical; ANOVA statistic is undefined."}
                        uncertainties.append("Zero overall variance prevented ANOVA inference.")
                    elif method == "anova":
                        result = stats.f_oneway(*arrays)
                        grand = np.concatenate(arrays).mean()
                        ss_between = sum(len(a)*(a.mean()-grand)**2 for a in arrays)
                        ss_total = sum(((a-grand)**2).sum() for a in arrays)
                        eta = float(ss_between/ss_total) if ss_total > 0 else None
                        inference = p_record("one_way_anova", result.statistic, result.pvalue, groups=groups, n=[len(a) for a in arrays], degrees_of_freedom=[len(groups)-1, sum(len(a) for a in arrays)-len(groups)], effect_size={"name": "eta_squared", "value": eta})
                    elif method == "kruskal":
                        if all(np.std(a) == 0 for a in arrays) and len(np.unique(np.concatenate(arrays))) == 1:
                            inference = {"status": "not_performed", "reason": "All values are identical; Kruskal test is undefined."}
                            uncertainties.append("Zero overall variance prevented omnibus inference.")
                        else:
                            result = stats.kruskal(*arrays)
                            n_total = sum(len(a) for a in arrays)
                            epsilon = float((result.statistic-len(groups)+1)/(n_total-len(groups))) if n_total > len(groups) else None
                            inference = p_record("kruskal_wallis", result.statistic, result.pvalue, groups=groups, n=[len(a) for a in arrays], degrees_of_freedom=len(groups)-1, effect_size={"name": "epsilon_squared", "value": epsilon})
                            inference["status"] = "performed"
                    else:
                        raise PipelineError("invalid_config", f"Unsupported multi-group test {method}; use anova/kruskal/auto. Welch ANOVA is not silently approximated.", stage)
                    if "test" in inference:
                        inference["status"] = "performed"
                    if analysis.get("posthoc") and inference.get("status") == "performed":
                        pairwise = []
                        for i in range(len(groups)):
                            for j in range(i+1, len(groups)):
                                test = stats.ttest_ind(arrays[i], arrays[j], equal_var=False) if method == "anova" else stats.mannwhitneyu(arrays[i], arrays[j], alternative="two-sided")
                                pairwise.append({"groups": [groups[i], groups[j]], "test": "welch_t" if method == "anova" else "mann_whitney_u", "statistic": float(test.statistic), "raw_p": float(test.pvalue)})
                        adjusted = holm_adjust([p["raw_p"] for p in pairwise])
                        for item, adjusted_p in zip(pairwise, adjusted):
                            item["holm_p"] = adjusted_p
                        inference["posthoc_holm"] = pairwise
                if inference.get("status") == "pending":
                    inference["status"] = "performed"
        inference["assumptions"] = assumptions
        inference.setdefault("design", analysis.get("design", "unknown"))
        inference.setdefault("alpha", alpha)
        ratio = analysis.get("ratio")
        ratio_result = None
        if ratio:
            numerator, denominator = ratio.get("numerator"), ratio.get("denominator")
            if numerator not in frame or denominator not in frame:
                raise PipelineError("missing_column", "Ratio numerator/denominator absent", stage)
            num = pd.to_numeric(frame[numerator].replace("", np.nan), errors="coerce")
            den = pd.to_numeric(frame[denominator].replace("", np.nan), errors="coerce")
            if (num.notna() & ~np.isfinite(num)).any() or (den.notna() & ~np.isfinite(den)).any():
                raise PipelineError("non_finite_numeric", f"Ratio {ratio.get('name', 'ratio')} contains NaN or infinity", stage)
            num = num.dropna()
            den = den.dropna()
            aggregation = ratio.get("aggregation", "mean")
            den_value = float(den.mean() if aggregation == "mean" else den.sum())
            num_value = float(num.mean() if aggregation == "mean" else num.sum())
            if den_value == 0:
                raise PipelineError("division_by_zero", f"Ratio {ratio.get('name', 'ratio')} denominator is zero after {aggregation} aggregation", stage, "Correct the denominator or remove the ratio request; resume from the clean checkpoint.")
            ratio_result = {"name": ratio.get("name", "ratio"), "numerator": numerator, "denominator": denominator, "aggregation": aggregation, "numerator_value": num_value, "denominator_value": den_value, "value": num_value/den_value}
        import_summary = load_json(self.output / "stages" / DIRS["ingest_align"] / "import_summary.json")
        cleaning_summary = load_json(self.output / "stages" / DIRS["clean"] / "cleaning_summary.json")
        if inference.get("status") == "not_performed":
            uncertainties.append(inference.get("reason", "Inference was not performed."))
        if not len(subset):
            uncertainties.append("No valid numeric observations; descriptive and inferential content is limited.")
        result = {
            "schema_version": "1.0",
            "pipeline_version": PIPELINE_VERSION,
            "case_id": self.case["case_id"],
            "sources": import_summary["sources"],
            "source_evidence": {"field_mapping": f"stages/{DIRS['ingest_align']}/field_mapping.json", "unit_conversions": f"stages/{DIRS['ingest_align']}/unit_conversions.json", "snapshots": f"stages/{DIRS['ingest_align']}/snapshots"},
            "quality": cleaning_summary,
            "analysis_design": {"value_field": value, "group_field": group, "design": analysis.get("design", "unknown"), "alpha": alpha, "test_request": analysis.get("test", "auto")},
            "descriptive": descriptive,
            "inference": inference,
            "ratio": ratio_result,
            "uncertainty": sorted(set(uncertainties)),
            "change_records": {"issues": f"stages/{DIRS['clean']}/issues.jsonl", "quarantine": f"stages/{DIRS['clean']}/quarantine.csv", "issue_counts": cleaning_summary["issue_counts"], "row_events": cleaning_summary["row_events"]},
            "artifacts": {"cleaned_data": f"stages/{DIRS['clean']}/cleaned.csv", "analysis": f"stages/{DIRS['analyze']}/analysis.json"},
        }
        save_json(stage_dir / "analysis.json", result)
        status = "success_with_limitations" if inference.get("status") == "not_performed" or not len(subset) else "success"
        return {"status": status, "rows": {"before": len(frame), "after": len(frame), "analysis_numeric_rows": len(subset), "change": "No row deletion; missing numeric/group values excluded only from applicable statistics."}, "rules": analysis, "summary": {"groups": groups, "inference_status": inference.get("status")}}

    def stage_visualize(self):
        stage = "visualize"
        stage_dir = self.output / "stages" / DIRS[stage]
        stage_dir.mkdir(parents=True)
        results = load_json(self.output / "stages" / DIRS["analyze"] / "analysis.json")
        frame = read_csv(self.output / "stages" / DIRS["clean"] / "cleaned.csv")
        analysis = self.config.get("analysis", {})
        plot = analysis.get("plot", {})
        value, group = analysis["value"], analysis.get("group")
        subset = self.analysis_values(frame, value, group)
        figures = []
        if len(subset):
            kind = plot.get("kind", "auto")
            if kind == "auto":
                kind = "grouped_box" if group else "histogram"
            figure_id = "figure_1"
            if kind == "grouped_box":
                if not group:
                    raise PipelineError("invalid_config", "grouped_box needs analysis.group", stage)
                groups = sorted(subset[group].unique().tolist())
                data = [{"group": name, "values": subset.loc[subset[group] == name, "__numeric_value"].astype(float).tolist(), "row_ids": subset.loc[subset[group] == name, "__row_id"].tolist()} for name in groups]
            elif kind == "histogram":
                data = [{"group": "all", "values": subset["__numeric_value"].astype(float).tolist(), "row_ids": subset["__row_id"].tolist()}]
            else:
                raise PipelineError("invalid_config", f"Unsupported plot kind {kind}; use auto/grouped_box/histogram", stage)
            figures = [{"id": figure_id, "kind": kind, "title": plot.get("title", value), "x_label": group or value, "y_label": plot.get("y_label", value), "aggregation": "individual cleaned observations; no hidden aggregation", "data": data, "statistics_reference": "descriptive.by_group" if group else "descriptive.overall"}]
        else:
            results["uncertainty"] = sorted(set(results["uncertainty"] + ["No figure generated because there are no valid numeric observations."]))
        results["figures"] = figures
        results_path = stage_dir / "results.json"
        save_json(results_path, results)
        # Render from the structured JSON on disk, not from a separate plotting data structure.
        results = load_json(results_path)
        for figure in results["figures"]:
            svg = stage_dir / f"{figure['id']}.svg"
            png = stage_dir / f"{figure['id']}.png"
            fig, ax = plt.subplots(figsize=(7.2, 4.8), constrained_layout=True)
            groups = figure["data"]
            arrays = [item["values"] for item in groups]
            labels = [item["group"] for item in groups]
            if figure["kind"] == "grouped_box":
                ax.boxplot(arrays, tick_labels=labels, showmeans=False)
                rng = np.random.default_rng(20261230)
                for index, values in enumerate(arrays, 1):
                    x = index + rng.uniform(-0.07, 0.07, len(values))
                    ax.scatter(x, values, s=22, alpha=0.75, color="#245b8a", zorder=3)
            else:
                ax.hist(arrays[0], bins=plot.get("bins", 10), color="#70a288", edgecolor="black")
            ax.set_title(figure["title"])
            ax.set_xlabel(figure["x_label"])
            ax.set_ylabel(figure["y_label"])
            ax.grid(axis="y", alpha=0.2)
            fig.savefig(svg, format="svg", metadata={"Date": None})
            fig.savefig(png, format="png", dpi=160, metadata={"Software": "checkpointed-pipeline"})
            plt.close(fig)
            data_hash = digest_text(figure["data"])
            text = svg.read_text(encoding="utf-8")
            text = text.replace("<svg ", f"<svg data-figure-id=\"{figure['id']}\" data-figure-data-sha256=\"{data_hash}\" ", 1)
            text = f"<!-- FIGURE_DATA_SHA256:{data_hash} -->\n" + text
            write_text(svg, text)
            figure["data_sha256"] = data_hash
            figure["artifacts"] = [artifact_record(self.output, svg), artifact_record(self.output, png)]
            figure["caption"] = f"{figure['title']}; n={sum(len(item['values']) for item in figure['data'])} cleaned numeric observations. Points and distribution use exactly the embedded figure data."
        results["artifacts"]["results"] = f"stages/{DIRS['visualize']}/results.json"
        save_json(results_path, results)
        return {"status": "success" if figures else "success_with_limitations", "rows": {"before": len(frame), "after": len(frame), "plotted_numeric_rows": len(subset), "change": "No rows changed; figure data are valid numeric cleaned observations."}, "rules": plot, "summary": {"figure_count": len(figures), "figure_data_sha256": [f.get("data_sha256") for f in figures]}}

    @staticmethod
    def format_number(value):
        if value is None:
            return "not available"
        if isinstance(value, bool):
            return str(value)
        if isinstance(value, (int, float)):
            return f"{value:.6g}"
        return str(value)

    def render_report(self, results):
        lines = [f"# {self.config.get('report', {}).get('title', 'Scientific data analysis')}", "", f"- Case ID: `{results['case_id']}`", "- Provenance: this report is generated automatically from `results.json`; no scientific number is manually backfilled.", f"- Analysis field: `{results['analysis_design']['value_field']}`; grouping: `{results['analysis_design']['group_field']}`; declared design: `{results['analysis_design']['design']}`.", "", "## Source and row accounting", "", "| Source | Type | Configured path | SHA-256 |", "|---|---|---|---|"]
        for source in results["sources"]:
            lines.append(f"| {source['name']} | {source['type']} | `{source['configured_path']}` | `{source['sha256']}` |")
        quality = results["quality"]
        lines.extend(["", "| Quality metric | Value |", "|---|---:|", f"| Aligned input rows | {quality['input_rows']} |", f"| Cleaned rows | {quality['cleaned_rows']} |", f"| Quarantined rows (including any repeated quarantine events) | {quality['quarantined_rows']} |", f"| Logged field/row issues | {quality['issues_total']} |", "", "### Row-changing operations", "", "| Operation | Before | After | Removed |", "|---|---:|---:|---:|"])
        for event in quality["row_events"]:
            lines.append(f"| {event['operation']} | {event['before']} | {event['after']} | {event['removed']} |")
        lines.extend(["", "## Descriptive statistics", "", "Values are calculated on valid numeric observations in cleaned.csv; means and intervals use the canonical target unit.", "", "| Group | n | Mean | SD | Median | Q1 | Q3 | Min | Max | Mean 95% CI |", "|---|---:|---:|---:|---:|---:|---:|---:|---:|---|"])
        rows = [("Overall", results["descriptive"]["overall"])] + list(results["descriptive"]["by_group"].items())
        for name, item in rows:
            ci = item["mean_ci95"]
            lines.append(f"| {name} | {item['n']} | {self.format_number(item['mean'])} | {self.format_number(item['sd'])} | {self.format_number(item['median'])} | {self.format_number(item['q1'])} | {self.format_number(item['q3'])} | {self.format_number(item['min'])} | {self.format_number(item['max'])} | [{self.format_number(ci[0])}, {self.format_number(ci[1])}] |")
        inference = results["inference"]
        lines.extend(["", "## Inference and assumptions", "", f"- Status: **{inference.get('status')}**; declared design: **{inference.get('design')}**; alpha: **{self.format_number(inference.get('alpha'))}**."])
        if inference.get("test"):
            lines.append(f"- Selected test: **{inference['test']}**; statistic = **{self.format_number(inference.get('statistic'))}**; two-sided p = **{self.format_number(inference.get('p_value'))}**.")
        if inference.get("reason"):
            lines.append(f"- Reason no inference was performed: {inference['reason']}")
        effect = inference.get("effect_size")
        if effect:
            lines.append(f"- Effect size: {effect.get('name')} = **{self.format_number(effect.get('value'))}**.")
        if inference.get("mean_difference") is not None:
            lines.append(f"- Mean difference ({inference['groups'][0]} minus {inference['groups'][1]}) = **{self.format_number(inference['mean_difference'])}**, 95% CI [{self.format_number(inference['mean_difference_ci95'][0])}, {self.format_number(inference['mean_difference_ci95'][1])}].")
        assumptions = inference.get("assumptions", {})
        if assumptions.get("shapiro_p_by_group"):
            lines.append("- Shapiro diagnostic p values: " + ", ".join(f"{k}={self.format_number(v)}" for k, v in assumptions["shapiro_p_by_group"].items()) + ".")
        if assumptions.get("levene_p") is not None:
            lines.append(f"- Levene variance diagnostic p = **{self.format_number(assumptions['levene_p'])}**.")
        if inference.get("posthoc_holm"):
            lines.extend(["", "| Pairwise comparison | Test | Raw p | Holm-adjusted p |", "|---|---|---:|---:|"])
            for item in inference["posthoc_holm"]:
                lines.append(f"| {item['groups'][0]} vs {item['groups'][1]} | {item['test']} | {self.format_number(item['raw_p'])} | {self.format_number(item['holm_p'])} |")
        lines.extend(["", "Statistical significance does not establish practical importance. Independence or pairing is a study-design assertion, not something the tables prove.", "", "## Figures", ""])
        if not results["figures"]:
            lines.append("No figure was generated because no valid numeric observations were available.")
        for figure in results["figures"]:
            svg = next(a["path"] for a in figure["artifacts"] if a["path"].endswith(".svg"))
            lines.extend([f"### {figure['title']}", "", f"![{figure['title']}]({svg})", "", figure["caption"], "", f"Structured figure-data SHA-256: `{figure['data_sha256']}`."])
        lines.extend(["", "## Uncertainty, changes, and reproducibility", ""])
        if results["uncertainty"]:
            lines.extend(f"- {item}" for item in results["uncertainty"])
        else:
            lines.append("- No additional limitation was triggered by the configured rules; this is not proof of absence of scientific uncertainty.")
        lines.extend(["", f"Change evidence: `{results['change_records']['issues']}` and `{results['change_records']['quarantine']}`. Cleaning issue counts: `{canonical(results['change_records']['issue_counts'])}`.", "", "Each checkpoint records input/output hashes, rules, row counts, and status. Resume copies only the valid contiguous prefix into a new output directory and re-executes the first invalid or missing stage plus all downstream stages.", "", "This is a computational analysis of the supplied tables, not an official benchmark result or proof of scientific external validity.", ""])
        return "\n".join(lines)

    def checkpoint_summaries(self):
        summaries = []
        for stage, cp in self.checkpoints.items():
            entry = {"stage": stage, "status": cp["status"], "checkpoint": f"checkpoints/{DIRS[stage]}.json", "rows": cp.get("rows")}
            if stage == "report":
                # The report checkpoint hashes result.json, so putting its mutable
                # file hash back into result.json would be circular. Expose a stable
                # content digest without the two root bindings; manifest.json binds
                # the final checkpoint bytes.
                content = {k: v for k, v in cp.items() if k not in ("root_result_sha256", "root_report_sha256")}
                entry["sha256"] = digest_text(content)
                entry["hash_scope"] = "canonical checkpoint content excluding root bindings; final file bytes are bound by manifest.json"
            else:
                entry["sha256"] = sha256(self.checkpoint_path(stage))
            summaries.append(entry)
        return summaries

    def write_provisional_result(self, status, uncertainties, failure=None):
        if not self.case:
            return
        uncertainties = sorted(set(self.uncertainties + uncertainties))
        template = build_template(self.case)
        context = {
            "case_id": self.case["case_id"], "status": status, "run_status": status,
            "sources": [{k: v for k, v in item.items() if k != "resolved_path"} for item in self.source_info],
            "source_locations": [{k: v for k, v in item.items() if k != "resolved_path"} for item in self.source_info],
            "uncertainty": uncertainties, "uncertainties": uncertainties, "limitations": uncertainties,
            "change_records": [], "changes": [], "checkpoints": self.checkpoint_summaries(),
            "failure": failure, "error": failure,
        }
        for path in required_paths(self.case["output_contract"]):
            leaf = path.rsplit(".", 1)[-1]
            if path == "case_id" or leaf in context:
                set_path(template, path, self.case["case_id"] if path == "case_id" else context[leaf])
        template["case_id"] = self.case["case_id"]
        template.update({
            "pipeline_version": PIPELINE_VERSION,
            "provisional": True,
            "status": status,
            "sources": context["sources"],
            "uncertainty": uncertainties,
            "change_records": [],
            "checkpoints": self.checkpoint_summaries(),
        })
        if failure is not None:
            template["failure"] = failure
        save_json(self.output / "result.json", template)

    def final_result(self, results, report_path, status):
        result = build_template(self.case)
        quality = results["quality"]
        stats_obj = {"descriptive": results["descriptive"], "inference": results["inference"], "ratio": results.get("ratio"), "structured_results": results["artifacts"]["results"]}
        changes = [{"issues": results["change_records"]["issues"], "quarantine": results["change_records"]["quarantine"], "issue_counts": results["change_records"]["issue_counts"], "row_events": results["change_records"]["row_events"]}]
        common = {
            "case_id": self.case["case_id"], "status": status, "run_status": status,
            "cleaned_data": results["artifacts"]["cleaned_data"], "cleaned_table": results["artifacts"]["cleaned_data"],
            "statistics": stats_obj, "statistical_results": stats_obj, "analysis": stats_obj,
            "figures": results["figures"], "figure": results["figures"], "visualizations": results["figures"],
            "report": report_path, "report_path": report_path,
            "sources": results["sources"], "source_locations": results["sources"], "provenance": results["source_evidence"],
            "uncertainty": results["uncertainty"], "uncertainties": results["uncertainty"], "limitations": results["uncertainty"],
            "change_records": changes, "changes": changes,
            "checkpoints": self.checkpoint_summaries(),
            "quality": {"input_rows": quality["input_rows"], "output_rows": quality["cleaned_rows"], "details": quality},
            "input_rows": quality["input_rows"], "output_rows": quality["cleaned_rows"], "cleaned_rows": quality["cleaned_rows"],
            "results": results["artifacts"]["results"], "structured_results": results["artifacts"]["results"],
        }
        for path in required_paths(self.case["output_contract"]):
            leaf = path.rsplit(".", 1)[-1]
            if path == "case_id":
                set_path(result, path, self.case["case_id"])
            elif leaf in common:
                set_path(result, path, common[leaf])
        result["case_id"] = self.case["case_id"]
        result.update({"pipeline_version": PIPELINE_VERSION, "provisional": False, "status": status, "sources": results["sources"], "uncertainty": results["uncertainty"], "change_records": changes, "checkpoints": self.checkpoint_summaries(), "artifacts": results["artifacts"]})
        errors = validate(self.case, result)
        if errors:
            raise PipelineError("contract_error", "; ".join(errors), "report")
        return result

    def stage_report(self):
        stage = "report"
        results_path = self.output / "stages" / DIRS["visualize"] / "results.json"
        results = load_json(results_path)
        report_text = self.render_report(results)
        report_path = self.output / "report.md"
        write_text(report_path, report_text)
        statuses = [cp["status"] for cp in self.checkpoints.values()]
        status = "success_with_limitations" if any(s in ("success_with_limitations", "success_with_review") for s in statuses) or results["uncertainty"] else "success"
        # Report checkpoint is written after result.json so its hash can be included in the checkpoint.
        report_stage_dir = self.output / "stages" / DIRS[stage]
        report_stage_dir.mkdir(parents=True)
        shutil.copyfile(report_path, report_stage_dir / "report.md")
        provisional = self.final_result(results, "report.md", status)
        save_json(self.output / "result.json", provisional)
        # Rebuild now that all five checkpoint summaries will be exposed by the final manifest.
        return {"status": status, "rows": {"before": results["quality"]["cleaned_rows"], "after": results["quality"]["cleaned_rows"], "change": "Report only; no data rows changed."}, "rules": self.config.get("report", {}), "summary": {"report": "report.md", "result": "result.json", "contract_paths": required_paths(self.case["output_contract"])}}

    def run(self):
        try:
            self.initialize()
            for stage in STAGES:
                if stage in self.checkpoints:
                    continue
                self.current_stage = stage
                try:
                    result = getattr(self, f"stage_{stage.split('_')[0] if stage != 'ingest_align' else 'ingest'}")()
                except PipelineError as error:
                    if not error.stage:
                        error.stage = stage
                    raise
                self.complete_stage(stage, result["status"], result["rows"], result["rules"], result.get("summary"))
            self.status = self.checkpoints["report"]["status"]
            self.write_run_state()
            # The report-stage result already contains all checkpoint records except its own; add it without changing report science.
            result_path = self.output / "result.json"
            final = load_json(result_path)
            final["checkpoints"] = self.checkpoint_summaries()
            save_json(result_path, final)
            errors = validate(self.case, final)
            if errors:
                raise PipelineError("contract_error", "; ".join(errors), "report")
            report_checkpoint = self.checkpoints["report"]
            report_checkpoint["root_result_sha256"] = sha256(result_path)
            report_checkpoint["root_report_sha256"] = sha256(self.output / "report.md")
            save_json(self.checkpoint_path("report"), report_checkpoint)
            manifest = {"pipeline_version": PIPELINE_VERSION, "case_id": self.case["case_id"], "status": self.status, "environment": self.environment, "reused_stages": self.reused, "executed_stages": self.executed, "artifacts": [artifact_record(self.output, p) for p in sorted(self.output.rglob("*")) if p.is_file() and p.name != "manifest.json" and not p.name.endswith(".tmp")]}
            save_json(self.output / "manifest.json", manifest)
            print(json.dumps({"status": self.status, "output": str(self.output), "result": str(result_path), "reused_stages": self.reused, "executed_stages": self.executed}, ensure_ascii=False))
            return 0
        except Exception as caught:
            error = caught if isinstance(caught, PipelineError) else PipelineError("unexpected_error", repr(caught), self.current_stage)
            if not self.output_owned:
                print("PIPELINE_FAILED: " + error.category + ": " + error.message, file=sys.stderr)
                print("PIPELINE_FAILURE_JSON: " + canonical({"status": "failed", **error.record(), "output_published_as_partial": False}), file=sys.stderr)
                return 1
            self.status = "failed"
            self.fail_stage(self.current_stage or "ingest_align", error)
            partial = bool(self.checkpoints)
            final_status = "partial" if partial else "failed"
            self.status = final_status
            uncertainty = [f"{error.category}: {error.message}", "Run stopped at the identified stage; no later stage is claimed successful."]
            self.write_provisional_result(final_status, uncertainty, error.record())
            self.write_run_state()
            print("PIPELINE_FAILED: " + error.category + ": " + error.message, file=sys.stderr)
            print("PIPELINE_FAILURE_JSON: " + canonical({"status": final_status, **error.record(), "completed_valid_stages": list(self.checkpoints), "output_published_as_partial": True}), file=sys.stderr)
            return 1


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--config", required=True, help="UTF-8 pipeline JSON; relative inputs resolve from its directory")
    parser.add_argument("--case", required=True, help="Actual case.json with case_id and output_contract")
    parser.add_argument("--output", required=True, help="New output directory; existing paths are refused")
    parser.add_argument("--resume-from", help="Earlier run directory; reuse only its valid matching checkpoint prefix")
    args = parser.parse_args()
    try:
        runner = Runner(args)
        return runner.run()
    except PipelineError as error:
        print("PIPELINE_FAILED: " + error.category + ": " + error.message, file=sys.stderr)
        print("PIPELINE_FAILURE_JSON: " + canonical({"status": "failed", **error.record(), "output_published_as_partial": False}), file=sys.stderr)
        return 1
    except Exception as error:
        print("PIPELINE_FAILED: unexpected_error: " + repr(error), file=sys.stderr)
        print("PIPELINE_FAILURE_JSON: " + canonical({"status": "failed", "category": "unexpected_error", "message": repr(error)}), file=sys.stderr)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
