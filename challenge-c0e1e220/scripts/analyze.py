#!/usr/bin/env python3
"""Run a declarative, deterministic statistical-analysis work order.

Example (paths are resolved from the loaded Skill directory by the caller):
  python scripts/analyze.py --case case.json --workorder workorder.json --output run

The output directory must not exist.  Progress and failure JSON are written as
early as possible.  Input databases are opened read-only and no input is changed.
"""
from __future__ import annotations

import argparse
import csv
import hashlib
import itertools
import json
import math
import platform
import shutil
import sqlite3
import sys
from pathlib import Path
from xml.sax.saxutils import escape

import numpy as np

# Resolve sibling modules relative to this loaded script, never a personal path.
SCRIPT_DIR = Path(__file__).resolve().parent
if str(SCRIPT_DIR) not in sys.path:
    sys.path.insert(0, str(SCRIPT_DIR))

import stats_core as sc
from result_contract import (automatic_value, build_template, has_child_fields,
                             path_descriptors, required_paths, set_path, unresolved_paths, write_json)


class AnalysisError(Exception):
    def __init__(self, category: str, message: str, hint: str):
        super().__init__(message)
        self.category = category
        self.message = message
        self.hint = hint


def fail(category, message, hint):
    raise AnalysisError(category, message, hint)


def load_json(path: Path):
    try:
        return json.loads(path.read_text(encoding="utf-8-sig"))
    except FileNotFoundError:
        fail("input_not_found", f"JSON file not found: {path}", "Check the actual case material list and path.")
    except (UnicodeError, json.JSONDecodeError) as exc:
        fail("input_corrupt", f"Cannot decode JSON {path}: {exc}", "Repair the export; do not replace malformed content with guesses.")


def sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for block in iter(lambda: handle.read(1024 * 1024), b""):
            digest.update(block)
    return digest.hexdigest()


def read_csv(path: Path):
    try:
        with path.open("r", encoding="utf-8-sig", newline="") as handle:
            reader = csv.DictReader(handle, strict=True)
            if reader.fieldnames is None:
                fail("input_corrupt", "CSV has no header", "Provide a header row with unique field names.")
            headers = reader.fieldnames
            if len(headers) != len(set(headers)) or any(name is None or name == "" for name in headers):
                fail("input_corrupt", "CSV headers are empty or duplicated", "Repair the header before analysis.")
            rows = []
            for line_number, row in enumerate(reader, start=2):
                if None in row or any(value is None for value in row.values()):
                    fail("input_corrupt", f"CSV row width differs from header near line {line_number}",
                         "Re-export the complete rectangular table; do not silently skip the row.")
                row["__source_row"] = line_number - 1
                rows.append(row)
            return headers, rows
    except FileNotFoundError:
        fail("input_not_found", f"Input CSV not found: {path}", "Check the work-order path relative to the work-order file.")
    except (UnicodeError, csv.Error) as exc:
        fail("input_corrupt", f"Cannot parse CSV {path}: {exc}", "Use the actual encoding and a rectangular UTF-8 export.")


def read_json_records(path: Path):
    value = load_json(path)
    if isinstance(value, dict) and "records" in value:
        value = value["records"]
    if not isinstance(value, list) or any(not isinstance(row, dict) for row in value):
        fail("input_corrupt", "JSON input must be an object array or {'records': object array}",
             "Export records without changing field semantics.")
    headers = []
    for row in value:
        for name in row:
            if name not in headers:
                headers.append(name)
    if not headers and value:
        fail("input_corrupt", "JSON records have no fields", "Provide named value and group fields.")
    rows = []
    for index, source in enumerate(value, start=1):
        row = {name: source.get(name) for name in headers}
        row["__source_row"] = index
        rows.append(row)
    return headers, rows


def read_sqlite(path: Path, table):
    if not isinstance(table, str) or not table:
        fail("invalid_workorder", "SQLite input requires a table name", "Name an actual table after inspecting the database schema.")
    if not path.exists():
        fail("database_failure", f"SQLite database not found: {path}", "Check the mounted database path and permissions.")
    connection = None
    try:
        connection = sqlite3.connect(path.resolve().as_uri() + "?mode=ro", uri=True)
        connection.row_factory = sqlite3.Row
        exists = connection.execute("SELECT name FROM sqlite_master WHERE type='table' AND name=?", (table,)).fetchone()
        if exists is None:
            fail("database_failure", f"SQLite table does not exist: {table}", "Inspect sqlite_master and correct the explicit table name.")
        quoted = '"' + table.replace('"', '""') + '"'
        cursor = connection.execute(f"SELECT * FROM {quoted}")
        headers = [item[0] for item in cursor.description]
        rows = []
        for index, record in enumerate(cursor, start=1):
            row = dict(record)
            row["__source_row"] = index
            rows.append(row)
        return headers, rows
    except sqlite3.Error as exc:
        fail("database_failure", f"Read-only SQLite query failed: {exc}", "Check database integrity, table name and read permission; no query result is invented.")
    finally:
        if connection is not None:
            connection.close()


def read_input(workorder: dict, workorder_path: Path):
    source = workorder.get("input")
    if not isinstance(source, dict):
        fail("invalid_workorder", "input must be an object", "Declare input.path and input.format=csv/json/sqlite.")
    relative = source.get("path")
    fmt = source.get("format")
    if not isinstance(relative, str) or not relative:
        fail("invalid_workorder", "input.path is required", "Point to the actual data file.")
    path = Path(relative)
    if not path.is_absolute():
        path = workorder_path.parent / path
    path = path.resolve()
    if fmt == "csv":
        headers, rows = read_csv(path)
    elif fmt == "json":
        headers, rows = read_json_records(path)
    elif fmt == "sqlite":
        headers, rows = read_sqlite(path, source.get("table"))
    else:
        fail("invalid_workorder", "input.format must be csv, json or sqlite", "Select the actual source format explicitly.")
    return path, fmt, headers, rows


