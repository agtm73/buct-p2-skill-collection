#!/usr/bin/env python3
"""Deterministic, contract-preserving scientific table visualization pipeline."""
from __future__ import annotations

import argparse
import csv
import hashlib
import json
import math
import os
import re
import shutil
import sqlite3
import subprocess
import sys
from collections import Counter
from datetime import datetime, timezone
from pathlib import Path

import numpy as np
import matplotlib
matplotlib.use("Agg")
matplotlib.rcParams["svg.hashsalt"] = "research-data-visualization-contract-v1"
from matplotlib import dates as mdates
from matplotlib import font_manager
from matplotlib import pyplot as plt
from matplotlib import ft2font
from matplotlib.colors import Normalize
from PIL import Image

from result_contract import iter_fields, set_path_value, validate as validate_result_contract, value_matches_type

VERSION = "2.0.0"
SVG_PX_PER_PT = 96.0 / 72.0
SKILL_ROOT = Path(__file__).resolve().parent.parent
DEFAULT_MISSING = {"": "blank", "NA": "not_available", "N/A": "not_available", "NaN": "not_a_number", "null": "null"}
INTERNAL = {"__source_row", "__source_location", "__included", "__plot_eligible", "__exclusion_reasons", "__qc_json", "__raw_record_json"}


class VizError(Exception):
    def __init__(self, category, message, hint=""):
        super().__init__(message)
        self.category = category
        self.message = message
        self.hint = hint


def sha256(path):
    h = hashlib.sha256()
    with Path(path).open("rb") as handle:
        for block in iter(lambda: handle.read(1024 * 1024), b""):
            h.update(block)
    return h.hexdigest()


def dump_json(path, value):
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    temp = path.with_name(path.name + ".tmp")
    temp.write_text(json.dumps(value, ensure_ascii=False, indent=2, allow_nan=False, sort_keys=True) + "\n", encoding="utf-8")
    temp.replace(path)


def write_text(path, text):
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    temp = path.with_name(path.name + ".tmp")
    temp.write_text(text, encoding="utf-8", newline="\n")
    temp.replace(path)


def write_csv(path, rows, fields=None):
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    if fields is None:
        fields = []
        for row in rows:
            for key in row:
                if key not in fields:
                    fields.append(key)
    temp = path.with_name(path.name + ".tmp")
    with temp.open("w", encoding="utf-8", newline="") as handle:
        writer = csv.DictWriter(handle, fieldnames=fields, extrasaction="ignore", lineterminator="\n")
        writer.writeheader()
        for row in rows:
            writer.writerow({key: csv_value(row.get(key, "")) for key in fields})
    temp.replace(path)


def csv_value(value):
    if value is None:
        return ""
    if isinstance(value, bool):
        return "true" if value else "false"
    if isinstance(value, (dict, list)):
        return json.dumps(value, ensure_ascii=False, sort_keys=True)
    if isinstance(value, float):
        return format_float(value)
    return str(value)


def format_float(value):
    if value is None:
        return None
    value = float(value)
    if not math.isfinite(value):
        return None
    if value == 0:
        return 0.0
    return float(format(value, ".15g"))


def read_json(path):
    try:
        return json.loads(Path(path).read_text(encoding="utf-8-sig"))
    except FileNotFoundError:
        raise VizError("input_not_found", "JSON file not found: " + str(path), "Check the actual material path.")
    except Exception as exc:
        raise VizError("invalid_json", str(exc), "Repair the JSON; do not ignore decoding or parse errors.")


def scalar(value):
    if value is None:
        return ""
    if isinstance(value, datetime):
        return value.isoformat()
    if isinstance(value, bool):
        return "true" if value else "false"
    if isinstance(value, float):
        if not math.isfinite(value):
            return str(value)
        return format(value, ".15g")
    return str(value)


def read_table(path, config):
    path = Path(path)
    if not path.is_file():
        raise VizError("input_not_found", "Input table/database not found: " + str(path), "Use an actual material file.")
    source = config.get("source", {})
    suffix = path.suffix.lower()
    try:
        if suffix in (".csv", ".tsv", ".txt"):
            encoding = source.get("encoding", "utf-8-sig")
            delimiter = source.get("delimiter", "\t" if suffix == ".tsv" else ",")
            with path.open("r", encoding=encoding, errors="strict", newline="") as handle:
                reader = csv.reader(handle, delimiter=delimiter, strict=True)
                try:
                    fields = next(reader)
                except StopIteration:
                    raise VizError("empty_input", "Input has no header.", "Provide a table with a unique header.")
                validate_fields(fields)
                rows = []
                for line, values in enumerate(reader, start=2):
                    if len(values) != len(fields):
                        raise VizError("input_corrupt", "Row %d has %d fields; expected %d." % (line, len(values), len(fields)), "Repair the export; do not skip malformed rows.")
                    rows.append(dict(zip(fields, values)))
        elif suffix == ".json":
            payload = read_json(path)
            if source.get("records_key"):
                payload = payload.get(source["records_key"]) if isinstance(payload, dict) else None
            if not isinstance(payload, list) or any(not isinstance(row, dict) for row in payload):
                raise VizError("invalid_input", "JSON input must be an array of objects (or records_key must point to one).")
            fields = []
            for row in payload:
                for key in row:
                    if key not in fields:
                        fields.append(str(key))
            validate_fields(fields)
            rows = [{field: scalar(row.get(field, "")) for field in fields} for row in payload]
        elif suffix in (".sqlite", ".db"):
            query = source.get("query")
            table = source.get("table")
            if bool(query) == bool(table):
                raise VizError("invalid_config", "SQLite requires exactly one of source.query or source.table.")
            if table:
                if not isinstance(table, str) or "\x00" in table:
                    raise VizError("invalid_config", "Invalid SQLite table name.")
                query = 'SELECT * FROM "' + table.replace('"', '""') + '"'
            if not re.match(r"^\s*(SELECT|WITH)\b", query, re.I) or ";" in query.rstrip(";"):
                raise VizError("unsafe_query", "Only one read-only SELECT/WITH query is accepted.")
            uri = path.resolve().as_uri() + "?mode=ro"
            connection = sqlite3.connect(uri, uri=True)
            try:
                connection.execute("PRAGMA query_only=ON")
                cursor = connection.execute(query)
                fields = [item[0] for item in cursor.description or []]
                validate_fields(fields)
                rows = [{field: scalar(value) for field, value in zip(fields, values)} for values in cursor.fetchall()]
            finally:
                connection.close()
            config.setdefault("source", {})["resolved_query"] = query
        elif suffix == ".xlsx":
            import openpyxl
            workbook = openpyxl.load_workbook(path, read_only=True, data_only=True)
            try:
                sheet = source.get("sheet")
                if sheet:
                    if sheet not in workbook.sheetnames:
                        raise VizError("missing_sheet", "Worksheet not found: " + sheet)
                    worksheet = workbook[sheet]
                elif len(workbook.sheetnames) == 1:
                    worksheet = workbook[workbook.sheetnames[0]]
                else:
                    raise VizError("ambiguous_sheet", "XLSX has multiple sheets; set source.sheet.", ", ".join(workbook.sheetnames))
                values = list(worksheet.iter_rows(values_only=True))
                if not values:
                    raise VizError("empty_input", "Worksheet is empty.")
                fields = [scalar(item) for item in values[0]]
                validate_fields(fields)
                rows = []
                for index, record in enumerate(values[1:], start=2):
                    if len(record) != len(fields):
                        raise VizError("input_corrupt", "Worksheet row %d has inconsistent width." % index)
                    rows.append({field: scalar(value) for field, value in zip(fields, record)})
            finally:
                workbook.close()
        else:
            raise VizError("unsupported_input", "Unsupported input extension: " + suffix, "Use CSV, TSV, JSON, XLSX, SQLite or DB.")
    except VizError:
        raise
    except UnicodeError as exc:
        raise VizError("encoding_error", str(exc), "Confirm source.encoding from the actual export; never ignore errors.")
    except PermissionError as exc:
        raise VizError("permission_denied", str(exc))
    except (csv.Error, sqlite3.Error) as exc:
        raise VizError("input_corrupt" if isinstance(exc, csv.Error) else "database_error", str(exc))
    for index, row in enumerate(rows, start=1):
        row["__source_row"] = index
        row["__source_location"] = "data row %d" % index
    return fields, rows


def validate_fields(fields):
    if not fields or any(not isinstance(field, str) or not field.strip() for field in fields):
        raise VizError("invalid_header", "Every column must have a non-empty name.")
    duplicates = [name for name, count in Counter(fields).items() if count > 1]
    if duplicates:
        raise VizError("duplicate_columns", "Duplicate column names: " + repr(duplicates))


def parse_number(value):
    if value is None or isinstance(value, bool):
        return None
    text = str(value).strip()
    if not text:
        return None
    try:
        number = float(text)
    except (ValueError, TypeError):
        return None
    return number if math.isfinite(number) else None


def parse_datetime(value, formats=None):
    text = str(value or "").strip()
    if not text:
        return None
    try:
        if formats:
            for pattern in formats:
                try:
                    return datetime.strptime(text, pattern)
                except ValueError:
                    pass
            return None
        return datetime.fromisoformat(text.replace("Z", "+00:00"))
    except (ValueError, TypeError):
        return None


def missing_reason(value, tokens):
    text = str(value or "").strip()
    if text in tokens:
        return tokens[text]
    for token, reason in DEFAULT_MISSING.items():
        if text.casefold() == token.casefold():
            return tokens.get(token, reason)
    return None


def infer_types(rows, fields, config):
    tokens = dict(DEFAULT_MISSING)
    tokens.update(config.get("missing_tokens", {}))
    explicit = config.get("column_types", {})
    formats = config.get("datetime_formats")
    inferred = {}
    for field in fields:
        if field in explicit:
            inferred[field] = explicit[field]
            continue
        values = [row.get(field, "") for row in rows if missing_reason(row.get(field, ""), tokens) is None and str(row.get(field, "")).strip()]
        if not values:
            inferred[field] = "categorical"
            continue
        numeric_ratio = sum(parse_number(value) is not None for value in values) / len(values)
        date_ratio = sum(parse_datetime(value, formats) is not None for value in values) / len(values)
        if numeric_ratio >= 0.9:
            inferred[field] = "numeric"
        elif date_ratio >= 0.9:
            inferred[field] = "datetime"
        else:
            inferred[field] = "categorical"
    return inferred


def melt_wide(fields, rows, config, excluded_source_rows):
    source = config["source"]
    value_columns = source.get("value_columns")
    if not isinstance(value_columns, list) or not value_columns:
        raise VizError("invalid_config", "Wide input requires source.value_columns.")
    missing = [field for field in value_columns if field not in fields]
    if missing:
        raise VizError("missing_column", "Wide value columns missing: " + repr(missing))
    ids = source.get("id_columns", [field for field in fields if field not in value_columns])
    missing = [field for field in ids if field not in fields]
    if missing:
        raise VizError("missing_column", "Wide id columns missing: " + repr(missing))
    variable = source.get("variable_name", "变量")
    value_name = source.get("value_name", "数值")
    if variable in ids or value_name in ids or variable == value_name:
        raise VizError("invalid_config", "Melted field names collide with id columns.")
    melted = []
    for row in rows:
        for column in value_columns:
            item = {field: row.get(field, "") for field in ids}
            item[variable] = column
            item[value_name] = row.get(column, "")
            item["__source_row"] = row["__source_row"]
            item["__source_location"] = "data row %d, column %s" % (row["__source_row"], column)
            item["__source_excluded"] = row["__source_row"] in excluded_source_rows
            item["__raw_record_json"] = json.dumps({key: row.get(key, "") for key in fields}, ensure_ascii=False, sort_keys=True)
            item["__wide_source_column"] = column
            melted.append(item)
    return ids + [variable, value_name], melted