def validate_workorder(order: dict):
    if not isinstance(order, dict):
        fail("invalid_workorder", "Work order must be a JSON object", "Use the documented schema_version 1.0 interface.")
    if order.get("schema_version") != "1.0":
        fail("invalid_workorder", "schema_version must be '1.0'", "Do not guess fields from another interface version.")
    for name in ("value_column", "group_column", "design", "unit"):
        if name not in order:
            fail("invalid_workorder", f"Missing required work-order field: {name}", "Read the data dictionary and declare the field explicitly.")
    if order["design"] not in ("independent", "paired"):
        fail("invalid_workorder", "design must be independent or paired", "Do not infer pairing from similar row counts.")
    if order["design"] == "paired" and not order.get("pair_id_column"):
        fail("invalid_workorder", "Paired design requires pair_id_column", "Declare the subject/block identifier linking repeated measurements.")
    unit = order.get("unit")
    unknown = {"unknown", "unk", "?", "n/a", "na", "none", "null", "未知", "单位不明", "不明"}
    if not isinstance(unit, str) or not unit.strip() or unit.strip().casefold() in unknown:
        fail("unit_unknown", "The measurement unit is missing or explicitly unknown",
             "Confirm the unit from the actual data dictionary before computing descriptive or inferential statistics.")
    alpha = order.get("alpha", 0.05)
    if isinstance(alpha, bool) or not isinstance(alpha, (int, float)) or not 0.0 < float(alpha) < 1.0:
        fail("invalid_workorder", "alpha must be a number strictly between 0 and 1", "Declare the decision threshold before analysis.")
    if order.get("objective", "auto") not in ("auto", "descriptive", "inferential"):
        fail("invalid_workorder", "objective must be auto, descriptive or inferential", "Use descriptive only when no group comparison is requested.")
    if order.get("exact_duplicate_policy", "error") not in ("error", "keep_first"):
        fail("invalid_workorder", "exact_duplicate_policy must be error or keep_first", "Keep identical rows only when the work order explicitly authorizes it.")
    if order.get("outlier_policy", "flag") not in ("flag", "exclude"):
        fail("invalid_workorder", "outlier_policy must be flag or exclude", "IQR outliers are flags by default, never silently deleted.")
    tokens = order.get("missing_tokens", ["", "NA", "N/A", "null", "None", "NaN"])
    if not isinstance(tokens, list) or any(not isinstance(token, str) for token in tokens):
        fail("invalid_workorder", "missing_tokens must be a string array", "Register only tokens supported by the actual data dictionary; numeric sentinels require explicit conversion rules.")
    group_order = order.get("group_order")
    if group_order is not None and (not isinstance(group_order, list) or len(group_order) != len(set(map(str, group_order)))):
        fail("invalid_workorder", "group_order must be a unique array", "Use explicit order to define effect direction.")


def is_missing(value, tokens) -> bool:
    return value is None or (isinstance(value, str) and value.strip() in tokens)


def parse_number(value):
    if isinstance(value, bool):
        raise ValueError("Boolean is not a measurement")
    if isinstance(value, (int, float)):
        number = float(value)
    elif isinstance(value, str):
        stripped = value.strip()
        if not stripped:
            raise ValueError("Empty measurement")
        number = float(stripped)
    else:
        raise ValueError("Non-scalar measurement")
    if not math.isfinite(number):
        raise ArithmeticError("Non-finite measurement")
    return number


def raw_key(row, headers):
    return json.dumps({name: row.get(name) for name in headers}, ensure_ascii=False, sort_keys=True, default=str)


def issue(rows, source_row, field, category, action, raw_value, detail):
    rows.append({"source_row": source_row, "field": field, "category": category, "action": action,
                 "raw_value": "" if raw_value is None else str(raw_value), "detail": detail})


def clean_rows(order, headers, rows):
    tokens = order.get("missing_tokens", ["", "NA", "N/A", "null", "None", "NaN"])
    value_column, group_column = order["value_column"], order["group_column"]
    pair_column = order.get("pair_id_column")
    required = [value_column, group_column] + ([pair_column] if pair_column else [])
    for name in required:
        if name not in headers:
            fail("missing_column", f"Required column is absent: {name}", "Compare the work order with the actual data dictionary and header.")
    issues = []
    excluded = []
    kept = []
    seen = {}
    duplicate_count = 0
    missing_by_field = {name: 0 for name in headers}
    for row in rows:
        for name in headers:
            if is_missing(row.get(name), tokens):
                missing_by_field[name] += 1
        key = raw_key(row, headers)
        if key in seen:
            duplicate_count += 1
            if order.get("exact_duplicate_policy", "error") == "error":
                fail("duplicate_records", f"Exact duplicate source row {row['__source_row']} duplicates row {seen[key]}",
                     "Confirm whether this is a repeated export or a genuine observation; set keep_first only for authorized duplicate removal.")
            excluded.append({**row, "__exclusion_reason": "exact_duplicate_keep_first"})
            issue(issues, row["__source_row"], "__row__", "exact_duplicate", "excluded", "", f"kept first source row {seen[key]}")
            continue
        seen[key] = row["__source_row"]
        missing_fields = [name for name in required if is_missing(row.get(name), tokens)]
        if missing_fields:
            excluded.append({**row, "__exclusion_reason": "required_field_missing"})
            for name in missing_fields:
                issue(issues, row["__source_row"], name, "missing", "excluded", row.get(name), "required analysis field is missing; no imputation")
            continue
        try:
            value = parse_number(row.get(value_column))
        except ArithmeticError:
            excluded.append({**row, "__exclusion_reason": "non_finite_value"})
            issue(issues, row["__source_row"], value_column, "non_finite", "excluded", row.get(value_column), "infinity/NaN is not analyzed as a number")
            continue
        except (ValueError, TypeError) as exc:
            excluded.append({**row, "__exclusion_reason": "invalid_numeric_value"})
            issue(issues, row["__source_row"], value_column, "invalid_numeric", "excluded", row.get(value_column), str(exc))
            continue
        clean = dict(row)
        clean["__value"] = value
        clean["__group"] = str(row.get(group_column))
        clean["__pair_id"] = str(row.get(pair_column)) if pair_column else ""
        kept.append(clean)
    if not kept:
        fail("insufficient_sample", "No valid analysis rows remain after declared cleaning", "Check required columns, missing tokens and numeric export types.")
    observed_groups = sorted(set(row["__group"] for row in kept))
    configured_order = order.get("group_order")
    if configured_order is None:
        group_order = observed_groups
        order_note = "Observed labels sorted lexicographically; declare group_order to control direction."
    else:
        group_order = [str(x) for x in configured_order]
        missing = sorted(set(observed_groups) - set(group_order))
        extra = sorted(set(group_order) - set(observed_groups))
        if missing or extra:
            fail("invalid_workorder", f"group_order does not match observed groups; omitted={missing}, absent={extra}",
                 "Correct labels from actual values; do not silently drop groups.")
        order_note = "Explicit work-order group_order defines subtraction direction."
    outliers = []
    outlier_flag_count = 0
    for group in group_order:
        members = [row for row in kept if row["__group"] == group]
        values = [row["__value"] for row in members]
        if not values:
            continue
        q1, q3 = sc.quantile(values, 0.25), sc.quantile(values, 0.75)
        iqr = q3 - q1
        lower, upper = q1 - 1.5 * iqr, q3 + 1.5 * iqr
        for row in members:
            is_outlier = row["__value"] < lower or row["__value"] > upper
            row["__outlier"] = is_outlier
            if is_outlier:
                outlier_flag_count += 1
                outliers.append(row["__source_row"])
                action = "excluded" if order.get("outlier_policy", "flag") == "exclude" else "flagged_retained"
                issue(issues, row["__source_row"], value_column, "tukey_1_5_iqr_outlier", action, row.get(value_column),
                      f"group={group}; fences=[{lower},{upper}]")
    if order.get("outlier_policy", "flag") == "exclude":
        outlier_set = set(outliers)
        for row in kept:
            if row["__source_row"] in outlier_set:
                excluded.append({**row, "__exclusion_reason": "tukey_outlier_explicit_exclusion"})
        kept = [row for row in kept if row["__source_row"] not in outlier_set]
    incomplete_pair_rows = 0
    paired_matrix = None
    pair_ids = []
    if order["design"] == "paired":
        by_pair = {}
        for row in kept:
            by_pair.setdefault(row["__pair_id"], {}) .setdefault(row["__group"], []).append(row)
        complete_rows = []
        matrix_rows = []
        for pair_id in sorted(by_pair):
            conditions = by_pair[pair_id]
            if any(len(conditions.get(group, [])) != 1 for group in group_order):
                if any(len(conditions.get(group, [])) > 1 for group in group_order):
                    fail("paired_structure", f"Pair {pair_id!r} has duplicate/conflicting condition records",
                         "Resolve the true repeated-measure key; do not average or choose a record arbitrarily.")
                incomplete_pair_rows += sum(len(records) for records in conditions.values())
                for records in conditions.values():
                    for row in records:
                        excluded.append({**row, "__exclusion_reason": "incomplete_pair"})
                        issue(issues, row["__source_row"], pair_column, "incomplete_pair", "excluded", row.get(pair_column),
                              "complete-case paired analysis requires exactly one observation per declared condition")
                continue
            pair_ids.append(pair_id)
            matrix_rows.append([conditions[group][0]["__value"] for group in group_order])
            complete_rows.extend(conditions[group][0] for group in group_order)
        kept = complete_rows
        paired_matrix = matrix_rows
    group_values = {group: [row["__value"] for row in kept if row["__group"] == group] for group in group_order}
    if any(len(values) == 0 for values in group_values.values()):
        fail("insufficient_sample", "At least one declared group has no usable observations after cleaning", "Review exclusion counts and repair source data rather than imputing a group.")
    quality = {
        "input_rows": len(rows),
        "analyzed_rows": len(kept),
        "excluded_rows": len(excluded),
        "exact_duplicate_rows_excluded": duplicate_count,
        "required_missing_or_invalid_rows_excluded": sum(1 for row in excluded if row["__exclusion_reason"] in
            ("required_field_missing", "invalid_numeric_value", "non_finite_value")),
        "outlier_rows_flagged": outlier_flag_count,
        "outlier_rows_excluded": sum(1 for row in excluded if row["__exclusion_reason"] == "tukey_outlier_explicit_exclusion"),
        "incomplete_pair_rows_excluded": incomplete_pair_rows,
        "missing_by_raw_field_before_exclusions": missing_by_field,
        "row_reconciliation": len(rows) == len(kept) + len(excluded),
        "duplicate_policy": order.get("exact_duplicate_policy", "error"),
        "outlier_policy": order.get("outlier_policy", "flag"),
        "missing_policy": "exclude only rows missing required design/value fields; no imputation",
        "outlier_rule": "within-group Tukey 1.5*IQR fences using linear quantiles",
        "group_order_note": order_note,
    }
    if not quality["row_reconciliation"]:
        fail("internal_reconciliation", "Input rows do not equal analyzed plus excluded rows", "Inspect issues.csv and failure.json; do not publish a success result.")
    return kept, excluded, issues, quality, group_order, group_values, pair_ids, paired_matrix


def check_analysis_preconditions(order, group_order, group_values, paired_matrix):
    objective = order.get("objective", "auto")
    group_count = len(group_order)
    if objective == "inferential" and group_count < 2:
        fail("insufficient_groups", "Inferential comparison requires at least two groups", "Use objective=descriptive only for a genuine one-group description task.")
    if objective == "descriptive" and group_count < 1:
        fail("insufficient_groups", "No groups available", "Provide observed records.")
    for group, values in group_values.items():
        if len(values) < 2:
            fail("insufficient_sample", f"Group {group!r} has fewer than two analyzed observations", "Do not calculate a standard deviation, test or interval from n < 2.")
        if sc.variance(values) == 0.0:
            fail("zero_variance", f"Group/condition {group!r} has zero sample variance", "Confirm measurement precision and data extraction; no parametric or rank test is forced through zero variance.")
    if order["design"] == "paired":
        if paired_matrix is None or len(paired_matrix) < 2:
            fail("insufficient_sample", "Fewer than two complete pairs remain", "Repair pair identifiers or collect complete pairs; do not treat unpaired rows as independent.")
        if group_count >= 2:
            for i, j in itertools.combinations(range(group_count), 2):
                differences = [row[i] - row[j] for row in paired_matrix]
                if sc.variance(differences) == 0.0:
                    fail("zero_variance", f"Paired differences for {group_order[i]!r} minus {group_order[j]!r} have zero variance",
                         "Confirm whether all differences are truly constant; no t or signed-rank result is fabricated.")