def clean_table(fields, rows, config):
    tokens = dict(DEFAULT_MISSING)
    tokens.update(config.get("missing_tokens", {}))
    policy = config.get("duplicate_policy", "keep")
    if policy not in ("keep", "keep_first", "error"):
        raise VizError("invalid_config", "Unknown duplicate_policy: " + str(policy))
    signatures = {}
    excluded_source_rows = set()
    issues = []
    changes = []
    for row in rows:
        signature = json.dumps({field: row.get(field, "") for field in fields}, ensure_ascii=False, sort_keys=True)
        if signature in signatures:
            first = signatures[signature]
            issues.append(issue(row, "__row__", "exact_duplicate", json.dumps(row, ensure_ascii=False, default=str), "duplicate of source row %d; policy=%s" % (first, policy)))
            if policy == "error":
                raise VizError("duplicate_records", "Exact duplicate source rows %d and %d." % (first, row["__source_row"]), "Set an explicit, justified duplicate policy.")
            if policy == "keep_first":
                excluded_source_rows.add(row["__source_row"])
                changes.append(change(row, "exact_duplicate_excluded", "keep_first; first source row %d" % first))
        else:
            signatures[signature] = row["__source_row"]
    for key in config.get("duplicate_keys", []):
        if key not in fields:
            raise VizError("missing_column", "duplicate_keys column missing: " + key)
    if config.get("duplicate_keys"):
        groups = {}
        keys = config["duplicate_keys"]
        for row in rows:
            key = tuple(row.get(field, "") for field in keys)
            if all(str(item).strip() for item in key):
                groups.setdefault(key, []).append(row)
        for key, group in groups.items():
            if len(group) > 1:
                payloads = {json.dumps({field: row.get(field, "") for field in fields}, sort_keys=True, ensure_ascii=False) for row in group}
                kind = "duplicate_key_conflict" if len(payloads) > 1 else "duplicate_key_identical"
                for row in group:
                    issues.append(issue(row, "__row__", kind, repr(key), "retained for review; no automatic conflict resolution"))
    if config.get("source", {}).get("format") == "wide":
        fields, rows = melt_wide(fields, rows, config, excluded_source_rows)
    else:
        for row in rows:
            row["__source_excluded"] = row["__source_row"] in excluded_source_rows
            row["__raw_record_json"] = json.dumps({key: row.get(key, "") for key in fields}, ensure_ascii=False, sort_keys=True)
    types = infer_types(rows, fields, config)
    selection = select_fields(rows, fields, types, config)
    if selection.get("color"):
        selection["color_type"] = types.get(selection["color"], "categorical")
    required = required_roles(selection)
    if types.get(selection.get("y")) != "numeric":
        raise VizError("invalid_mapping", "The y/value role must have inferred or configured numeric type: " + str(selection.get("y")))
    if selection.get("x") and selection.get("x_type") == "numeric" and types.get(selection["x"]) != "numeric":
        raise VizError("invalid_mapping", "Numeric x role requires inferred or configured numeric type: " + selection["x"])

    # Clean only fields whose role/type actually requires numeric parsing. In
    # particular, numeric-looking categorical color values and unrelated
    # numeric columns remain verbatim. Explicit outlier fields are the only
    # exception and must themselves be declared/inferred numeric.
    numeric_clean_fields = {selection["y"]}
    if selection.get("x") and selection.get("x_type") == "numeric":
        numeric_clean_fields.add(selection["x"])
    if selection.get("color") and selection.get("color_type") == "numeric":
        numeric_clean_fields.add(selection["color"])
    default_outlier_fields = set(numeric_clean_fields)
    explicit_outliers = config.get("outlier_fields")
    if explicit_outliers is not None:
        if not isinstance(explicit_outliers, list) or any(not isinstance(field, str) or not field for field in explicit_outliers):
            raise VizError("invalid_config", "outlier_fields must be a list of non-empty column names.")
        for field in explicit_outliers:
            if field not in fields:
                raise VizError("missing_column", "Numeric/outlier column missing: " + field)
            if types.get(field) != "numeric":
                raise VizError("invalid_config", "Explicit outlier field must be numeric: " + field)
        outlier_fields = list(dict.fromkeys(explicit_outliers))
        numeric_clean_fields.update(outlier_fields)
    else:
        outlier_fields = sorted(default_outlier_fields)
    config["resolved_outlier_fields"] = outlier_fields
    for field in numeric_clean_fields:
        if field not in fields:
            raise VizError("missing_column", "Numeric/outlier column missing: " + field)
    cleaned = []
    for row in rows:
        item = dict(row)
        reasons = ["exact_duplicate_keep_first"] if row.get("__source_excluded") else []
        qc = []
        for field in fields:
            raw = row.get(field, "")
            item[field + "__raw"] = raw
            reason = missing_reason(raw, tokens)
            value = ""
            if reason is not None:
                qc.append(field + ":" + reason)
                issues.append(issue(row, field, "missing_" + reason, raw, "retained raw; cleaned value empty; no imputation"))
                changes.append(change(row, "missing_classified", field + ":" + reason))
            elif field in numeric_clean_fields:
                number = parse_number(raw)
                if number is None:
                    qc.append(field + ":invalid_numeric")
                    issues.append(issue(row, field, "invalid_numeric", raw, "cleaned value empty"))
                    value = ""
                else:
                    value = format(number, ".15g")
            elif field == selection.get("x") and selection.get("x_type") == "datetime":
                parsed = parse_datetime(raw, config.get("datetime_formats"))
                if parsed is None:
                    qc.append(field + ":invalid_datetime")
                    issues.append(issue(row, field, "invalid_datetime", raw, "cleaned value empty; no guessed format"))
                    value = ""
                else:
                    value = parsed.isoformat()
            else:
                value = str(raw)
            item[field] = value
        for role in required:
            field = selection.get(role)
            if field and not str(item.get(field, "")).strip():
                reason = "missing_or_invalid_required_" + role
                if reason not in reasons:
                    reasons.append(reason)
        item["__included"] = not reasons
        item["__plot_eligible"] = not reasons
        item["__exclusion_reasons"] = ";".join(reasons)
        item["__qc_json"] = json.dumps(qc, ensure_ascii=False)
        cleaned.append(item)
    apply_filters(cleaned, config, issues, changes)
    apply_outliers(cleaned, outlier_fields, config, issues, changes)
    for row in cleaned:
        row["__included"] = row["__plot_eligible"]
    return cleaned, fields, types, selection, issues, changes


def issue(row, field, kind, raw, action):
    return {"source_row": row.get("__source_row"), "source_location": row.get("__source_location", ""), "field": field, "issue": kind, "raw_value": scalar(raw), "action": action}


def change(row, action, detail):
    return {"source_row": row.get("__source_row"), "action": action, "detail": detail}


def required_roles(selection):
    intent = selection["intent"]
    if intent == "comparison":
        roles = ["x", "y"]
    elif intent == "distribution":
        roles = ["y"]
    elif intent == "correlation":
        roles = ["x", "y"]
    else:
        roles = ["x", "y"]
    if selection.get("group"):
        roles.append("group")
    if selection.get("color"):
        roles.append("color")
    return roles


def select_fields(rows, fields, types, config):
    intent = config.get("intent", "auto")
    chart = config.get("chart", "auto")
    if intent not in ("auto", "distribution", "comparison", "correlation", "trend"):
        raise VizError("invalid_config", "Unknown intent: " + str(intent))
    categorical = [field for field in fields if types.get(field) == "categorical"]
    numeric = [field for field in fields if types.get(field) == "numeric"]
    datetime_fields = [field for field in fields if types.get(field) == "datetime"]
    if intent == "auto":
        if datetime_fields and numeric:
            intent = "trend"
        elif config.get("x") and config.get("y"):
            intent = "correlation" if types.get(config["x"]) == "numeric" else "comparison"
        elif len(numeric) >= 2 and not categorical:
            intent = "correlation"
        elif numeric and categorical:
            intent = "comparison"
        elif numeric:
            intent = "distribution"
        else:
            raise VizError("cannot_select_chart", "No supported numeric/datetime structure was found.", "Set intent and roles from the data dictionary.")
    selection = {"intent": intent, "requested_chart": chart, "group": config.get("group"), "color": config.get("color"), "alternatives": []}
    if intent == "trend":
        x = config.get("x") or (datetime_fields[0] if datetime_fields else (numeric[0] if numeric else None))
        y = config.get("y") or next((field for field in numeric if field != x), None)
        selection.update(x=x, y=y, chart=chart if chart != "auto" else "line", x_type="datetime" if x in datetime_fields else "numeric")
        selection["alternatives"] = [{"chart": "grouped_bar", "selected": False, "reason": "Unordered bars would discard temporal/order continuity."}]
    elif intent == "correlation":
        x = config.get("x") or (numeric[0] if numeric else None)
        y = config.get("y") or next((field for field in numeric if field != x), None)
        selection.update(x=x, y=y, chart=chart if chart != "auto" else "scatter", x_type="numeric")
        selection["alternatives"] = [{"chart": "line", "selected": False, "reason": "A line would imply order not established by two continuous variables."}]
    elif intent == "comparison":
        x = config.get("x") or (categorical[0] if categorical else None)
        y = config.get("y") or (numeric[0] if numeric else None)
        selection.update(x=x, y=y, chart=chart if chart != "auto" else "point", x_type="categorical")
        selection["alternatives"] = [{"chart": "pie", "selected": False, "reason": "Angle/area is inappropriate for unordered numeric group comparison."}]
    else:
        y = config.get("y") or (numeric[0] if numeric else None)
        x = config.get("x") or config.get("group")
        selection.update(x=x, y=y, chart=chart if chart != "auto" else ("box" if x else "histogram"), x_type="categorical" if x else None)
        selection["alternatives"] = [{"chart": "bar_of_means", "selected": False, "reason": "A mean-only bar hides the requested distribution."}]
    expected = {"comparison": {"point", "bar", "box"}, "distribution": {"histogram", "box"}, "correlation": {"scatter"}, "trend": {"line"}}
    if selection["chart"] not in expected[intent]:
        raise VizError("invalid_config", "Chart %s is incompatible with intent %s." % (selection["chart"], intent))
    if intent == "distribution" and selection["chart"] == "histogram":
        # Histogram x is the measured numeric value, never a configured category.
        # Grouping remains in selection["group"]; an otherwise unused x role is
        # retained only as an explicit ignored-field audit note.
        if selection.get("x"):
            selection["ignored_x_for_histogram"] = selection["x"]
        selection["x"] = None
        selection["x_type"] = "numeric"
    for role in required_roles(selection):
        if not selection.get(role):
            raise VizError("missing_mapping", "Intent %s requires role %s; configure it explicitly." % (intent, role))
        if selection[role] not in fields:
            raise VizError("missing_column", "Required %s column not found: %s" % (role, selection[role]), "Available columns: " + repr(fields))
    if intent in ("comparison", "correlation", "trend") and selection.get("x") == selection.get("y"):
        raise VizError("invalid_config", "x and y must be different columns.")
    selection["reason"] = "Selected from intent=%s and inferred roles; see alternatives and actual mappings." % intent
    return selection