def normality_map(names, vectors, alpha):
    return {name: sc.normaltest(values, alpha) for name, values in zip(names, vectors)}


def pairwise_independent(group_order, group_values, kind, alpha):
    comparisons = []
    pairs = list(itertools.combinations(range(len(group_order)), 2))
    family_alpha = alpha / len(pairs) if pairs else alpha
    for i, j in pairs:
        first, second = group_order[i], group_order[j]
        x, y = group_values[first], group_values[second]
        if kind == "mann":
            result = sc.mann_whitney(x, y, family_alpha)
        else:
            result = sc.t_test_independent(x, y, equal_var=(kind == "student"), alpha=family_alpha)
        comparisons.append({"group_first": first, "group_second": second, **result,
                            "p_value_raw": result["p_value"],
                            "simultaneous_interval_note": f"estimate/effect intervals use Bonferroni alpha/{len(pairs)}; Holm adjusts p values"})
    return sc.holm_adjust(comparisons) if comparisons else []


def pairwise_paired(group_order, matrix, kind, alpha):
    comparisons = []
    pairs = list(itertools.combinations(range(len(group_order)), 2))
    family_alpha = alpha / len(pairs) if pairs else alpha
    for i, j in pairs:
        differences = [row[i] - row[j] for row in matrix]
        if kind == "wilcoxon":
            result = sc.wilcoxon_signed(differences, family_alpha)
        else:
            result = sc.paired_t(differences, family_alpha)
        comparisons.append({"condition_first": group_order[i], "condition_second": group_order[j], **result,
                            "p_value_raw": result["p_value"],
                            "simultaneous_interval_note": f"estimate/effect intervals use Bonferroni alpha/{len(pairs)}; Holm adjusts p values"})
    return sc.holm_adjust(comparisons) if comparisons else []


def analyze_statistics(order, group_order, group_values, pair_ids, paired_matrix):
    alpha = float(order.get("alpha", 0.05))
    objective = order.get("objective", "auto")
    descriptive = {"unit": order["unit"], "groups": {group: sc.describe(group_values[group], alpha) for group in group_order}}
    assumptions = {"alpha": alpha,
                   "decision_rule": "D'Agostino-Pearson K2 requires n>=8; p<=alpha or unavailable selects ranks. Brown-Forsythe p<=alpha selects unequal-variance methods. Tests are diagnostics, not proof of assumptions.",
                   "normality": {}, "variance_homogeneity": None, "paired_differences_normality": {}}
    inference = None
    comparisons = []
    selection = {"objective": objective, "design": order["design"], "group_count": len(group_order),
                 "reason": "Descriptive-only work order; no inferential test requested."}
    if objective == "descriptive" or (objective == "auto" and len(group_order) == 1):
        return descriptive, assumptions, selection, inference, comparisons
    if order["design"] == "independent":
        vectors = [group_values[group] for group in group_order]
        assumptions["normality"] = normality_map(group_order, vectors, alpha)
        assumptions["variance_homogeneity"] = sc.levene(vectors, alpha)
        normal = all(item["status"] == "computed" and item["p_value"] > alpha for item in assumptions["normality"].values())
        equal = assumptions["variance_homogeneity"].get("p_value") is not None and assumptions["variance_homogeneity"]["p_value"] > alpha
        if not normal:
            kind = "mann"
            selection["reason"] = "At least one normality diagnostic is significant or unavailable; rank-based method selected by the declared rule."
        elif not equal:
            kind = "welch"
            selection["reason"] = ("Normality diagnostics did not reject, but Brown-Forsythe was unavailable; unequal-variance fallback selected without claiming heteroscedasticity was proven."
                                   if assumptions["variance_homogeneity"].get("p_value") is None else
                                   "Normality diagnostics did not reject, but Brown-Forsythe rejected variance homogeneity; unequal-variance method selected.")
        else:
            kind = "student"
            selection["reason"] = "Normality and variance diagnostics did not reject under the declared rule; equal-variance parametric method selected."
        if len(group_order) == 2:
            if kind == "mann":
                inference = sc.mann_whitney(vectors[0], vectors[1], alpha)
            else:
                inference = sc.t_test_independent(vectors[0], vectors[1], equal_var=(kind == "student"), alpha=alpha)
        else:
            if kind == "mann":
                inference = sc.kruskal(vectors)
            elif kind == "welch":
                inference = sc.welch_anova(vectors, alpha)
            else:
                inference = sc.anova_oneway(vectors)
            comparisons = pairwise_independent(group_order, group_values, kind, alpha)
        selection["method"] = inference["method"]
    else:
        matrix = paired_matrix
        if len(group_order) == 2:
            differences = [row[0] - row[1] for row in matrix]
            assumptions["paired_differences_normality"] = {"first_minus_second": sc.normaltest(differences, alpha)}
            diagnostic = assumptions["paired_differences_normality"]["first_minus_second"]
            normal = diagnostic["status"] == "computed" and diagnostic["p_value"] > alpha
            kind = "paired_t" if normal else "wilcoxon"
            inference = sc.paired_t(differences, alpha) if normal else sc.wilcoxon_signed(differences, alpha)
            selection["reason"] = ("Paired-difference normality diagnostic did not reject; paired t selected." if normal else
                                   "Paired-difference normality diagnostic rejected or was unavailable; signed-rank method selected.")
        else:
            names, difference_vectors = [], []
            for i, j in itertools.combinations(range(len(group_order)), 2):
                names.append(f"{group_order[i]} - {group_order[j]}")
                difference_vectors.append([row[i] - row[j] for row in matrix])
            assumptions["paired_differences_normality"] = normality_map(names, difference_vectors, alpha)
            normal = all(item["status"] == "computed" and item["p_value"] > alpha for item in assumptions["paired_differences_normality"].values())
            kind = "paired_t" if normal else "wilcoxon"
            inference = sc.repeated_anova(matrix, alpha) if normal else sc.friedman(matrix)
            comparisons = pairwise_paired(group_order, matrix, kind, alpha)
            selection["reason"] = ("All pairwise-difference normality diagnostics passed; repeated-measures ANOVA with Greenhouse-Geisser correction selected." if normal else
                                   "At least one pairwise-difference normality diagnostic rejected or was unavailable; Friedman rank method selected.")
        selection["method"] = inference["method"]
        selection["complete_pairs"] = len(pair_ids)
    return descriptive, assumptions, selection, inference, comparisons


def fmt(value):
    if value is None:
        return "未计算"
    if isinstance(value, float):
        return f"{value:.10g}"
    return str(value)


def interpretation_text(inference, comparisons, alpha, quality, unit):
    if inference is None:
        return ["本次仅进行描述统计，不作总体差异推断。", f"所有统计量单位均为工单声明的 {unit}；该单位仍需与原始数据字典核对。"]
    p = inference.get("p_value")
    df = inference.get("df", inference.get("df_uncorrected"))
    sentences = [f"按工单预设规则采用 {inference['method']}；统计量={fmt(inference.get('statistic'))}，自由度={fmt(df)}，p={fmt(p)}。"]
    if p is not None:
        if p <= alpha:
            sentences.append(f"在 α={alpha:g} 的预设阈值下，结果提供反对相应零假设的统计证据；这不是“证明有效”，也不自动证明因果关系。")
        else:
            sentences.append(f"在 α={alpha:g} 下未观察到足够反对零假设的统计证据；这不等于证明各组完全相同或等效。")
    if inference.get("estimate") is not None:
        ci = inference.get("estimate_ci") or {}
        if ci:
            sentence = f"{inference.get('estimate_name')}={fmt(inference['estimate'])} {unit}，区间=[{fmt(ci.get('lower'))}, {fmt(ci.get('upper'))}] {unit}；区间量化估计不确定性，不是个体观测范围。"
            if ci.get("achieved_confidence_level") is not None:
                sentence += f" 离散精确分布下实际覆盖为 {fmt(ci['achieved_confidence_level'])}。"
            sentences.append(sentence)
        else:
            sentences.append(f"{inference.get('estimate_name')}={fmt(inference['estimate'])} {unit}；请求水平的精确区间不可用：{inference.get('estimate_ci_reason', '未说明原因')}")
    effect = inference.get("effect_size")
    if effect is not None:
        sentences.append(f"效应量为 {effect.get('name')}={fmt(effect.get('value'))}；方向与估计口径须一起解读。")
    if inference.get("effect_sizes"):
        sentences.append("多组效应量：" + "；".join(f"{item['name']}={fmt(item['value'])}" for item in inference["effect_sizes"]) + "。")
    if comparisons:
        significant = sum(item.get("p_value_holm", 1.0) <= alpha for item in comparisons)
        sentences.append(f"共进行 {len(comparisons)} 个事后两两比较，Holm 校正后 {significant} 个达到预设阈值；区间采用 Bonferroni 家族水平，不能把未校正区间当成多重校正区间。")
    if quality["outlier_rows_flagged"]:
        sentences.append(f"识别到 {quality['outlier_rows_flagged']} 条组内 IQR 异常候选；实际处置为 {quality['outlier_policy']}，结论需结合测量记录进行敏感性核查。")
    sentences.append("统计显著不等同于科研/临床重要；实际意义仍需领域最小重要差异、研究设计、偏倚和外部有效性证据。")
    return sentences


def make_report(analysis):
    lines = ["# 统计分析与结果解读报告", ""]
    if analysis.get("synthetic"):
        lines += ["> **SYNTHETIC / 合成数据验证：本报告不是官方案例结果。**", ""]
    lines += ["## 输入、设计与口径", "",
              f"- case_id：`{analysis['case_id']}`",
              f"- 来源：`{analysis['input']['path']}`；SHA-256：`{analysis['input']['sha256']}`",
              f"- 格式：{analysis['input']['format']}；输入行数：{analysis['quality']['input_rows']}",
              f"- 设计：{analysis['design']['type']}；值字段：`{analysis['design']['value_column']}`；分组字段：`{analysis['design']['group_column']}`",
              f"- 组及顺序：{', '.join(analysis['design']['groups'])}；单位：{analysis['design']['unit']}",
              f"- 行对账：输入 {analysis['quality']['input_rows']} = 分析 {analysis['quality']['analyzed_rows']} + 排除 {analysis['quality']['excluded_rows']}。",
              "", "## 清洗与质量检查", "",
              f"- 精确重复排除：{analysis['quality']['exact_duplicate_rows_excluded']}；缺失/非法数值排除：{analysis['quality']['required_missing_or_invalid_rows_excluded']}。",
              f"- IQR 异常候选：{analysis['quality']['outlier_rows_flagged']}；异常排除：{analysis['quality']['outlier_rows_excluded']}；不完整配对排除：{analysis['quality']['incomplete_pair_rows_excluded']}。",
              f"- 缺失策略：{analysis['quality']['missing_policy']}；异常策略：{analysis['quality']['outlier_policy']}。",
              "- 原始快照、逐行排除记录和分析后记录分别见 `snapshot/`、`issues.csv`/`excluded.csv`、`cleaned.csv`。",
              "", "## 描述统计", "",
              f"单位均为 {analysis['design']['unit']}；SD 和方差采用样本分母 n-1；Q1/Q3 使用线性分位数。", "",
              f"| 组 | n | 均值 | 样本SD | 中位数 | Q1 | Q3 | 最小 | 最大 | 均值{100 * (1 - analysis['assumptions']['alpha']):g}%CI |", "|---|---:|---:|---:|---:|---:|---:|---:|---:|---|"]
    for group, item in analysis["descriptive"]["groups"].items():
        ci = item["mean_ci"]
        lines.append(f"| {group} | {item['n']} | {fmt(item['mean'])} | {fmt(item['sample_sd'])} | {fmt(item['median'])} | {fmt(item['q1_linear'])} | {fmt(item['q3_linear'])} | {fmt(item['minimum'])} | {fmt(item['maximum'])} | [{fmt(ci['lower'])}, {fmt(ci['upper'])}] |")
    lines += ["", "## 假设检查与方法选择", "", analysis["assumptions"]["decision_rule"], ""]
    for name, item in {**analysis["assumptions"].get("normality", {}), **analysis["assumptions"].get("paired_differences_normality", {})}.items():
        lines.append(f"- 正态性 `{name}`：{item['status']}，K2={fmt(item.get('statistic'))}，p={fmt(item.get('p_value'))}。")
    variance = analysis["assumptions"].get("variance_homogeneity")
    if variance:
        lines.append(f"- 方差齐性：{variance['method']}，F={fmt(variance.get('statistic'))}，df={fmt(variance.get('df'))}，p={fmt(variance.get('p_value'))}。")
    lines += ["", f"**方法选择依据：** {analysis['method_selection']['reason']}", ""]
    inference = analysis.get("inference")
    if inference:
        lines += ["## 推断统计、效应量与区间", "", "```json",
                  json.dumps(inference, ensure_ascii=False, indent=2, allow_nan=False), "```", ""]
    if analysis.get("post_hoc_comparisons"):
        lines += ["## 多重比较", "", "| 第一组 | 第二组 | 方法 | 原始p | Holm p | 估计 | 同时区间下限 | 同时区间上限 |", "|---|---|---|---:|---:|---:|---:|---:|"]
        for item in analysis["post_hoc_comparisons"]:
            first = item.get("group_first", item.get("condition_first"))
            second = item.get("group_second", item.get("condition_second"))
            ci = item.get("estimate_ci") or {}
            lines.append(f"| {first} | {second} | {item['method']} | {fmt(item['p_value_raw'])} | {fmt(item['p_value_holm'])} | {fmt(item.get('estimate'))} | {fmt(ci.get('lower'))} | {fmt(ci.get('upper'))} |")
        lines.append("")
    lines += ["## 科研意义解释", ""] + ["- " + text for text in analysis["interpretation"]]
    lines += ["", "## 图表选择", "", f"- `{analysis['visualization']['path']}`：{analysis['visualization']['reason']}",
              "- 图件用于检查分布和配对结构，不用视觉判断替代正式假设检查。", "", "## 不确定性与限制", ""]
    lines += ["- " + item for item in analysis["uncertainties"] + analysis["limitations"]]
    lines += ["", "## 复算", "", "使用随附工单和 `code/analyze.py`；运行依赖与产物哈希见 `run_manifest.json`。全流程无随机抽样、无随机种子。", ""]
    return "\n".join(lines)