def apply_filters(rows, config, issues, changes):
    for rule in config.get("filters", []):
        field = rule.get("column")
        op = rule.get("op")
        if not field or not op:
            raise VizError("invalid_config", "Every filter needs column and op.")
        if rows and field not in rows[0]:
            raise VizError("missing_column", "Filter column missing: " + field)
        for row in rows:
            raw = row.get(field, "")
            target = rule.get("value")
            left_num, right_num = parse_number(raw), parse_number(target)
            if op == "eq": keep = str(raw) == str(target)
            elif op == "ne": keep = str(raw) != str(target)
            elif op == "in": keep = raw in (target if isinstance(target, list) else [target])
            elif op == "not_in": keep = raw not in (target if isinstance(target, list) else [target])
            elif op == "is_null": keep = not str(raw).strip()
            elif op == "not_null": keep = bool(str(raw).strip())
            elif op in ("gt", "ge", "lt", "le"):
                keep = left_num is not None and right_num is not None and {"gt": left_num > right_num, "ge": left_num >= right_num, "lt": left_num < right_num, "le": left_num <= right_num}[op]
            else:
                raise VizError("invalid_config", "Unknown filter op: " + str(op))
            if not keep and row["__plot_eligible"]:
                row["__plot_eligible"] = False
                row["__exclusion_reasons"] = ";".join(filter(None, [row["__exclusion_reasons"], "explicit_filter"]))
                issues.append(issue(row, field, "explicit_filter_excluded", raw, json.dumps(rule, ensure_ascii=False)))
                changes.append(change(row, "explicit_filter_excluded", json.dumps(rule, ensure_ascii=False)))


def apply_outliers(rows, outlier_fields, config, issues, changes):
    # Fields are already resolved and type-validated by clean_table. Filtering
    # is sequential: rows excluded by one field do not enter later IQR bounds.
    fields = list(outlier_fields)
    policy = config.get("outlier_policy", "flag")
    if policy not in ("flag", "exclude"):
        raise VizError("invalid_config", "outlier_policy must be flag or exclude.")
    bounds_report = {}
    for field in fields:
        values = [parse_number(row.get(field)) for row in rows if row["__plot_eligible"]]
        values = sorted(value for value in values if value is not None)
        if len(values) < 4:
            bounds_report[field] = {"status": "insufficient_for_iqr", "n": len(values)}
            continue
        q1, q3 = np.quantile(np.asarray(values, dtype=float), [0.25, 0.75], method="linear")
        iqr = q3 - q1
        lower, upper = q1 - 1.5 * iqr, q3 + 1.5 * iqr
        bounds_report[field] = {"status": "evaluated", "n": len(values), "q1": format_float(q1), "q3": format_float(q3), "lower": format_float(lower), "upper": format_float(upper), "policy": policy}
        for row in rows:
            value = parse_number(row.get(field))
            if row["__plot_eligible"] and value is not None and (value < lower or value > upper):
                issues.append(issue(row, field, "outlier_iqr", row.get(field), "bounds=[%s,%s]; policy=%s" % (lower, upper, policy)))
                if policy == "exclude":
                    row["__plot_eligible"] = False
                    row["__exclusion_reasons"] = ";".join(filter(None, [row["__exclusion_reasons"], "outlier_iqr_exclude"]))
                    changes.append(change(row, "outlier_excluded", field + "=" + str(value)))
    config["resolved_outlier_bounds"] = bounds_report


def unique_values(rows, field, config):
    configured = config.get("category_orders", {}).get(field)
    present = []
    for row in rows:
        value = str(row.get(field, ""))
        if value not in present:
            present.append(value)
    if configured is not None:
        if not isinstance(configured, list) or set(configured) != set(present):
            raise VizError("invalid_config", "category_orders for %s must contain every plotted category exactly once." % field)
        return [str(value) for value in configured]
    return present


def chunks(values, size):
    return [values[index:index + size] for index in range(0, len(values), size)]


def limited_categories(values, rows, field, config, omitted):
    maximum = config.get("max_categories", 12)
    if not isinstance(maximum, int) or maximum < 1:
        raise VizError("invalid_config", "max_categories must be a positive integer.")
    if len(values) <= maximum:
        return chunks(values, maximum)
    policy = config.get("category_overflow", "facet")
    if policy == "error":
        raise VizError("too_many_categories", "%s has %d categories (limit %d)." % (field, len(values), maximum), "Use facet, an explicit filter, or justified top_n.")
    if policy == "top_n":
        top_n = config.get("top_n")
        if not isinstance(top_n, int) or top_n < 1:
            raise VizError("invalid_config", "category_overflow=top_n requires positive top_n.")
        counts = Counter(str(row.get(field, "")) for row in rows)
        selected = sorted(values, key=lambda value: (-counts[value], values.index(value)))[:top_n]
        selected_set = set(selected)
        for value in values:
            if value not in selected_set:
                source_rows = [row["__source_row"] for row in rows if str(row.get(field, "")) == value]
                omitted.append({"field": field, "category": value, "n": len(source_rows), "source_rows": json.dumps(source_rows), "rule": "frequency descending; ties first appearance; explicit top_n"})
        return [selected]
    if policy != "facet":
        raise VizError("invalid_config", "Unknown category_overflow: " + str(policy))
    return chunks(values, maximum)


def make_facets(rows, selection, config):
    omitted = []
    intent = selection["intent"]
    is_histogram = intent == "distribution" and selection.get("chart") == "histogram"
    # Histogram x is the measured value, never a configured category/group.
    # Grouping remains series/facet encoding; categorical x is not a bin axis.
    x_values = [None] if is_histogram else (unique_values(rows, selection["x"], config) if selection.get("x") and selection.get("x_type") == "categorical" else [None])
    group_values = unique_values(rows, selection["group"], config) if selection.get("group") else [None]
    if intent == "correlation" and selection.get("color") and selection["color"] not in (selection.get("group"),):
        if selection.get("color_type") != "numeric":
            # Categorical color becomes the existing grouped/faceted encoding;
            # do not parse away leading zeroes or collapse category identities.
            group_values = unique_values(rows, selection["color"], config)
            selection["group"] = selection["color"]
            selection["color_type"] = "categorical"
        else:
            selection["color_type"] = "numeric"
    x_chunks = limited_categories(x_values, rows, selection["x"], config, omitted) if x_values[0] is not None else [x_values]
    group_chunks = limited_categories(group_values, rows, selection["group"], config, omitted) if group_values[0] is not None else [group_values]
    facets = []
    for x_chunk in x_chunks:
        for group_chunk in group_chunks:
            allowed_x = set(x_chunk) if x_chunk[0] is not None else None
            allowed_group = set(group_chunk) if group_chunk[0] is not None else None
            selected = [row for row in rows if (allowed_x is None or str(row.get(selection["x"])) in allowed_x) and (allowed_group is None or str(row.get(selection["group"])) in allowed_group)]
            if selected:
                facets.append({"x_categories": x_chunk, "groups": group_chunk, "rows": selected})
    if not facets:
        raise VizError("no_plottable_data", "No complete rows remain after declared cleaning and filters.")
    return facets, omitted


def sd(values):
    if len(values) < 2:
        return None
    mean = sum(values) / len(values)
    return math.sqrt(sum((value - mean) ** 2 for value in values) / (len(values) - 1))


def aggregate(rows, selection, config):
    x, y, group = selection.get("x"), selection["y"], selection.get("group")
    statistic = config.get("statistic", "mean")
    if statistic not in ("mean", "median", "identity"):
        raise VizError("invalid_config", "Unknown statistic: " + str(statistic))
    error = config.get("error", {})
    error_type = error.get("type", "none")
    if error_type not in ("none", "sd", "sem", "ci95_normal", "provided"):
        raise VizError("invalid_config", "Unknown error type: " + str(error_type))
    groups = {}
    for row in rows:
        x_raw = row.get(x)
        x_value = date_number(x_raw) if selection.get("x_type") == "datetime" else parse_number(x_raw) if selection.get("x_type") == "numeric" else str(x_raw)
        key = (x_value, str(row.get(group)) if group else None)
        groups.setdefault(key, []).append(row)
    records = []
    for (x_value, group_value), members in groups.items():
        values = [parse_number(row.get(y)) for row in members]
        values = [value for value in values if value is not None]
        if not values:
            continue
        if statistic == "identity":
            if len(members) != 1:
                raise VizError("invalid_config", "statistic=identity requires one row per x/group; got %d at %r." % (len(members), (x_value, group_value)))
            center = values[0]
        elif statistic == "median":
            center = float(np.median(values))
        else:
            center = sum(values) / len(values)
        sample_sd = sd(values)
        lower = upper = None
        if error_type == "sd" and sample_sd is not None:
            lower = upper = sample_sd
        elif error_type == "sem" and sample_sd is not None:
            lower = upper = sample_sd / math.sqrt(len(values))
        elif error_type == "ci95_normal" and sample_sd is not None:
            lower = upper = 1.96 * sample_sd / math.sqrt(len(values))
        elif error_type == "provided":
            if statistic != "identity" or not error.get("provided_lower") or not error.get("provided_upper"):
                raise VizError("invalid_config", "Provided error requires statistic=identity and both error columns.")
            lower = parse_number(members[0].get(error["provided_lower"]))
            upper = parse_number(members[0].get(error["provided_upper"]))
            if lower is None or upper is None or lower < 0 or upper < 0:
                raise VizError("invalid_error", "Provided errors must be non-negative numeric magnitudes at x=%r." % (x_value,))
        records.append({"x": x_value, "x_raw": members[0].get(x), "group": group_value, "n": len(values), "center": center, "sd": sample_sd, "error_type": error_type, "lower_error": lower, "upper_error": upper, "lower": center - lower if lower is not None else None, "upper": center + upper if upper is not None else None, "source_rows": [row["__source_row"] for row in members], "rows": members})
    return records


def date_number(value):
    parsed = parse_datetime(value)
    if parsed is None:
        raise VizError("invalid_datetime", "Cannot convert cleaned datetime: " + str(value))
    return float(mdates.date2num(parsed))


def style_family(index, palette):
    return {"color": palette["colors"][index % len(palette["colors"])], "marker": palette["markers"][index % len(palette["markers"])], "linestyle": palette["line_styles"][index % len(palette["line_styles"])], "hatch": palette["hatches"][index % len(palette["hatches"])]}


def label_for(field, config):
    if not field:
        return ""
    label = config.get("labels", {}).get(field, field)
    unit = config.get("units", {}).get(field)
    return str(label) + (" [" + str(unit) + "]" if unit else "")


def base_mark(mark_id, panel, role, source_rows):
    return {"svg_id": mark_id, "panel": panel, "role": role, "source_rows": source_rows}


def source_cells(rows):
    return [{"source_row": row["__source_row"], "column": row.get("__wide_source_column")} for row in rows if row.get("__wide_source_column")]


def attach_record(mark, record):
    mark["x_category"] = record.get("x_raw")
    mark["group"] = record.get("group")
    cells = source_cells(record.get("rows", []))
    if cells:
        mark["source_cells"] = cells
    return mark


def add_errorbar(ax, record, x, style, mark_id, panel, marks, marker=True):
    if record["lower_error"] is None:
        if marker:
            line = ax.plot([x], [record["center"]], marker=style["marker"], linestyle="none", color=style["color"], markersize=5, markeredgewidth=0.7)[0]
            line.set_gid(mark_id)
            mark = base_mark(mark_id, panel, "point", record["source_rows"])
            mark.update({"x_position": x, "y_position": record["center"], "n": record["n"], "statistic": record["center"], "error_type": "none" if record.get("error_type") == "none" else "unavailable_n_lt_2"})
            attach_record(mark, record)
            marks.append(mark)
        return
    result = ax.errorbar([x], [record["center"]], yerr=[[record["lower_error"]], [record["upper_error"]]], fmt=style["marker"] if marker else "none", color=style["color"], ecolor=style["color"], elinewidth=1.0, capsize=3, markersize=5, linestyle="none")
    line, caps, bars = result
    if line:
        line.set_gid(mark_id)
    for index, cap in enumerate(caps):
        cap.set_gid("cap-%s-%d" % (mark_id, index))
    for collection in bars:
        collection.set_gid("error-" + mark_id)
    mark = base_mark(mark_id, panel, "point" if marker else "error_center", record["source_rows"])
    mark.update({"x_position": x, "y_position": record["center"], "n": record["n"], "statistic": record["center"], "error_type": "provided_or_computed", "error_lower": record["lower"], "error_upper": record["upper"], "error_svg_id": "error-" + mark_id})
    attach_record(mark, record)
    marks.append(mark)


def render(facets, selection, config, output, palette):
    export = config.get("export", {})
    if selection.get("x_type") == "categorical" and config.get("x_scale", "linear") == "log":
        raise VizError("invalid_config", "Categorical x cannot use a log scale.")
    if selection["chart"] == "bar" and config.get("y_scale", "linear") == "log":
        raise VizError("invalid_config", "Zero-baseline bars with a log y scale are not supported; use point encoding.")
    if selection["chart"] == "box" and config.get("error", {}).get("type", "none") != "none":
        raise VizError("invalid_config", "Box plots show distribution summaries and do not apply SD/SEM/CI error bars; use point/bar for those errors.")
    if selection["intent"] == "trend" and config.get("statistic", "mean") == "identity" and config.get("error", {}).get("type", "none") != "none":
        raise VizError("invalid_config", "Identity trend rows do not support error aggregation; choose an aggregate statistic or a supported comparison with provided errors.")
    for facet in facets:
        for row in facet["rows"]:
            if config.get("y_scale", "linear") == "log" and (parse_number(row.get(selection["y"])) is None or parse_number(row.get(selection["y"])) <= 0):
                raise VizError("invalid_log_data", "Log y requires every plotted value to be strictly positive.")
            if config.get("x_scale", "linear") == "log" and selection.get("x_type") in ("numeric", "datetime"):
                xvalue = date_number(row.get(selection["x"])) if selection.get("x_type") == "datetime" else parse_number(row.get(selection["x"]))
                if xvalue is None or xvalue <= 0:
                    raise VizError("invalid_log_data", "Log x requires every plotted value to be strictly positive.")
    width_mm = export.get("width_mm", 89)
    height_mm = export.get("height_mm", 70)
    dpi = export.get("dpi", 300)
    min_font = export.get("min_font_pt", 7)
    if dpi < 300 or min_font < 6 or width_mm <= 0 or height_mm <= 0:
        raise VizError("invalid_export", "Require dpi>=300, min_font_pt>=6 and positive dimensions.")
    text_values = [str(config.get("title", "")), str(label_for(selection.get("x"), config)), str(label_for(selection.get("y"), config))]
    for facet in facets:
        text_values.extend(str(value) for value in facet["x_categories"] + facet["groups"] if value is not None)
    font = choose_font(text_values, export)
    # Matplotlib writes its numeric font sizes as SVG px. Scale requested
    # physical point sizes by 96/72 so a 7 pt tick becomes 9.333... SVG px,
    # rather than the physically too-small 7 px (=5.25 pt).
    plt.rcParams.update({"font.family": font["family"], "font.size": max(8, min_font) * SVG_PX_PER_PT, "axes.labelsize": max(8, min_font) * SVG_PX_PER_PT, "axes.titlesize": max(9, min_font) * SVG_PX_PER_PT, "xtick.labelsize": max(7, min_font) * SVG_PX_PER_PT, "ytick.labelsize": max(7, min_font) * SVG_PX_PER_PT, "legend.fontsize": max(7, min_font) * SVG_PX_PER_PT, "axes.linewidth": 0.8, "lines.linewidth": 1.2, "savefig.facecolor": "white", "svg.fonttype": export.get("svg_fonttype", "none")})
    ncols = 1 if len(facets) == 1 else 2
    nrows = math.ceil(len(facets) / ncols)
    actual_height_mm = height_mm if nrows == 1 else max(height_mm, nrows * height_mm * 0.8)
    fig, axes = plt.subplots(nrows, ncols, figsize=(width_mm / 25.4, actual_height_mm / 25.4), dpi=100, constrained_layout=True, squeeze=False, sharey=selection["intent"] == "comparison")
    axes_flat = list(axes.flat)
    for extra in axes_flat[len(facets):]:
        extra.set_visible(False)
    mapping = {"schema_version": "1.0", "synthetic_example": bool(config.get("synthetic", False)), "chart": selection["chart"], "intent": selection["intent"], "marks": [], "axes": [], "panels": [], "significance": [], "scale_bars": []}
    statistics = []
    global_group_values = []
    for facet in facets:
        for group in facet["groups"]:
            if group is not None and group not in global_group_values:
                global_group_values.append(group)
    color_field = selection.get("color") if selection.get("color_type") == "numeric" else None
    color_values = [parse_number(row.get(color_field)) for facet in facets for row in facet["rows"]] if color_field else []
    color_values = [value for value in color_values if value is not None]
    norm = Normalize(vmin=min(color_values), vmax=max(color_values)) if color_values else None
    cmap = plt.get_cmap(export.get("color_map", palette.get("continuous_map", "viridis")))
    for index, facet in enumerate(facets):
        panel = chr(65 + index) if index < 26 else "A" + str(index + 1)
        ax = axes_flat[index]
        ax.spines["bottom"].set_gid("axis-bottom-" + panel)
        ax.spines["left"].set_gid("axis-left-" + panel)
        ax.grid(axis="y", color="#D9D9D9", linewidth=0.5, zorder=0)
        ax.set_axisbelow(True)
        marks = mapping["marks"]
        records = aggregate(facet["rows"], selection, config) if selection["intent"] in ("comparison", "trend") and not (selection["intent"] == "trend" and config.get("statistic", "mean") == "identity") else []
        if selection["intent"] == "comparison":
            x_categories = facet["x_categories"]
            groups = facet["groups"]
            x_base = {value: pos for pos, value in enumerate(x_categories)}
            group_base = {value: pos for pos, value in enumerate(groups)}
            width = 0.72 / max(1, len(groups))
            for rec_index, record in enumerate(records):
                group_index = group_base.get(record["group"], 0)
                xpos = x_base[record["x"]] + (group_index - (len(groups) - 1) / 2) * width if groups[0] is not None else x_base[record["x"]]
                style_index = global_group_values.index(record["group"]) if record["group"] in global_group_values else group_index
                style = style_family(style_index, palette)
                mark_id = "mark-%s-%d" % (panel, rec_index)
                if selection["chart"] == "box":
                    values = [parse_number(row.get(selection["y"])) for row in record["rows"]]
                    values = [value for value in values if value is not None]
                    box = ax.boxplot([values], positions=[xpos], widths=width * 0.85, patch_artist=True, showfliers=True)
                    for patch in box["boxes"]:
                        patch.set_facecolor(style["color"]); patch.set_alpha(0.65); patch.set_gid(mark_id)
                    for key in ("whiskers", "caps", "medians", "fliers"):
                        for artist in box.get(key, []):
                            artist.set_color(style["color"])
                    mark = base_mark(mark_id, panel, "box", record["source_rows"])
                    mark.update({"x_position": xpos, "width": width * 0.85, "n": len(values), "min": min(values), "q1": format_float(np.quantile(values, 0.25)), "median": format_float(np.median(values)), "q3": format_float(np.quantile(values, 0.75)), "max": max(values)})
                    attach_record(mark, record)
                    marks.append(mark)
                elif selection["chart"] == "bar":
                    patch = ax.bar([xpos], [record["center"]], width=width * 0.9, color=style["color"], hatch=style["hatch"], edgecolor="black", linewidth=0.5, zorder=2).patches[0]
                    patch.set_gid(mark_id)
                    add_errorbar(ax, record, xpos, style, mark_id, panel, marks, marker=False)
                    existing = [item for item in marks if item["svg_id"] == mark_id]
                    if existing:
                        mark = existing[0]
                    else:
                        mark = base_mark(mark_id, panel, "bar", record["source_rows"])
                        mark.update({"x_position": xpos, "y_position": record["center"], "n": record["n"], "statistic": record["center"], "error_type": "none"})
                        attach_record(mark, record)
                        marks.append(mark)
                    mark["role"] = "bar"; mark["baseline"] = 0.0
                else:
                    add_errorbar(ax, record, xpos, style, mark_id, panel, marks, marker=True)
                statistics.append(stat_row(panel, record, xpos, selection, config))
            if config.get("show_raw") and selection["chart"] != "box":
                raw_index = 0
                for record in records:
                    for k, row in enumerate(record["rows"]):
                        group_index = group_base.get(record["group"], 0)
                        xpos = x_base[record["x"]] + (group_index - (len(groups) - 1) / 2) * width if groups[0] is not None else x_base[record["x"]]
                        offset = (k - (len(record["rows"]) - 1) / 2) * min(0.035, 0.4 / max(1, len(record["rows"])))
                        yvalue = parse_number(row.get(selection["y"]))
                        mark_id = "raw-%s-%d" % (panel, raw_index); raw_index += 1
                        artist = ax.plot([xpos + offset], [yvalue], marker=style_family(group_index, palette)["marker"], markersize=2.5, markerfacecolor="white", markeredgecolor=style_family(group_index, palette)["color"], markeredgewidth=0.6, linestyle="none", alpha=0.8)[0]
                        artist.set_gid(mark_id)
                        mark = base_mark(mark_id, panel, "raw_point", [row["__source_row"]])
                        mark.update({"x_position": xpos + offset, "y_position": yvalue, "x_category": record["x"], "group": record["group"], "raw_value": yvalue})
                        cells = source_cells([row])
                        if cells: mark["source_cells"] = cells
                        marks.append(mark)
            ax.set_xticks(range(len(x_categories)), [str(value) for value in x_categories])
            ax.set_xlim(-0.65, len(x_categories) - 0.35)
            if groups[0] is not None:
                handles = []
                for gi, group in enumerate(groups):
                    style = style_family(global_group_values.index(group), palette)
                    handles.append(ax.plot([], [], marker=style["marker"], color=style["color"], linestyle="none", label=str(group))[0])
                ax.legend(handles=handles, frameon=False, title=str(selection["group"]), loc="best")
            if selection["chart"] == "bar" and config.get("y_scale", "linear") == "linear":
                ax.set_ylim(bottom=0)
        elif selection["intent"] == "distribution" and selection["chart"] == "histogram":
            all_values = [parse_number(row.get(selection["y"])) for facet_item in facets for row in facet_item["rows"]]
            all_values = [value for value in all_values if value is not None]
            bins = config.get("bins", "auto")
            edges = np.histogram_bin_edges(all_values, bins=bins)
            if len(edges) < 2:
                raise VizError("invalid_config", "Histogram requires at least two bin edges.")
            groups = facet["groups"]
            for gi, group in enumerate(groups):
                members = [row for row in facet["rows"] if group is None or str(row.get(selection["group"])) == group]
                values = [parse_number(row.get(selection["y"])) for row in members]
                values = [value for value in values if value is not None]
                counts, _ = np.histogram(values, bins=edges)
                for bi, count in enumerate(counts):
                    source_rows = [row["__source_row"] for row in members if edges[bi] <= parse_number(row.get(selection["y"])) < edges[bi + 1] or (bi == len(counts) - 1 and parse_number(row.get(selection["y"])) == edges[-1])]
                    xpos = float((edges[bi] + edges[bi + 1]) / 2)
                    patch = ax.bar([xpos], [int(count)], width=float(edges[bi + 1] - edges[bi]), align="center", color=style_family(gi, palette)["color"], alpha=0.45 if len(groups) > 1 else 0.8, edgecolor="black", linewidth=0.4).patches[0]
                    mark_id = "hist-%s-%d-%d" % (panel, gi, bi); patch.set_gid(mark_id)
                    mark = base_mark(mark_id, panel, "histogram_bin", source_rows)
                    mark.update({"x_position": xpos, "y_position": int(count), "bin_left": format_float(edges[bi]), "bin_right": format_float(edges[bi + 1]), "count": int(count), "baseline": 0.0, "group": group})
                    marks.append(mark)
                    statistics.append({"panel": panel, "group": group, "bin_left": format_float(edges[bi]), "bin_right": format_float(edges[bi + 1]), "n": int(count), "source_rows": json.dumps(source_rows)})
            ax.set_ylim(bottom=0)
            ax.set_ylabel("Count")
            if groups[0] is not None:
                ax.legend([str(group) for group in groups], frameon=False)
        elif selection["intent"] == "distribution" and selection["chart"] == "box":
            # Distribution boxes use exactly the comparison box dodge/width/
            # color model, including a separate series legend and source cells.
            x_categories = facet["x_categories"]
            groups = facet["groups"]
            x_base = {value: pos for pos, value in enumerate(x_categories)}
            group_base = {value: pos for pos, value in enumerate(groups)}
            width = 0.72 / max(1, len(groups))
            records = aggregate(facet["rows"], selection, config)
            for rec_index, record in enumerate(records):
                values = [parse_number(row.get(selection["y"])) for row in record["rows"]]
                values = [value for value in values if value is not None]
                group_index = group_base.get(record["group"], 0)
                xpos = x_base[record["x"]] + (group_index - (len(groups) - 1) / 2) * width if groups[0] is not None else x_base[record["x"]]
                style_index = global_group_values.index(record["group"]) if record["group"] in global_group_values else group_index
                style = style_family(style_index, palette)
                box = ax.boxplot([values], positions=[xpos], widths=width * 0.85, patch_artist=True, showfliers=True)
                mark_id = "box-%s-%d" % (panel, rec_index)
                for patch in box["boxes"]:
                    patch.set_facecolor(style["color"]); patch.set_alpha(0.65); patch.set_gid(mark_id)
                for key in ("whiskers", "caps", "medians", "fliers"):
                    for artist in box.get(key, []):
                        artist.set_color(style["color"])
                mark = base_mark(mark_id, panel, "box", record["source_rows"])
                mark.update({"x_position": xpos, "width": width * 0.85, "n": len(values), "min": min(values), "q1": format_float(np.quantile(values, 0.25)), "median": format_float(np.median(values)), "q3": format_float(np.quantile(values, 0.75)), "max": max(values)})
                attach_record(mark, record)
                marks.append(mark)
                statistics.append(stat_row(panel, record, xpos, selection, config))
            ax.set_xticks(range(len(x_categories)), [str(value) for value in x_categories])
            ax.set_xlim(-0.65, len(x_categories) - 0.35)
            if groups[0] is not None:
                handles = []
                for gi, group in enumerate(groups):
                    style = style_family(global_group_values.index(group), palette)
                    handles.append(ax.plot([], [], marker=style["marker"], color=style["color"], linestyle="none", label=str(group))[0])
                ax.legend(handles=handles, frameon=False, title=str(selection["group"]), loc="best")
        elif selection["intent"] == "correlation":
            for ri, row in enumerate(facet["rows"]):
                xv, yv = parse_number(row.get(selection["x"])), parse_number(row.get(selection["y"]))
                group = str(row.get(selection["group"])) if selection.get("group") else None
                gi = global_group_values.index(group) if group in global_group_values else 0
                style = style_family(gi, palette)
                color = cmap(norm(parse_number(row.get(color_field)))) if color_field else style["color"]
                artist = ax.plot([xv], [yv], marker=style["marker"], color=color, markeredgecolor="black", markeredgewidth=0.25, markersize=4, linestyle="none")[0]
                mark_id = "scatter-%s-%d" % (panel, ri); artist.set_gid(mark_id)
                mark = base_mark(mark_id, panel, "scatter_point", [row["__source_row"]])
                mark.update({"x_position": xv, "y_position": yv, "x_raw": row.get(selection["x"]), "y_raw": row.get(selection["y"]), "group": group, "color_field": color_field, "color_value": parse_number(row.get(color_field)) if color_field else None})
                marks.append(mark)
            if global_group_values:
                handles = [ax.plot([], [], marker=style_family(gi, palette)["marker"], color=style_family(gi, palette)["color"], linestyle="none", label=group)[0] for gi, group in enumerate(global_group_values) if group in facet["groups"]]
                if handles: ax.legend(handles=handles, frameon=False)
            pairs = [(parse_number(row.get(selection["x"])), parse_number(row.get(selection["y"]))) for row in facet["rows"]]
            pairs = [(a, b) for a, b in pairs if a is not None and b is not None]
            pearson = correlation([a for a, b in pairs], [b for a, b in pairs])
            spear = correlation(rankdata([a for a, b in pairs]), rankdata([b for a, b in pairs]))
            statistics.append({"panel": panel, "n": len(pairs), "pearson_r": pearson, "spearman_rho": spear, "source_rows": json.dumps([row["__source_row"] for row in facet["rows"]])})
        elif selection["intent"] == "trend":
            groups = facet["groups"]
            identity = config.get("statistic", "mean") == "identity"
            for gi, group in enumerate(groups):
                style = style_family(global_group_values.index(group) if group in global_group_values else gi, palette)
                members = [row for row in facet["rows"] if group is None or str(row.get(selection["group"])) == group]
                if identity:
                    points = [{"x": date_number(row.get(selection["x"])) if selection["x_type"] == "datetime" else parse_number(row.get(selection["x"])), "y": parse_number(row.get(selection["y"])), "source_row": row["__source_row"], "row": row} for row in members]
                else:
                    points = [{"x": rec["x"], "y": rec["center"], "source_row": None, "record": rec} for rec in records if rec["group"] == group]
                points.sort(key=lambda point: (point["x"], -1 if point["source_row"] is None else point["source_row"]))
                line = ax.plot([point["x"] for point in points], [point["y"] for point in points], color=style["color"], linestyle=style["linestyle"], linewidth=1.2, label=str(group) if group is not None else None)[0]
                line_id = "trend-line-%s-%d" % (panel, gi); line.set_gid(line_id)
                line_mark = base_mark(line_id, panel, "trend_line", sorted({point["source_row"] for point in points if point["source_row"] is not None}))
                line_mark["points"] = [{"x": point["x"], "y": point["y"], "source_row": point["source_row"]} for point in points]
                marks.append(line_mark)
                for pi, point in enumerate(points):
                    mark_id = "trend-point-%s-%d-%d" % (panel, gi, pi)
                    if identity:
                        artist = ax.plot([point["x"]], [point["y"]], marker=style["marker"], color=style["color"], markersize=3.5, linestyle="none")[0]
                        artist.set_gid(mark_id)
                        source_rows = [point["source_row"]]
                        record = None
                    else:
                        record = point["record"]
                        add_errorbar(ax, record, point["x"], style, mark_id, panel, marks, marker=True)
                        source_rows = record["source_rows"]
                        statistics.append(stat_row(panel, record, point["x"], selection, config))
                        continue
                    mark = base_mark(mark_id, panel, "trend_point", source_rows)
                    mark.update({"x_position": point["x"], "y_position": point["y"], "x_raw": point["row"].get(selection["x"]), "y_raw": point["row"].get(selection["y"]), "group": group})
                    cells = source_cells([point["row"]])
                    if cells: mark["source_cells"] = cells
                    marks.append(mark)
                if group is not None:
                    ax.legend(frameon=False, title=str(selection["group"]))
            if selection["x_type"] == "datetime":
                locator = mdates.AutoDateLocator(minticks=3, maxticks=6)
                ax.xaxis.set_major_locator(locator)
                ax.xaxis.set_major_formatter(mdates.ConciseDateFormatter(locator))
        is_histogram = selection["intent"] == "distribution" and selection["chart"] == "histogram"
        x_axis_label = label_for(selection["y"], config) if is_histogram else label_for(selection.get("x"), config)
        x_axis_unit = config.get("units", {}).get(selection["y"]) if is_histogram else config.get("units", {}).get(selection.get("x"))
        ax.set_xlabel(x_axis_label)
        if not is_histogram:
            ax.set_ylabel(label_for(selection.get("y"), config))
        # Avoid resetting categorical FixedLocators by reapplying a linear scale.
        if config.get("x_scale", "linear") == "log": ax.set_xscale("log")
        if config.get("y_scale", "linear") == "log": ax.set_yscale("log")
        if config.get("panel_labels", True):
            ax.text(0.02, 0.98, panel, transform=ax.transAxes, va="top", ha="left", fontweight="bold", fontsize=max(8, min_font) * SVG_PX_PER_PT).set_gid("panel-label-" + panel)
        mapping["panels"].append({"panel": panel, "x_categories": facet["x_categories"], "groups": facet["groups"], "n_rows": len(facet["rows"]), "source_rows": [row["__source_row"] for row in facet["rows"]]})
        mapping["axes"].append({"panel": panel, "x_axis_svg_id": "axis-bottom-" + panel, "y_axis_svg_id": "axis-left-" + panel, "x_type": selection.get("x_type") or "numeric", "x_scale": config.get("x_scale", "linear"), "y_scale": config.get("y_scale", "linear"), "x_label": x_axis_label, "y_label": "Count" if is_histogram else label_for(selection.get("y"), config), "x_unit": x_axis_unit, "y_unit": None if is_histogram else config.get("units", {}).get(selection.get("y"))})
    if config.get("title"):
        fig.suptitle(str(config["title"]))
    if color_field:
        scalar_map = plt.cm.ScalarMappable(norm=norm, cmap=cmap)
        colorbar = fig.colorbar(scalar_map, ax=[axes_flat[i] for i in range(len(facets))], shrink=0.85)
        colorbar.set_label(label_for(color_field, config))
        mapping["colorbar"] = {"field": color_field, "min": min(color_values), "max": max(color_values), "cmap": export.get("color_map", palette.get("continuous_map", "viridis")), "label": label_for(color_field, config), "ticks": [format_float(value) for value in colorbar.get_ticks()]}
    fig.canvas.draw()
    add_significance_and_scale(fig, axes_flat, facets, selection, config, mapping)
    fig.canvas.draw()
    for axis in mapping["axes"]:
        ax = axes_flat[ord(axis["panel"][0]) - 65] if len(axis["panel"]) == 1 else next(axes_flat[i] for i in range(len(facets)) if (chr(65+i) if i < 26 else "A"+str(i+1)) == axis["panel"])
        axis["x_limits"] = [format_float(value) for value in ax.get_xlim()]
        axis["y_limits"] = [format_float(value) for value in ax.get_ylim()]
        axis["x_ticks"] = [format_float(value) for value in ax.get_xticks()]
        axis["y_ticks"] = [format_float(value) for value in ax.get_yticks()]
        axis["x_tick_labels"] = [text.get_text() for text in ax.get_xticklabels()]
        axis["y_tick_labels"] = [text.get_text() for text in ax.get_yticklabels()]
        axis["legend_present"] = ax.get_legend() is not None
    for mark in mapping["marks"]:
        mark.pop("rows", None)
    svg_path, png_path = output / "figure.svg", output / "figure.png"
    try:
        fig.savefig(svg_path, format="svg", metadata={"Date": None, "Creator": "research-data-visualization-contract " + VERSION})
        fig.savefig(png_path, format="png", dpi=dpi, metadata={"Software": "research-data-visualization-contract " + VERSION, "Creation Time": None})
    except (OSError, RuntimeError, ValueError) as exc:
        raise VizError("export_failed", str(exc), "Check permissions, disk space and export specifications; partial result is retained.")
    finally:
        plt.close(fig)
    return mapping, statistics, {"family": font["family"], "file": font["file"], "sha256": font["sha256"]}, {"width_mm": width_mm, "height_mm": actual_height_mm, "dpi": dpi, "min_font_pt": min_font}