def make_svg(analysis, group_values, pair_ids, paired_matrix):
    width, height = 920, 540
    left, right, top, bottom = 90, 35, 60, 80
    plot_w, plot_h = width - left - right, height - top - bottom
    groups = analysis["design"]["groups"]
    values = [value for group in groups for value in group_values[group]]
    minimum, maximum = min(values), max(values)
    padding = (maximum - minimum) * 0.08
    minimum -= padding
    maximum += padding
    def y(value):
        return top + (maximum - value) / (maximum - minimum) * plot_h
    def x(index):
        return left + (index + 0.5) * plot_w / len(groups)
    title = "SYNTHETIC paired measurements" if analysis.get("synthetic") and analysis["design"]["type"] == "paired" else \
            "SYNTHETIC group distributions" if analysis.get("synthetic") else \
            "Paired measurements" if analysis["design"]["type"] == "paired" else "Group distributions"
    parts = [f'<svg xmlns="http://www.w3.org/2000/svg" width="{width}" height="{height}" viewBox="0 0 {width} {height}" data-synthetic="{str(bool(analysis.get("synthetic"))).lower()}">',
             '<rect width="100%" height="100%" fill="white"/>',
             f'<text x="{width/2}" y="30" text-anchor="middle" font-family="Arial,sans-serif" font-size="20">{escape(title)}</text>']
    for tick in np.linspace(minimum, maximum, 6):
        yy = y(float(tick))
        parts.append(f'<line x1="{left}" y1="{yy:.3f}" x2="{width-right}" y2="{yy:.3f}" stroke="#dddddd"/>')
        parts.append(f'<text x="{left-10}" y="{yy+4:.3f}" text-anchor="end" font-family="Arial,sans-serif" font-size="12">{float(tick):.5g}</text>')
    parts.append(f'<line x1="{left}" y1="{top}" x2="{left}" y2="{height-bottom}" stroke="#333333"/>')
    parts.append(f'<line x1="{left}" y1="{height-bottom}" x2="{width-right}" y2="{height-bottom}" stroke="#333333"/>')
    parts.append(f'<text x="20" y="{height/2}" transform="rotate(-90 20 {height/2})" text-anchor="middle" font-family="Arial,sans-serif" font-size="14">{escape(analysis["design"]["value_column"])} ({escape(analysis["design"]["unit"])})</text>')
    for index, group in enumerate(groups):
        parts.append(f'<text x="{x(index):.3f}" y="{height-bottom+28}" text-anchor="middle" font-family="Arial,sans-serif" font-size="14">{escape(group)}</text>')
    if analysis["design"]["type"] == "paired":
        colors = ["#4878a8", "#ee854a", "#6acc64", "#d65f5f", "#956cb4", "#8c613c"]
        for row_index, row in enumerate(paired_matrix):
            color = colors[row_index % len(colors)]
            points = " ".join(f"{x(i):.3f},{y(value):.3f}" for i, value in enumerate(row))
            parts.append(f'<polyline points="{points}" fill="none" stroke="{color}" stroke-opacity="0.55" stroke-width="1.5"/>')
            for i, value in enumerate(row):
                parts.append(f'<circle cx="{x(i):.3f}" cy="{y(value):.3f}" r="3" fill="{color}" fill-opacity="0.75"/>')
    else:
        for index, group in enumerate(groups):
            values = sorted(group_values[group])
            q1, med, q3 = sc.quantile(values, .25), sc.median(values), sc.quantile(values, .75)
            box_w = min(110.0, plot_w / len(groups) * .45)
            parts.append(f'<rect x="{x(index)-box_w/2:.3f}" y="{y(q3):.3f}" width="{box_w:.3f}" height="{max(1.0,y(q1)-y(q3)):.3f}" fill="#9ecae1" stroke="#31708e"/>')
            parts.append(f'<line x1="{x(index)-box_w/2:.3f}" y1="{y(med):.3f}" x2="{x(index)+box_w/2:.3f}" y2="{y(med):.3f}" stroke="#b2182b" stroke-width="2"/>')
            parts.append(f'<line x1="{x(index):.3f}" y1="{y(min(values)):.3f}" x2="{x(index):.3f}" y2="{y(max(values)):.3f}" stroke="#31708e"/>')
            for point_index, value in enumerate(values):
                offset = ((point_index % 7) - 3) * 7
                parts.append(f'<circle cx="{x(index)+offset:.3f}" cy="{y(value):.3f}" r="3.2" fill="#222222" fill-opacity="0.65"/>')
    parts.append(f'<text x="{width/2}" y="{height-12}" text-anchor="middle" font-family="Arial,sans-serif" font-size="12">Points are deterministic; no jitter RNG. Box lines: Q1/median/Q3; vertical line: observed range.</text>')
    parts.append("</svg>")
    return "\n".join(parts) + "\n"