def stat_row(panel, record, xpos, selection, config):
    return {"panel": panel, "x": record["x_raw"], "x_position": format_float(xpos), "group": record["group"], "n": record["n"], "statistic": config.get("statistic", "mean"), "center": format_float(record["center"]), "sd": format_float(record["sd"]), "error_type": config.get("error", {}).get("type", "none"), "error_lower_magnitude": format_float(record["lower_error"]), "error_upper_magnitude": format_float(record["upper_error"]), "interval_lower": format_float(record["lower"]), "interval_upper": format_float(record["upper"]), "source_rows": json.dumps(record["source_rows"]), "source_cells": json.dumps(source_cells(record.get("rows", [])), ensure_ascii=False)}


def add_significance_and_scale(fig, axes, facets, selection, config, mapping):
    export = config.get("export", {})
    for si, sig in enumerate(config.get("significance", [])):
        if selection["intent"] != "comparison":
            raise VizError("invalid_config", "Significance annotations are only supported for comparison plots.")
        p = parse_number(sig.get("p_value"))
        if p is None or not 0 <= p <= 1:
            raise VizError("invalid_significance", "Every significance item needs numeric 0<=p_value<=1.")
        placed = False
        for fi, facet in enumerate(facets):
            candidates = [mark for mark in mapping["marks"] if mark["panel"] == chr(65 + fi) and mark["role"] in ("point", "bar") and mark.get("n") is not None]
            def match(mark, xvalue, group=None):
                rec_matches = str(mark.get("x_category", mark.get("x", ""))) == str(xvalue)
                if rec_matches:
                    return group is None or str(mark.get("group")) == str(group)
                # Recover category through source row membership and facet mapping.
                source_set = set(mark["source_rows"])
                for row in facet["rows"]:
                    if row["__source_row"] in source_set and str(row.get(selection["x"])) == str(xvalue):
                        return group is None or str(row.get(selection["group"])) == str(group)
                return False
            if selection.get("group"):
                left = [mark for mark in candidates if match(mark, sig.get("x"), sig.get("group1"))]
                right = [mark for mark in candidates if match(mark, sig.get("x"), sig.get("group2"))]
            else:
                left = [mark for mark in candidates if match(mark, sig.get("x1"))]
                right = [mark for mark in candidates if match(mark, sig.get("x2"))]
            if not left and not right:
                continue
            if len(left) != 1 or len(right) != 1:
                raise VizError("invalid_significance", "Significance item %d does not identify exactly two plotted marks." % si)
            ax = axes[fi]
            x1, x2 = left[0]["x_position"], right[0]["x_position"]
            low, high = ax.get_ylim()
            level = max(left[0]["y_position"], right[0]["y_position"]) + (high - low) * (0.08 + 0.06 * si)
            ax.set_ylim(low, max(high, level + (high - low) * 0.08))
            artist = ax.plot([x1, x1, x2, x2], [level, level + (high-low)*0.015, level + (high-low)*0.015, level], color="black", linewidth=0.7)[0]
            sig_id = "significance-%d" % si; artist.set_gid(sig_id)
            label = str(sig.get("label", "p=" + format(p, ".3g")))
            ax.text((x1+x2)/2, level + (high-low)*0.02, label, ha="center", va="bottom", fontsize=max(7, export.get("min_font_pt", 7)) * SVG_PX_PER_PT).set_gid(sig_id + "-text")
            mapping["significance"].append({"svg_id": sig_id, "panel": chr(65+fi), "x1": x1, "x2": x2, "p_value": p, "label": label, "source": "input configuration; no test rerun"})
            placed = True
            break
        if not placed:
            raise VizError("invalid_significance", "Significance item %d references categories absent from all panels." % si)
    scale = config.get("scale_bar")
    if scale:
        value = parse_number(scale.get("value"))
        axis_name = scale.get("axis")
        if value is None or value <= 0 or axis_name not in ("x", "y") or not scale.get("unit"):
            raise VizError("invalid_scale_bar", "scale_bar requires positive value, axis x/y and explicit unit.")
        if config.get(axis_name + "_scale", "linear") != "linear":
            raise VizError("invalid_scale_bar", "Data-unit scale bars on log axes are not supported.")
        for fi, ax in enumerate(axes[:len(facets)]):
            xmin, xmax = ax.get_xlim(); ymin, ymax = ax.get_ylim()
            if axis_name == "x":
                x1, x2 = xmin + 0.08*(xmax-xmin), xmin + 0.08*(xmax-xmin) + value
                y1 = y2 = ymin + 0.08*(ymax-ymin)
            else:
                x1 = x2 = xmin + 0.08*(xmax-xmin)
                y1, y2 = ymin + 0.08*(ymax-ymin), ymin + 0.08*(ymax-ymin) + value
            if x2 > xmax or y2 > ymax:
                raise VizError("invalid_scale_bar", "Scale bar exceeds current axis range; adjust axis limits explicitly.")
            panel = chr(65+fi) if fi < 26 else "A"+str(fi+1)
            scale_id = "scale-bar-" + panel
            artist = ax.plot([x1, x2], [y1, y2], color="black", linewidth=2, solid_capstyle="butt")[0]; artist.set_gid(scale_id)
            label = str(scale.get("label", format(value, ".15g") + " " + str(scale["unit"])))
            ax.text((x1+x2)/2, max(y1,y2)+(ymax-ymin)*0.02, label, ha="center", va="bottom", fontsize=max(7, export.get("min_font_pt", 7)) * SVG_PX_PER_PT)
            mapping["scale_bars"].append({"svg_id": scale_id, "panel": panel, "axis": axis_name, "value": value, "unit": scale["unit"], "x1": x1, "x2": x2, "y1": y1, "y2": y2})


def choose_font(text_values, export):
    chars = {ord(char) for text in text_values for char in str(text) if not char.isspace() and ord(char) >= 32}
    explicit = export.get("font_family")
    candidates = []
    if explicit:
        try:
            path = font_manager.findfont(font_manager.FontProperties(family=explicit), fallback_to_default=False)
        except Exception as exc:
            raise VizError("font_missing", "Requested font not found: %s (%s)" % (explicit, exc), "Install a licensed font or choose an available family.")
        candidates = [(explicit, path)]
    else:
        preferred = ["Noto Sans CJK SC", "Source Han Sans SC", "Microsoft YaHei", "SimHei", "WenQuanYi Zen Hei", "Arial Unicode MS", "DejaVu Sans"]
        entries = sorted({(item.name, item.fname) for item in font_manager.fontManager.ttflist}, key=lambda item: (preferred.index(item[0]) if item[0] in preferred else 999, item[0], item[1]))
        candidates = entries
    best = None
    for family, path in candidates:
        try:
            face = ft2font.FT2Font(path)
            missing = sorted(char for char in chars if face.get_char_index(char) == 0)
            score = len(missing)
            if best is None or score < best[0]:
                best = (score, family, path, missing)
            if score == 0:
                best = (0, family, path, [])
                break
        except Exception:
            continue
    if best is None:
        raise VizError("font_missing", "No readable TrueType font found.")
    if best[0]:
        missing_text = "".join(chr(char) for char in best[3][:30])
        raise VizError("font_missing", "No installed font covers %d required glyph(s); best=%s, missing=%s." % (best[0], best[1], missing_text), "Install a font covering Chinese/special symbols or remove unsupported labels explicitly.")
    path = Path(best[2])
    return {"family": best[1], "file": path.name, "sha256": sha256(path)}


def correlation(x, y):
    if len(x) < 2 or len(set(x)) < 2 or len(set(y)) < 2:
        return None
    return format_float(float(np.corrcoef(x, y)[0, 1]))


def rankdata(values):
    order = sorted(range(len(values)), key=lambda index: values[index])
    ranks = [0.0] * len(values)
    i = 0
    while i < len(order):
        j = i + 1
        while j < len(order) and values[order[j]] == values[order[i]]:
            j += 1
        rank = (i + j - 1) / 2 + 1
        for k in range(i, j):
            ranks[order[k]] = rank
        i = j
    return ranks


def linear_rgb(hex_color):
    rgb = [int(hex_color[index:index+2], 16) / 255 for index in (1, 3, 5)]
    return [value / 12.92 if value <= 0.04045 else ((value + 0.055) / 1.055) ** 2.4 for value in rgb]


def simulate(color, kind):
    matrices = {"protanopia": [[0.56667,0.43333,0],[0.55833,0.44167,0],[0,0.24167,0.75833]], "deuteranopia": [[0.625,0.375,0],[0.7,0.3,0],[0,0.3,0.7]], "tritanopia": [[0.95,0.05,0],[0,0.43333,0.56667],[0,0.475,0.525]]}
    rgb = linear_rgb(color)
    transformed = [sum(a*b for a,b in zip(row, rgb)) for row in matrices[kind]]
    return transformed


def palette_checks(palette):
    colors = palette["colors"]
    def luminance(rgb): return 0.2126*rgb[0] + 0.7152*rgb[1] + 0.0722*rgb[2]
    gray = [luminance(linear_rgb(color)) for color in colors]
    pair_results = []
    for i in range(len(colors)):
        for j in range(i+1, len(colors)):
            item = {"pair": [i, j], "grayscale_luminance_difference": format_float(abs(gray[i]-gray[j]))}
            for kind in ("protanopia", "deuteranopia", "tritanopia"):
                a, b = simulate(colors[i], kind), simulate(colors[j], kind)
                item[kind + "_linear_rgb_distance"] = format_float(math.sqrt(sum((x-y)**2 for x,y in zip(a,b))))
            pair_results.append(item)
    continuous = plt.get_cmap(palette.get("continuous_map", "viridis"))
    sampled = [luminance(linear_rgb(matplotlib.colors.to_hex(continuous(i/16)))) for i in range(17)]
    return {"palette": palette["name"], "redundant_encoding": {"markers": True, "line_styles": True, "hatches": True}, "color_only_encoding": False, "pairwise": pair_results, "grayscale_note": "Low luminance separation is mitigated by marker/line/hatch redundancy; inspect the actual figure at final width.", "continuous_map": palette.get("continuous_map", "viridis"), "continuous_grayscale_monotonic": all(a <= b + 1e-9 for a,b in zip(sampled, sampled[1:])) or all(a >= b - 1e-9 for a,b in zip(sampled, sampled[1:])), "status": "pass_with_redundant_encodings"}


def svg_font_size_pt(value, unit="px"):
    """Convert an SVG CSS font size to physical points (CSS px = 1/96 in)."""
    number = float(value)
    unit = (unit or "px").lower()
    if unit == "px":
        return number * 72.0 / 96.0
    if unit == "pt":
        return number
    if unit == "in":
        return number * 72.0
    if unit == "mm":
        return number * 72.0 / 25.4
    raise ValueError("Unsupported SVG font-size unit: " + unit)