def write_table(path, headers, rows):
    with path.open("w", encoding="utf-8", newline="") as handle:
        writer = csv.DictWriter(handle, fieldnames=headers, extrasaction="ignore")
        writer.writeheader()
        for row in rows:
            writer.writerow({name: "" if row.get(name) is None else row.get(name) for name in headers})


def source_record(analysis):
    return {"path": analysis["input"]["path"], "sha256": analysis["input"]["sha256"],
            "format": analysis["input"]["format"], "workorder": "snapshot/workorder.json"}


def automatic_result(case, analysis, artifact_names):
    result = build_template(case)
    paths = required_paths(case["output_contract"], include_optional=True)
    descriptors = path_descriptors(case["output_contract"], include_optional=True)
    source = source_record(analysis) if "input" in analysis else {}
    uncertainties = analysis.get("uncertainties", []) + analysis.get("limitations", [])
    changes = analysis.get("change_records", [])
    source_list = [source] if source else []
    mapping = {
        "status": analysis.get("status", "failed"), "run_status": analysis.get("status", "failed"),
        "sources": source_list, "source_locations": source_list,
        "uncertainty": uncertainties, "uncertainties": uncertainties, "limitations": uncertainties,
        "change_records": changes, "changes": changes, "artifacts": artifact_names,
        "cleaned_table": "cleaned.csv", "cleaned_csv": "cleaned.csv", "cleaned_data": "cleaned.csv",
        "analysis_report": "report.md", "quality_report": "quality_report.json",
        "code": "code/analyze.py", "code_artifact": "code/analyze.py",
        "visualization": "plot.svg", "plot": "plot.svg", "figure": "plot.svg",
        "statistics": analysis, "statistical_results": analysis, "analysis_result": analysis,
        "exceptions": ([analysis["failure"]] if isinstance(analysis.get("failure"), dict)
                       else analysis.get("failure", [])),
    }
    for path in paths:
        if path == "case_id" or has_child_fields(descriptors[path]):
            continue
        leaf = path.rsplit(".", 1)[-1]
        if leaf in mapping:
            mapped = automatic_value(mapping[leaf], descriptors[path], path)
            if mapped is not None:
                set_path(result, path, mapped)
    unresolved = unresolved_paths(case, result)
    unresolved_optional = unresolved_paths(case, result, optional=True)
    result["case_id"] = case["case_id"]
    if "status" not in result:
        result["status"] = analysis.get("status", "failed")
    result["analysis"] = analysis
    result["_contract"] = {"unresolved_fields": unresolved, "unresolved_optional_fields": unresolved_optional,
                           "note": "Unknown fields are null, never semantically guessed. Required unknowns need explicit mapping; optional unknowns remain preserved as null."}
    if "failure" in analysis:
        result["failure"] = analysis["failure"]
    return result