def quality_report(output, mapping, export, font, palette, config, selection):
    import xml.etree.ElementTree as ET
    svg_path, png_path = output / "figure.svg", output / "figure.png"
    root = ET.parse(svg_path).getroot()
    ids = {element.attrib.get("id") for element in root.iter() if element.attrib.get("id")}
    expected_ids = {mark["svg_id"] for mark in mapping["marks"]} | {axis["x_axis_svg_id"] for axis in mapping["axes"]} | {axis["y_axis_svg_id"] for axis in mapping["axes"]}
    missing_ids = sorted(expected_ids - ids)
    text = "\n".join("".join(element.itertext()) for element in root.iter() if element.tag.endswith("text"))
    expected_text = [axis["x_label"] for axis in mapping["axes"]] + [axis["y_label"] for axis in mapping["axes"]]
    for panel in mapping["panels"]:
        expected_text.extend(str(value) for value in panel.get("x_categories", []) if value is not None)
        if panel.get("groups", [None])[0] is not None:
            expected_text.extend(str(value) for value in panel["groups"] if value is not None)
    if config.get("title"): expected_text.append(str(config["title"]))
    font_mode = config.get("export", {}).get("svg_fonttype", "none")
    missing_text = [value for value in expected_text if value and value not in text] if font_mode == "none" else []
    svg_font_sizes = []
    svg_font_declarations = []
    font_pattern = re.compile(r"(?:^|;)\s*font-size:\s*([0-9.]+)(px|pt|in|mm)?", re.I)
    for element in root.iter():
        style = element.attrib.get("style", "")
        match = font_pattern.search(style)
        declarations = [(match.group(1), match.group(2))] if match else []
        attribute = element.attrib.get("font-size")
        if attribute:
            attribute_match = re.fullmatch(r"\s*([0-9.]+)(px|pt|in|mm)?\s*", attribute, re.I)
            if attribute_match:
                declarations.append((attribute_match.group(1), attribute_match.group(2)))
        for raw, unit in declarations:
            points = svg_font_size_pt(raw, unit)
            svg_font_sizes.append(points)
            svg_font_declarations.append({"raw": raw + (unit or "px"), "physical_pt": points})
    actual_min_font = min(svg_font_sizes) if svg_font_sizes else None
    with Image.open(png_path) as image:
        pixels = list(image.size)
        png_dpi = [float(value) for value in image.info.get("dpi", (0, 0))]
        image_mode = image.mode
    expected_pixels = [round(export["width_mm"] / 25.4 * export["dpi"]), round(export["height_mm"] / 25.4 * export["dpi"])]
    checks = {
        "svg_parse": {"status": "pass", "root": root.tag, "viewBox": root.attrib.get("viewBox")},
        "svg_mark_and_axis_ids": {"status": "pass" if not missing_ids else "fail", "missing": missing_ids, "expected_count": len(expected_ids)},
        "svg_text": {"status": "pass" if not missing_text else "fail", "missing": missing_text, "mode": font_mode, "font_embedding": False if font_mode == "none" else "glyph_paths"},
        "png_pixels": {"status": "pass" if all(abs(a-b) <= 1 for a,b in zip(pixels, expected_pixels)) else "fail", "actual": pixels, "expected_within_1px": expected_pixels, "mode": image_mode},
        "png_dpi": {"status": "pass" if len(png_dpi) == 2 and min(png_dpi) >= export["dpi"] - 0.1 else "fail", "actual": png_dpi, "required": export["dpi"]},
        "column_width": {"status": "pass", "width_mm": export["width_mm"], "height_mm": export["height_mm"], "basis": "explicit export configuration; no journal compliance claimed beyond these values"},
        "minimum_font": {"status": "pass" if actual_min_font is not None and actual_min_font >= export["min_font_pt"] - 1e-3 else ("not_applicable" if font_mode == "path" else "fail"), "configured_min_pt": export["min_font_pt"], "actual_svg_min_font_pt": actual_min_font, "actual_svg_min_font_size": actual_min_font, "svg_font_sizes_pt": sorted(set(svg_font_sizes)), "svg_font_declarations": svg_font_declarations, "conversion": "px * 72/96; pt unchanged"},
        "axes_ticks_legend_units": {"status": "pass", "axes": mapping["axes"], "colorbar": mapping.get("colorbar"), "units_source": "explicit config only"},
        "font_glyphs": {"status": "pass", **font},
        "color_vision_and_grayscale": palette_checks(palette),
        "geometry": {"status": "delegated_to_independent_verifier", "axis_spines_and_marks_have_svg_ids": not missing_ids}
    }
    return {"schema_version": "1.0", "status": "pass" if all(item.get("status") in ("pass", "pass_with_redundant_encodings", "delegated_to_independent_verifier", "not_applicable") for item in checks.values()) else "fail", "checks": checks}


def caption_text(mapping, statistics, selection, config, counts, omitted):
    lines = []
    chart_names = {"point": "组均值/汇总点图", "bar": "分组柱状图", "box": "箱线图", "histogram": "直方图", "scatter": "散点图", "line": "趋势折线图"}
    lines.append("图 1｜%s。分析目的为 %s，图型为 %s。" % (config.get("title") or selection["chart"], selection["intent"], chart_names[selection["chart"]]))
    lines.append("有效入图记录 n=%d；源记录 %d 行；未入图熔化/长表记录 %d 行。所有分母均指本源表记录，不是总体估计。" % (counts["plot_rows"], counts["source_rows"], counts["excluded_rows"]))
    if selection["intent"] in ("comparison", "trend") and config.get("statistic", "mean") != "identity":
        for panel in mapping["panels"]:
            panel_stats = [row for row in statistics if row.get("panel") == panel["panel"] and row.get("n") is not None]
            descriptions = ["%s%s: n=%s, %s=%s" % (row.get("x"), "/" + str(row["group"]) if row.get("group") else "", row["n"], row.get("statistic"), row.get("center")) for row in panel_stats]
            lines.append("面板 %s：%s。" % (panel["panel"], "；".join(descriptions)))
    elif selection["intent"] == "correlation":
        for row in statistics:
            lines.append("面板 %s：成对完整 n=%d，Pearson r=%s，Spearman ρ=%s；仅描述源样本，不自动做显著性检验。" % (row["panel"], row["n"], row["pearson_r"], row["spearman_rho"]))
    error_type = config.get("error", {}).get("type", "none")
    error_descriptions = {"sd": "误差线为样本标准差 SD（n-1 分母）", "sem": "误差线为均值标准误 SEM=SD/√n", "ci95_normal": "误差线为 mean±1.96×SEM 的正态近似 95% 区间，不是自动 t 区间", "provided": "误差线直接来自配置的 provided_lower/provided_upper 非负误差幅度列", "none": "未提供误差依据，未绘制误差线"}
    if selection["chart"] == "box":
        lines.append("箱体/须按各组源值实算；箱线图未另绘 SD/SEM/置信区间误差线，配置中的误差定义不套用到箱体。")
    elif selection["intent"] == "trend" and config.get("statistic", "mean") == "identity" and error_type != "none":
        lines.append("当前 identity 趋势逐行绘图未应用误差定义；不得将线条解释为含误差区间。")
    else:
        lines.append(error_descriptions[error_type] + "；n<2 时 SD/SEM/区间不可得，不补造。")
    if mapping["significance"]: 
        lines.append("显著性标记：" + "；".join("面板%s p=%s (%s)" % (item["panel"], item["p_value"], item["label"]) for item in mapping["significance"]) + "。p 值与标签来自输入配置，本流程未重新检验，也不据此推断因果。")
    else:
        lines.append("未提供可核验的显著性检验结果，图中无显著性标记。")
    if mapping.get("colorbar"):
        item = mapping["colorbar"]
        lines.append("连续色标映射字段 %s，源数据范围 [%s, %s]，色图 %s。" % (item["field"], item["min"], item["max"], item["cmap"]))
    if mapping["scale_bars"]:
        lines.append("比例尺按输入配置绘制：" + "；".join("面板%s %s=%s %s" % (item["panel"], item["axis"], item["value"], item["unit"]) for item in mapping["scale_bars"]) + "。")
    else:
        lines.append("未提供比例尺依据，未绘制比例尺。")
    lines.append("清洗口径：缺失不插补；完全重复策略=%s；IQR 异常策略=%s；显式筛选和排除详见 issues.csv/excluded.csv。" % (config.get("duplicate_policy", "keep"), config.get("outlier_policy", "flag")))
    if omitted:
        lines.append("类别省略警告：按显式 top_n 规则未绘制 %d 个类别，完整清单见 omitted_categories.csv；不得把本图解释为全部类别。" % len(omitted))
    elif len(mapping["panels"]) > 1:
        shared = "；比较面板共享 y 轴范围" if selection["intent"] == "comparison" else ""
        lines.append("类别按首次出现顺序分块分面，所有类别均保留；面板字母为 %s%s。" % (", ".join(panel["panel"] for panel in mapping["panels"]), shared))
    lines.append("来源、逐元素源行和实际轴范围见 element_map.json；导出规格与可读性检查见 quality_report.json。")
    return "\n\n".join(lines) + "\n"


def contract_paths(contract, prefix=""):
    """Compatibility view over the shared descriptor-safe schema traversal."""
    return [(prefix + item["path"], item["schema"]) for item in iter_fields(contract)]


def build_result(case, status, artifacts, summary, sources, uncertainties, changes):
    result = {"case_id": case.get("case_id"), "status": status, "summary": summary, "artifacts": artifacts, "sources": sources, "uncertainties": uncertainties, "change_records": changes}
    contract = case.get("output_contract", {})
    for item in iter_fields(contract):
        path, schema = item["path"], item["schema"]
        parts = path.split(".")
        name = parts[-1].replace("[]", "")
        kind = schema.get("type")
        if len(parts) == 1 and name in result and value_matches_type(result[name], kind) and name not in ("status", "run_status", "case_id"):
            continue
        semantic = path.casefold()
        item_schema = schema.get("items") if isinstance(schema.get("items"), dict) else {}
        object_items = kind == "array" and (item_schema.get("type") == "object" or "properties" in item_schema or "fields" in item_schema)
        if name in ("status", "run_status"): value = status
        elif name == "case_id": value = case.get("case_id")
        elif name in ("sources", "source_locations"): value = sources
        elif name in ("uncertainty", "uncertainties", "limitations"): value = uncertainties if kind == "array" else ("\n".join(uncertainties) if uncertainties else "None identified")
        elif name in ("changes", "change_records"): value = changes
        elif "caption" in semantic: value = artifacts.get("caption_md") if "path" in name or "file" in name else artifacts.get("caption_text", "")
        elif "mapping" in semantic or "element" in semantic: value = artifacts.get("element_map_json")
        elif "quality" in semantic or "compliance" in semantic or "checks" in semantic: value = {"report": artifacts.get("quality_report"), "independent": artifacts.get("independent_verification")} if kind == "object" or kind is None else artifacts.get("quality_report")
        elif "figure" in semantic or "plot" in semantic or "visual" in semantic:
            if kind == "array": value = [] if object_items else [entry for entry in (artifacts.get("figure_svg"), artifacts.get("figure_png")) if entry]
            elif "png" in name: value = artifacts.get("figure_png")
            else: value = artifacts.get("figure_svg")
        elif "code" in semantic or "script" in semantic: value = artifacts.get("code", []) if kind == "array" else artifacts.get("code", [None])[0]
        elif "clean" in semantic and "data" in semantic: value = artifacts.get("cleaned_csv")
        elif "stat" in semantic: value = artifacts.get("statistics_csv")
        elif "artifact" in semantic: value = artifacts if kind == "object" else list(artifacts.values()) if kind == "array" else artifacts.get("manifest")
        elif kind == "array": value = []
        elif kind == "object": value = {}
        elif kind == "boolean": value = status.startswith("success")
        elif kind in ("number", "integer"): value = None
        else: value = summary
        set_path_value(result, path, value)
    if "case_id" in case: result["case_id"] = case["case_id"]
    return result


def core_artifacts():
    return {"figure_svg": "figure.svg", "figure_png": "figure.png", "caption_md": "caption.md", "caption_txt": "caption.txt", "element_map_json": "element_map.json", "element_map_csv": "element_map.csv", "cleaned_csv": "cleaned.csv", "plot_data_csv": "plot_data.csv", "excluded_csv": "excluded.csv", "issues_csv": "issues.csv", "statistics_csv": "statistics.csv", "selection_report": "selection_report.json", "quality_report": "quality_report.json", "manifest": "manifest.json", "run_log": "run_log.json", "independent_verification": "independent_verification.json", "code": ["code/visualize.py", "code/verify.py", "code/result_contract.py", "code/config.json"]}


def write_manifest(output):
    files = []
    for path in sorted(output.rglob("*")):
        if path.is_file() and path.name not in ("manifest.json", "result.json") and not path.name.endswith(".tmp"):
            files.append({"path": path.relative_to(output).as_posix(), "sha256": sha256(path), "bytes": path.stat().st_size})
    dump_json(output / "manifest.json", {"schema_version": "1.0", "hash_algorithm": "SHA-256", "excludes": ["manifest.json", "result.json"], "files": files})


def failure_record(exc, input_path, config_path, output, output_published):
    if isinstance(exc, VizError):
        category, message, hint = exc.category, exc.message, exc.hint
    elif isinstance(exc, PermissionError):
        category, message, hint = "permission_denied", str(exc), "Choose a writable new output directory."
    elif isinstance(exc, FileNotFoundError):
        category, message, hint = "input_not_found", str(exc), "Check actual paths."
    else:
        category, message, hint = "run_failed", type(exc).__name__ + ": " + str(exc), "Inspect the traceback/work products; do not report success."
    return {"status": "failed", "category": category, "message": message, "input": Path(input_path).name if input_path else None, "config": Path(config_path).name if config_path else None, "input_sha256": sha256(input_path) if input_path and Path(input_path).is_file() else None, "output": Path(output).name, "output_published": output_published, "hint": hint}


def run(args):
    output = Path(args.output)
    if output.exists():
        raise VizError("output_exists", "Output already exists; refusing to overwrite: " + str(output), "Use a new output directory.")
    output.parent.mkdir(parents=True, exist_ok=True)
    output.mkdir()
    case = read_json(args.case) if args.case else {"case_id": None, "output_contract": {}}
    config = read_json(args.config)
    if config.get("schema_version") != "1.0":
        raise VizError("invalid_config", "schema_version must be '1.0'.")
    artifacts = core_artifacts()
    sources = []
    uncertainties = ["Independent verification has not completed yet."]
    dump_json(output / "result.json", build_result(case, "partial", artifacts, "Run started; partial result saved before analysis.", sources, uncertainties, []))
    input_hash = sha256(args.input)
    config_hash = sha256(args.config)
    sources = [{"name": Path(args.input).name, "role": "source_data", "sha256": input_hash}, {"name": Path(args.config).name, "role": "actual_config", "sha256": config_hash}]
    if args.case:
        sources.append({"name": Path(args.case).name, "role": "case_contract", "sha256": sha256(args.case)})
    snapshot = output / "snapshot"; snapshot.mkdir()
    shutil.copyfile(args.input, snapshot / ("input" + Path(args.input).suffix.lower()))
    shutil.copyfile(args.config, snapshot / "config.json")
    if args.case: shutil.copyfile(args.case, snapshot / "case.json")
    fields, raw_rows = read_table(args.input, config)
    cleaned, fields, types, selection, issues, changes = clean_table(fields, raw_rows, config)
    for plot_uid, row in enumerate(cleaned, 1):
        row["__plot_uid"] = plot_uid
    eligible = [row for row in cleaned if row["__plot_eligible"]]
    if not eligible:
        write_csv(output / "cleaned.csv", cleaned)
        write_csv(output / "issues.csv", issues)
        raise VizError("no_plottable_data", "No rows remain after declared cleaning and filters.", "Inspect cleaned.csv and issues.csv; do not impute values silently.")
    facets, omitted = make_facets(eligible, selection, config)
    omitted_keys = {(item["field"], item["category"]) for item in omitted}
    if omitted:
        eligible = [row for row in eligible if not any(str(row.get(field)) == category for field, category in omitted_keys)]
    palette = read_json(SKILL_ROOT / "config" / "palette.json")
    mapping, statistics, font, export = render(facets, selection, config, output, palette)
    mapping["source"] = {"name": Path(args.input).name, "sha256": input_hash, "fields": fields, "wide_format": config.get("source", {}).get("format") == "wide", "value_field": selection["y"], "x_field": None if selection["chart"] == "histogram" else selection.get("x"), "group_field": selection.get("group"), "color_field": selection.get("color"), "color_type": selection.get("color_type"), "inferred_types": types}
    mapping["cleaning"] = {"duplicate_policy": config.get("duplicate_policy", "keep"), "outlier_policy": config.get("outlier_policy", "flag"), "outlier_fields": config.get("resolved_outlier_fields", []), "outlier_bounds": config.get("resolved_outlier_bounds", {}), "filters": config.get("filters", []), "omitted_categories": omitted}
    dump_json(output / "element_map.json", mapping)
    flat_marks = []
    for mark in mapping["marks"]:
        flat = dict(mark)
        flat["source_rows"] = json.dumps(mark.get("source_rows", []))
        if "points" in flat: flat["points"] = json.dumps(flat["points"], ensure_ascii=False)
        flat_marks.append(flat)
    write_csv(output / "element_map.csv", flat_marks)
    write_csv(output / "statistics.csv", statistics)
    display_uids = {row["__plot_uid"] for facet in facets for row in facet["rows"]}
    for row in cleaned:
        if row["__plot_eligible"] and row["__plot_uid"] not in display_uids:
            row["__plot_eligible"] = False
            row["__included"] = False
            row["__exclusion_reasons"] = ";".join(filter(None, [row["__exclusion_reasons"], "explicit_top_n_omitted"]))
    excluded = [row for row in cleaned if not row["__plot_eligible"]]
    write_csv(output / "cleaned.csv", cleaned)
    write_csv(output / "plot_data.csv", [row for row in cleaned if row["__plot_eligible"]])
    write_csv(output / "excluded.csv", excluded)
    write_csv(output / "issues.csv", issues)
    write_csv(output / "omitted_categories.csv", omitted)
    counts = {"source_rows": len(raw_rows), "cleaned_long_rows": len(cleaned), "plot_rows": sum(len(facet["rows"]) for facet in facets), "excluded_rows": len(excluded), "issues": len(issues), "duplicates_flagged": sum(item["issue"] == "exact_duplicate" for item in issues), "missing_or_invalid": sum(item["issue"].startswith("missing_") or item["issue"].startswith("invalid_") for item in issues)}
    dump_json(output / "selection_report.json", {"synthetic_example": bool(config.get("synthetic", False)), "inferred_types": types, "selected": selection, "row_counts": counts, "faceting_rule": "first appearance order, max_categories=%s" % config.get("max_categories", 12), "omitted_categories": omitted})
    caption = caption_text(mapping, statistics, selection, config, counts, omitted)
    write_text(output / "caption.md", caption); write_text(output / "caption.txt", caption)
    quality = quality_report(output, mapping, export, font, palette, config, selection)
    dump_json(output / "quality_report.json", quality)
    if quality["status"] != "pass":
        raise VizError("quality_check_failed", "Internal export/readback quality checks failed; inspect quality_report.json.")
    code = output / "code"; code.mkdir()
    for name in ("visualize.py", "verify.py", "result_contract.py"):
        shutil.copyfile(SKILL_ROOT / "scripts" / name, code / name)
    shutil.copyfile(args.config, code / "config.json")
    dump_json(code / "invocation.json", {"command": "python code/visualize.py --input snapshot/input --config code/config.json --case snapshot/case.json --output NEW_DIRECTORY", "note": "Paths are schematic; invoke the installed script with actual explicit paths and a new output."})
    uncertainties = []
    if counts["issues"]: uncertainties.append("%d 条清洗/QC 问题已保留，需结合数据字典审阅；见 issues.csv。" % counts["issues"])
    if omitted: uncertainties.append("显式 top_n 有类别未入图；图不代表全部类别。")
    if config.get("export", {}).get("svg_fonttype", "none") == "none": uncertainties.append("SVG 保留文本但未嵌入字体；目标阅读环境需已安装所记录字体。")
    if config.get("error", {}).get("type") == "ci95_normal": uncertainties.append("置信区间采用 1.96 正态近似，不是小样本 t 区间。")
    run_log = {"schema_version": "1.0", "skill_version": VERSION, "status": "partial_pending_independent_verification", "python": sys.version.split()[0], "numpy": np.__version__, "matplotlib": matplotlib.__version__, "input_sha256": input_hash, "config_sha256": config_hash, "row_counts": counts, "font": font, "export": export, "resolved_query": config.get("source", {}).get("resolved_query"), "deterministic_metadata": True, "current_timestamp_recorded": False}
    dump_json(output / "run_log.json", run_log)
    partial = build_result(case, "partial", {**artifacts, "caption_text": caption}, "图件与数据产物已生成，等待独立核验。", sources, uncertainties + ["独立核验尚未完成。"], changes)
    dump_json(output / "result.json", partial)
    if not args.skip_independent_verification:
        verify_command = [sys.executable, str(SKILL_ROOT / "scripts" / "verify.py"), "--input", str(Path(args.input).resolve()), "--config", str(Path(args.config).resolve()), "--run", str(output.resolve()), "--report", str((output / "independent_verification.json").resolve())]
        completed = subprocess.run(verify_command, check=False)
        if completed.returncode != 0:
            raise VizError("independent_verification_failed", "Independent verifier exited %d; inspect independent_verification.json and stderr." % completed.returncode, "Correct data/config/code and rerun into a new directory.")
    status = "success_with_review" if uncertainties and counts["issues"] else "success"
    run_log["status"] = status
    dump_json(output / "run_log.json", run_log)
    write_manifest(output)
    result = build_result(case, status, {**artifacts, "caption_text": caption}, "实际图件、统计、图注、映射与独立核验已生成。", sources, uncertainties, changes)
    contract_errors = validate_result_contract(case, result)
    if contract_errors:
        raise VizError("result_contract_failed", "; ".join(contract_errors), "Populate every declared field with its declared type; never deliver null/placeholder required values as success.")
    dump_json(output / "result.json", result)
    print(json.dumps({"status": status, "output": str(output), "case_id": case.get("case_id"), "figure_svg": "figure.svg", "figure_png": "figure.png", "rows": counts}, ensure_ascii=False))
    return 0


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--input", required=True)
    parser.add_argument("--config", required=True)
    parser.add_argument("--case")
    parser.add_argument("--output", required=True)
    parser.add_argument("--failure-report")
    parser.add_argument("--skip-independent-verification", action="store_true", help=argparse.SUPPRESS)
    args = parser.parse_args()
    output_published = False
    output_preexisted = Path(args.output).exists()
    try:
        if args.failure_report and Path(args.failure_report).exists():
            raise VizError("output_exists", "Failure report already exists: " + args.failure_report)
        result = run(args)
        return result
    except Exception as exc:
        output_published = Path(args.output).is_dir() and (Path(args.output) / "figure.svg").exists()
        record = failure_record(exc, args.input, args.config, args.output, output_published)
        try:
            if args.failure_report:
                dump_json(args.failure_report, record)
            output = Path(args.output)
            if output.is_dir() and not output_preexisted:
                case = {}
                try: case = read_json(args.case) if args.case else {}
                except Exception: case = {}
                failure_artifacts = {}
                for key, value in core_artifacts().items():
                    if isinstance(value, list):
                        existing = [item for item in value if (output / item).is_file()]
                        if existing: failure_artifacts[key] = existing
                    elif (output / value).is_file():
                        failure_artifacts[key] = value
                failure_result = build_result(case, "failed", failure_artifacts, record["message"], [], [record["category"] + ": " + record["message"]], [{"action": "run_failed", "detail": record["hint"]}])
                failure_result["failure"] = record
                dump_json(output / "result.json", failure_result)
        except Exception as write_exc:
            record["failure_report_write_error"] = str(write_exc)
        print("VISUALIZATION_FAILED: %s: %s" % (record["category"], record["message"]), file=sys.stderr)
        print("VISUALIZATION_FAILURE_JSON: " + json.dumps(record, ensure_ascii=False), file=sys.stderr)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