def change_records(quality):
    return [
        {"rule": "exact_duplicate_policy", "value": quality["duplicate_policy"], "rows_excluded": quality["exact_duplicate_rows_excluded"]},
        {"rule": "required missing/non-finite/invalid numeric exclusion; no imputation", "rows_excluded": quality["required_missing_or_invalid_rows_excluded"]},
        {"rule": quality["outlier_rule"], "policy": quality["outlier_policy"], "rows_flagged": quality["outlier_rows_flagged"], "rows_excluded": quality["outlier_rows_excluded"]},
        {"rule": "complete-case paired records", "rows_excluded": quality["incomplete_pair_rows_excluded"]},
    ]


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--case", required=True, help="Actual case.json; output_contract is never assumed")
    parser.add_argument("--workorder", required=True, help="Declarative JSON work order")
    parser.add_argument("--output", required=True, help="New output directory; existing paths are refused")
    args = parser.parse_args()
    output = Path(args.output)
    if output.exists() and (not output.is_dir() or any(output.iterdir())):
        print(f"ANALYSIS_FAILED: output_exists: refusing to overwrite non-empty output {output}", file=sys.stderr)
        return 2
    try:
        output.mkdir(parents=True, exist_ok=True)
    except OSError as exc:
        print(f"ANALYSIS_FAILED: output_not_writable: {exc}", file=sys.stderr)
        return 2
    case_path = Path(args.case).resolve()
    workorder_path = Path(args.workorder).resolve()
    analysis = {"schema_version": "1.0", "status": "in_progress", "synthetic": False,
                "case_id": None, "uncertainties": [], "limitations": [], "change_records": []}
    case = None
    try:
        case = load_json(case_path)
        if not isinstance(case, dict) or "case_id" not in case or "output_contract" not in case:
            fail("invalid_case", "case.json must contain case_id and output_contract", "Read the actual case and preserve its original fields; no default contract is invented.")
        analysis["case_id"] = case["case_id"]
        write_json(output / "analysis.json", analysis)
        write_json(output / "result.json", automatic_result(case, analysis, ["analysis.json", "result.json"]))
        order = load_json(workorder_path)
        validate_workorder(order)
        analysis["synthetic"] = bool(order.get("synthetic", False))
        input_path, fmt, headers, rows = read_input(order, workorder_path)
        analysis["input"] = {"path": str(input_path), "sha256": sha256(input_path), "format": fmt, "columns": headers,
                             "workorder_path": str(workorder_path), "workorder_sha256": sha256(workorder_path)}
        analysis["design"] = {"type": order["design"], "value_column": order["value_column"],
                              "group_column": order["group_column"], "pair_id_column": order.get("pair_id_column"),
                              "unit": order["unit"], "groups": [], "group_count": 0}
        write_json(output / "analysis.json", analysis)
        write_json(output / "result.json", automatic_result(case, analysis, ["analysis.json", "result.json"]))
        kept, excluded, issues, quality, group_order, group_values, pair_ids, paired_matrix = clean_rows(order, headers, rows)
        analysis["quality"] = quality
        analysis["design"].update({"groups": group_order, "group_count": len(group_order), "complete_pairs": len(pair_ids) if pair_ids else None})
        analysis["change_records"] = change_records(quality)
        write_json(output / "analysis.json", analysis)
        check_analysis_preconditions(order, group_order, group_values, paired_matrix)
        descriptive, assumptions, selection, inference, comparisons = analyze_statistics(order, group_order, group_values, pair_ids, paired_matrix)
        analysis.update({"descriptive": descriptive, "assumptions": assumptions, "method_selection": selection,
                         "inference": inference, "post_hoc_comparisons": comparisons})
        analysis["interpretation"] = interpretation_text(inference, comparisons, float(order.get("alpha", .05)), quality, order["unit"])
        analysis["visualization"] = {"path": "plot.svg",
            "reason": "Paired slope graph exposes within-pair trajectories." if order["design"] == "paired" else "Group box plots with all observed points expose center, spread and outlier candidates."}
        analysis["uncertainties"] = [
            "单位来自显式工单声明，脚本未独立验证原始仪器或数据字典；交付前仍需人工核对。",
            "正态性或方差检验未拒绝不等于假设已被证明；小样本诊断不可用时选择秩方法并保留该限制。",
            "完整案例/配对分析会影响目标总体与外推；观察性数据不能仅凭p值作因果解释。",
        ]
        if quality["outlier_rows_flagged"]:
            analysis["uncertainties"].append("IQR候选不必然是错误值；若工单选择排除，应补充保留异常值的敏感性分析。")
        analysis["limitations"] = [
            "首版不计算多组方差分析、Kruskal-Wallis、Friedman及部分秩效应量的置信区间；对应ci=null且附原因，不以0或伪造区间替代。",
            "秩效应量区间为近似的原假设标准误区间，已与参数效应量区间方法区分标注。",
            "仅支持单数值结局、单因素独立或单被试内重复测量；不支持协变量、混合模型、聚类抽样、等效性检验或缺失值插补。",
        ]
        analysis["status"] = "success_with_warnings" if issues or analysis["limitations"] else "success"
        snapshot = output / "snapshot"
        snapshot.mkdir()
        suffix = input_path.suffix if input_path.suffix else ".dat"
        shutil.copyfile(input_path, snapshot / ("source" + suffix))
        shutil.copyfile(workorder_path, snapshot / "workorder.json")
        code_dir = output / "code"
        code_dir.mkdir()
        for name in ("analyze.py", "stats_core.py", "result_contract.py"):
            shutil.copyfile(SCRIPT_DIR / name, code_dir / name)
        cleaned_headers = headers + ["__source_row", "__value", "__group", "__pair_id", "__outlier"]
        write_table(output / "cleaned.csv", cleaned_headers, kept)
        write_table(output / "excluded.csv", headers + ["__source_row", "__exclusion_reason"], excluded)
        write_table(output / "issues.csv", ["source_row", "field", "category", "action", "raw_value", "detail"], issues)
        write_json(output / "quality_report.json", {"case_id": case["case_id"], "synthetic": analysis["synthetic"],
                                                     "quality": quality, "change_records": analysis["change_records"]})
        (output / "plot.svg").write_text(make_svg(analysis, group_values, pair_ids, paired_matrix), encoding="utf-8")
        (output / "report.md").write_text(make_report(analysis), encoding="utf-8")
        artifacts = ["analysis.json", "cleaned.csv", "excluded.csv", "issues.csv", "quality_report.json", "report.md", "plot.svg",
                     "snapshot/" + "workorder.json", "snapshot/" + "source" + suffix,
                     "code/analyze.py", "code/stats_core.py", "code/result_contract.py", "result.json", "run_manifest.json"]
        write_json(output / "analysis.json", analysis)
        result = automatic_result(case, analysis, artifacts)
        write_json(output / "result.json", result)
        manifest = {"schema_version": "1.0", "case_id": case["case_id"], "synthetic": analysis["synthetic"],
                    "status": analysis["status"], "python": sys.version, "python_implementation": platform.python_implementation(),
                    "numpy": np.__version__, "random_procedures": "none; no random seed is used",
                    "inputs": {"data_sha256": analysis["input"]["sha256"], "workorder_sha256": analysis["input"]["workorder_sha256"]},
                    "artifact_sha256": {}}
        for name in sorted(artifacts):
            if name == "run_manifest.json":
                continue
            manifest["artifact_sha256"][name] = sha256(output / name)
        write_json(output / "run_manifest.json", manifest)
        unresolved = result["_contract"]["unresolved_fields"]
        if unresolved:
            print("CONTRACT_MAPPING_REQUIRED: " + json.dumps(unresolved, ensure_ascii=False), file=sys.stderr)
            return 3
        print(json.dumps({"status": analysis["status"], "output": str(output), "method": inference["method"] if inference else None,
                          "case_id": case["case_id"]}, ensure_ascii=False))
        return 0
    except AnalysisError as exc:
        failure = {"category": exc.category, "message": exc.message, "hint": exc.hint}
    except Exception as exc:
        failure = {"category": "internal_error", "message": f"{type(exc).__name__}: {exc}",
                   "hint": "Inspect saved partial JSON and fix the input or implementation; do not relabel this as success."}
    analysis["status"] = "failed"
    analysis["failure"] = failure
    analysis["uncertainties"] = analysis.get("uncertainties", []) + ["运行未完成；已保存的内容仅为实际完成的阶段，不能当作完整统计结论。"]
    try:
        write_json(output / "analysis.json", analysis)
        write_json(output / "failure.json", {"case_id": analysis.get("case_id"), "status": "failed", **failure})
        if case is not None:
            write_json(output / "result.json", automatic_result(case, analysis, ["analysis.json", "result.json", "failure.json"]))
    except Exception as write_exc:
        failure["partial_write_error"] = str(write_exc)
    print("ANALYSIS_FAILED: " + json.dumps(failure, ensure_ascii=False), file=sys.stderr)
    return 2


if __name__ == "__main__":
    raise SystemExit(main())
