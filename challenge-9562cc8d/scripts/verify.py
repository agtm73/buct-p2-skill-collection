#!/usr/bin/env python3
"""Independent source-data, SVG-geometry, PNG-export and contract readback.

This script deliberately does not import visualize.py. It opens the original
source again, derives plotted values, and compares them with serialized marks
and actual SVG coordinates. A nonzero exit means verification failed.
"""
from __future__ import annotations

import argparse
import csv
import json
import math
import re
import sqlite3
import sys
import xml.etree.ElementTree as ET
from collections import Counter
from datetime import datetime
from pathlib import Path

import numpy as np
from PIL import Image

from result_contract import iter_fields, validate as validate_result_contract

VERSION = "2.0.0"
DEFAULT_MISSING = {"": "blank", "NA": "not_available", "N/A": "not_available", "NaN": "not_a_number", "null": "null"}
TOL = 1.5


def load_json(path):
    return json.loads(Path(path).read_text(encoding="utf-8-sig"))


def number(value):
    try:
        result = float(str(value).strip())
        return result if math.isfinite(result) else None
    except (ValueError, TypeError):
        return None


def dt_number(value):
    try:
        parsed = datetime.fromisoformat(str(value).replace("Z", "+00:00"))
        epoch = datetime(1970, 1, 1, tzinfo=parsed.tzinfo) if parsed.tzinfo else datetime(1970, 1, 1)
        return (parsed - epoch).total_seconds() / 86400
    except (ValueError, TypeError):
        return None


def read_original(path, config):
    path = Path(path)
    suffix = path.suffix.lower()
    source = config.get("source", {})
    if suffix in (".csv", ".tsv", ".txt"):
        with path.open("r", encoding=source.get("encoding", "utf-8-sig"), errors="strict", newline="") as handle:
            reader = csv.reader(handle, delimiter=source.get("delimiter", "\t" if suffix == ".tsv" else ","), strict=True)
            fields = next(reader)
            records = []
            for values in reader:
                if len(values) != len(fields):
                    raise ValueError("source row width differs from header")
                records.append(dict(zip(fields, values)))
    elif suffix == ".json":
        payload = load_json(path)
        if source.get("records_key"):
            payload = payload[source["records_key"]]
        fields = []
        for row in payload:
            for key in row:
                if key not in fields: fields.append(key)
        records = [{field: row.get(field, "") for field in fields} for row in payload]
    elif suffix in (".sqlite", ".db"):
        query = source.get("query") or ('SELECT * FROM "' + source["table"].replace('"', '""') + '"')
        connection = sqlite3.connect(path.resolve().as_uri() + "?mode=ro", uri=True)
        try:
            connection.execute("PRAGMA query_only=ON")
            cursor = connection.execute(query)
            fields = [item[0] for item in cursor.description]
            records = [dict(zip(fields, values)) for values in cursor.fetchall()]
        finally:
            connection.close()
    elif suffix == ".xlsx":
        import openpyxl
        workbook = openpyxl.load_workbook(path, read_only=True, data_only=True)
        try:
            worksheet = workbook[source["sheet"]] if source.get("sheet") else workbook[workbook.sheetnames[0]]
            values = list(worksheet.iter_rows(values_only=True))
            fields = [str(value) for value in values[0]]
            records = [dict(zip(fields, row)) for row in values[1:]]
        finally:
            workbook.close()
    else:
        raise ValueError("unsupported source suffix " + suffix)
    for index, row in enumerate(records, 1):
        row["__source_row"] = index
    return fields, records


def is_missing(value, tokens):
    text = str(value if value is not None else "").strip()
    if text in tokens: return True
    return any(text.casefold() == token.casefold() for token in tokens)


def independent_types(rows, config):
    """Infer source roles independently, with explicit column_types winning."""
    tokens = dict(DEFAULT_MISSING); tokens.update(config.get("missing_tokens", {}))
    explicit = config.get("column_types", {})
    fields = []
    for row in rows:
        for field in row:
            if not field.startswith("__") and field not in fields: fields.append(field)
    result = {}
    for field in fields:
        if field in explicit:
            result[field] = explicit[field]
            continue
        values = [row.get(field, "") for row in rows if not is_missing(row.get(field, ""), tokens) and str(row.get(field, "")).strip()]
        if not values:
            result[field] = "categorical"
            continue
        numeric_ratio = sum(number(value) is not None for value in values) / len(values)
        date_ratio = sum(dt_number(value) is not None for value in values) / len(values)
        result[field] = "numeric" if numeric_ratio >= 0.9 else "datetime" if date_ratio >= 0.9 else "categorical"
    return result


def independent_long_rows(fields, records, config, mapping):
    tokens = dict(DEFAULT_MISSING); tokens.update(config.get("missing_tokens", {}))
    policy = config.get("duplicate_policy", "keep")
    seen = {}
    excluded = set()
    for row in records:
        signature = json.dumps({field: str(row.get(field, "")) for field in fields}, ensure_ascii=False, sort_keys=True, default=str)
        if signature in seen:
            if policy == "error": raise ValueError("duplicate policy=error should not have produced a run")
            if policy == "keep_first": excluded.add(row["__source_row"])
        else: seen[signature] = row["__source_row"]
    source = config.get("source", {})
    if source.get("format") == "wide":
        ids = source.get("id_columns", [field for field in fields if field not in source.get("value_columns", [])])
        variable = source.get("variable_name", "变量"); value_name = source.get("value_name", "数值")
        long_rows = []
        for row in records:
            for column in source.get("value_columns", []):
                item = {field: row.get(field) for field in ids}
                item.update({variable: column, value_name: row.get(column), "__source_row": row["__source_row"], "__wide_source_column": column})
                long_rows.append(item)
    else:
        long_rows = [dict(row) for row in records]
    x = mapping["source"].get("x_field"); y = mapping["source"].get("value_field"); group = mapping["source"].get("group_field")
    color = mapping["source"].get("color_field")
    types = independent_types(long_rows, config)
    required = [field for field in (x, y, group) if field]
    if color and mapping["source"].get("color_type") == "numeric" and color not in required:
        required.append(color)
    result = []
    for row in long_rows:
        if row["__source_row"] in excluded: continue
        keep = True
        for field in required:
            value = row.get(field)
            if is_missing(value, tokens): keep = False; continue
            if field == y or (field == x and mapping["axes"][0]["x_type"] == "numeric") or (field == color and mapping["source"].get("color_type") == "numeric"):
                if number(value) is None: keep = False
            if field == x and mapping["axes"][0]["x_type"] == "datetime":
                if dt_number(value) is None: keep = False
        for rule in config.get("filters", []):
            raw = row.get(rule["column"]); op = rule["op"]; target = rule.get("value")
            left, right = number(raw), number(target)
            passed = {"eq": str(raw) == str(target), "ne": str(raw) != str(target), "in": raw in (target if isinstance(target, list) else [target]), "not_in": raw not in (target if isinstance(target, list) else [target]), "is_null": not str(raw or "").strip(), "not_null": bool(str(raw or "").strip())}.get(op)
            if op in ("gt", "ge", "lt", "le"):
                passed = left is not None and right is not None and {"gt": left > right, "ge": left >= right, "lt": left < right, "le": left <= right}[op]
            if not passed: keep = False
        if keep: result.append(row)
    explicit_outliers = config.get("outlier_fields")
    if explicit_outliers is not None:
        if not isinstance(explicit_outliers, list) or any(not isinstance(field, str) or not field for field in explicit_outliers):
            raise ValueError("outlier_fields must be a list of non-empty column names")
        for field in explicit_outliers:
            if types.get(field) != "numeric": raise ValueError("explicit outlier field is not numeric: " + field)
        fields_to_check = list(dict.fromkeys(explicit_outliers))
    else:
        # Role-based defaults only: y, numeric x, and numeric color. Unrelated
        # numeric columns must not silently enter either cleaning or IQR.
        default_outliers = {y}
        if x and mapping["axes"][0]["x_type"] == "numeric" and types.get(x) == "numeric": default_outliers.add(x)
        if color and mapping["source"].get("color_type") == "numeric" and types.get(color) == "numeric": default_outliers.add(color)
        fields_to_check = sorted(default_outliers)
    serialized_fields = mapping.get("cleaning", {}).get("outlier_fields")
    if serialized_fields is not None and list(serialized_fields) != fields_to_check:
        raise ValueError("resolved outlier fields differ from independent role semantics: %r != %r" % (serialized_fields, fields_to_check))
    if config.get("outlier_policy") == "exclude":
        # Same sequential exclusion semantics as the generator: later bounds
        # are computed only from rows still eligible after earlier fields.
        for field in fields_to_check:
            values = sorted(number(row.get(field)) for row in result if number(row.get(field)) is not None)
            if len(values) < 4: continue
            q1, q3 = quantile(values, 0.25), quantile(values, 0.75); iqr = q3-q1
            low, high = q1-1.5*iqr, q3+1.5*iqr
            result = [row for row in result if number(row.get(field)) is None or low <= number(row.get(field)) <= high]
    omitted = {(item["field"], item["category"]) for item in mapping.get("cleaning", {}).get("omitted_categories", [])}
    if omitted:
        result = [row for row in result if not any(str(row.get(field)) == category for field, category in omitted)]
    return result


def quantile(sorted_values, probability):
    if not sorted_values: return None
    position = (len(sorted_values)-1)*probability
    low = int(math.floor(position)); high = int(math.ceil(position))
    fraction = position-low
    return sorted_values[low]*(1-fraction)+sorted_values[high]*fraction


def mean(values): return sum(values)/len(values)


def sample_sd(values):
    if len(values) < 2: return None
    center = mean(values)
    return math.sqrt(sum((value-center)**2 for value in values)/(len(values)-1))


def close(actual, expected, tolerance=1e-8):
    if actual is None or expected is None: return actual is None and expected is None
    return math.isclose(float(actual), float(expected), rel_tol=tolerance, abs_tol=tolerance)


def add_check(report, name, passed, details):
    report["checks"].append({"name": name, "status": "pass" if passed else "fail", "details": details})
    if not passed: report["errors"].append(name + ": " + str(details))


def mark_identity(mark, rows, mapping):
    cells = mark.get("source_cells", [])
    if cells:
        allowed = {(item["source_row"], item["column"]) for item in cells}
        members = [row for row in rows if (row["__source_row"], row.get("__wide_source_column")) in allowed]
    else:
        members = [row for row in rows if row["__source_row"] in set(mark.get("source_rows", []))]
    if not members: return None
    x_field = mapping["source"].get("x_field"); group_field = mapping["source"].get("group_field")
    x_values = {str(row.get(x_field)) for row in members} if x_field else {None}
    groups = {str(row.get(group_field)) for row in members} if group_field else {None}
    return {"members": members, "x": sorted(x_values)[0] if len(x_values)==1 else None, "group": sorted(groups)[0] if len(groups)==1 else None}


def verify_statistics(report, mapping, config, rows):
    selection_chart = mapping["chart"]; intent = mapping["intent"]
    x_field = mapping["source"].get("x_field"); y_field = mapping["source"].get("value_field"); group_field = mapping["source"].get("group_field")
    expected_groups = {}
    for row in rows:
        x_value = str(row.get(x_field)) if x_field else None
        group = str(row.get(group_field)) if group_field else None
        expected_groups[(x_value, group)] = expected_groups.get((x_value, group), 0) + 1
    verified = 0
    geometry_checks = []
    for mark in mapping["marks"]:
        role = mark["role"]
        identity = mark_identity(mark, rows, mapping)
        if role in ("point", "bar", "error_center") and intent in ("comparison", "trend"):
            if not identity or identity["x"] is None:
                add_check(report, "mark_source_identity", False, mark); continue
            values = [number(row.get(y_field)) for row in identity["members"]]
            if any(value is None for value in values) or not values:
                add_check(report, "mark_numeric_values", False, mark["svg_id"]); continue
            statistic = config.get("statistic", "mean")
            expected = values[0] if statistic == "identity" else float(np.median(values)) if statistic == "median" else mean(values)
            passed = close(mark.get("statistic"), expected) and mark.get("n") == len(values)
            error_type = config.get("error", {}).get("type", "none")
            if error_type in ("sd", "sem", "ci95_normal"):
                sd = sample_sd(values)
                expected_error = sd if error_type == "sd" else sd/math.sqrt(len(values)) if sd is not None and error_type == "sem" else 1.96*sd/math.sqrt(len(values)) if sd is not None else None
                if expected_error is None:
                    passed = passed and mark.get("error_type") == "unavailable_n_lt_2"
                else:
                    passed = passed and close(mark.get("error_lower"), expected-expected_error) and close(mark.get("error_upper"), expected+expected_error)
            elif error_type == "provided":
                error = config["error"]
                lower, upper = number(identity["members"][0].get(error["provided_lower"])), number(identity["members"][0].get(error["provided_upper"]))
                passed = passed and close(mark.get("error_lower"), expected-lower) and close(mark.get("error_upper"), expected+upper)
            add_check(report, "source_statistics:" + mark["svg_id"], passed, {"expected_center": expected, "mapped_center": mark.get("statistic"), "n": len(values), "source_rows": mark["source_rows"]})
            verified += 1
        elif role == "box" and intent in ("comparison", "distribution"):
            if not identity or identity["x"] is None:
                add_check(report, "box_source_identity", False, mark); continue
            values = [number(row.get(y_field)) for row in identity["members"]]
            if not values or any(value is None for value in values):
                add_check(report, "box_numeric_values", False, mark["svg_id"]); continue
            ordered = sorted(values)
            expected = {"n": len(values), "min": ordered[0], "q1": quantile(ordered, 0.25), "median": quantile(ordered, 0.5), "q3": quantile(ordered, 0.75), "max": ordered[-1]}
            passed = mark.get("n") == len(values) and all(close(mark.get(key), value) for key, value in expected.items() if key != "n")
            add_check(report, "box_source_statistics:" + mark["svg_id"], passed, {"expected": expected, "mapped": {key: mark.get(key) for key in expected}, "source_rows": mark["source_rows"], "x": identity["x"], "group": identity["group"]})
            verified += 1
        elif role == "raw_point" and identity:
            expected = number(identity["members"][0].get(y_field))
            add_check(report, "raw_value:" + mark["svg_id"], close(mark.get("y_position"), expected), {"expected": expected, "mapped": mark.get("y_position")})
        elif role == "scatter_point" and identity:
            expected_x, expected_y = number(identity["members"][0].get(x_field)), number(identity["members"][0].get(y_field))
            passed = close(mark.get("x_position"), expected_x) and close(mark.get("y_position"), expected_y)
            if mapping.get("colorbar"):
                expected_color = number(identity["members"][0].get(mapping["colorbar"]["field"]))
                passed = passed and close(mark.get("color_value"), expected_color)
            add_check(report, "scatter_value:" + mark["svg_id"], passed, {"expected": [expected_x, expected_y], "mapped": [mark.get("x_position"), mark.get("y_position")]})
        elif role == "trend_point" and identity:
            row = identity["members"][0]
            expected_x = dt_number(row.get(x_field)) if mapping["axes"][0]["x_type"] == "datetime" else number(row.get(x_field))
            expected_y = number(row.get(y_field))
            add_check(report, "trend_value:" + mark["svg_id"], close(mark.get("x_position"), expected_x) and close(mark.get("y_position"), expected_y), {"expected": [expected_x, expected_y]})
        elif role == "histogram_bin":
            left, right = mark["bin_left"], mark["bin_right"]
            expected_members = [row for row in rows if number(row.get(y_field)) is not None and ((left <= number(row.get(y_field)) < right) or (right == max(number(item.get(y_field)) for item in rows if number(item.get(y_field)) is not None) and number(row.get(y_field)) == right))]
            if group_field and mark.get("group") is not None:
                expected_members = [row for row in expected_members if str(row.get(group_field)) == str(mark["group"])]
            add_check(report, "histogram_count:" + mark["svg_id"], mark.get("count") == len(expected_members) and mark.get("y_position") == len(expected_members), {"expected": len(expected_members), "mapped": mark.get("count")})
    aggregate_box = intent == "distribution" and selection_chart == "box"
    if (intent in ("comparison", "trend") and config.get("statistic", "mean") != "identity") or aggregate_box:
        represented = []
        for mark in mapping["marks"]:
            if mark["role"] in ("point", "bar", "error_center", "box"):
                identity = mark_identity(mark, rows, mapping)
                if identity: represented.append((identity["x"], identity["group"]))
        expected_keys = [key for key, count in expected_groups.items() if count]
        # Each facet/source aggregate must have exactly one primary mark; box
        # marks are full primary aggregates, not automatically failed extras.
        add_check(report, "aggregate_group_coverage", Counter(represented) == Counter(expected_keys), {"expected": sorted(expected_keys), "actual": sorted(represented)})
    if intent == "comparison" and not any(mark["role"] in ("point", "bar", "box") for mark in mapping["marks"]):
        add_check(report, "comparison_has_primary_marks", False, "No primary comparison marks")
    if intent == "distribution" and not any(mark["role"] in ("histogram_bin", "box") for mark in mapping["marks"]):
        add_check(report, "distribution_has_primary_marks", False, "No primary distribution marks")
    report["verified_primary_statistics"] = verified


def transform_matrix(text):
    # SVG affine matrix represented as (a,b,c,d,e,f).
    result = (1,0,0,1,0,0)
    if not text: return result
    for name, body in re.findall(r"(matrix|translate|scale)\s*\(([^)]*)\)", text):
        values = [float(item) for item in re.findall(r"[-+]?(?:\d*\.\d+|\d+\.?)(?:[eE][-+]?\d+)?", body)]
        if name == "matrix" and len(values) == 6: current = tuple(values)
        elif name == "translate": current = (1,0,0,1,values[0],values[1] if len(values)>1 else 0)
        elif name == "scale": current = (values[0],0,0,values[1] if len(values)>1 else values[0],0,0)
        else: continue
        result = multiply(result, current)
    return result


def multiply(a, b):
    return (a[0]*b[0]+a[2]*b[1], a[1]*b[0]+a[3]*b[1], a[0]*b[2]+a[2]*b[3], a[1]*b[2]+a[3]*b[3], a[0]*b[4]+a[2]*b[5]+a[4], a[1]*b[4]+a[3]*b[5]+a[5])


def apply(matrix, x, y):
    return (matrix[0]*x+matrix[2]*y+matrix[4], matrix[1]*x+matrix[3]*y+matrix[5])


def path_points(d):
    tokens = re.findall(r"[MmLlHhVvZz]|[-+]?(?:\d*\.\d+|\d+\.?)(?:[eE][-+]?\d+)?", d or "")
    points = []; i = 0; command = None; current = (0.0, 0.0)
    while i < len(tokens):
        if re.match(r"[A-Za-z]", tokens[i]): command = tokens[i]; i += 1
        if command in ("Z", "z"): continue
        if command in ("M", "L", "m", "l"):
            if i+1 >= len(tokens): break
            x, y = float(tokens[i]), float(tokens[i+1]); i += 2
            if command.islower(): x += current[0]; y += current[1]
            current = (x,y); points.append(current)
            if command in ("M", "m"): command = "L" if command == "M" else "l"
        elif command in ("H", "h"):
            x = float(tokens[i]); i += 1
            if command == "h": x += current[0]
            current = (x,current[1]); points.append(current)
        elif command in ("V", "v"):
            y = float(tokens[i]); i += 1
            if command == "v": y += current[1]
            current = (current[0],y); points.append(current)
        else:
            # Curves/arcs are not used for audited line/bar/spine geometry.
            break
    return points


def id_element(root, identifier):
    for element in root.iter():
        if element.attrib.get("id") == identifier: return element
    return None


def geometry(element, matrix=(1,0,0,1,0,0), inside_defs=False):
    matrix = multiply(matrix, transform_matrix(element.attrib.get("transform")))
    inside_defs = inside_defs or element.tag.endswith("defs")
    points = []; anchors = []
    if not inside_defs:
        if element.tag.endswith("path"):
            points.extend(apply(matrix, x, y) for x,y in path_points(element.attrib.get("d")))
        if element.tag.endswith("use"):
            x, y = float(element.attrib.get("x", 0)), float(element.attrib.get("y", 0))
            anchors.append(apply(matrix,x,y))
    for child in list(element):
        child_points, child_anchors = geometry(child, matrix, inside_defs)
        points.extend(child_points); anchors.extend(child_anchors)
    return points, anchors


def bbox(points):
    if not points: return None
    xs, ys = [point[0] for point in points], [point[1] for point in points]
    return min(xs), min(ys), max(xs), max(ys)


def axis_geometry(root, axis):
    bottom = id_element(root, axis["x_axis_svg_id"]); left = id_element(root, axis["y_axis_svg_id"])
    if bottom is None or left is None: raise ValueError("missing axis spine id for panel " + axis["panel"])
    b = bbox(geometry(bottom)[0]); l = bbox(geometry(left)[0])
    if b is None or l is None: raise ValueError("empty axis spine geometry")
    return {"x0": b[0], "x1": b[2], "y_bottom": b[1], "y_top": l[1]}


def scaled(value, limits, scale):
    value, low, high = float(value), float(limits[0]), float(limits[1])
    if scale == "log": value, low, high = math.log10(value), math.log10(low), math.log10(high)
    return (value-low)/(high-low)


def expected_svg(x, y, axis, geometry_box):
    x_fraction = scaled(x, axis["x_limits"], axis["x_scale"])
    y_fraction = scaled(y, axis["y_limits"], axis["y_scale"])
    return (geometry_box["x0"]+x_fraction*(geometry_box["x1"]-geometry_box["x0"]), geometry_box["y_bottom"]-y_fraction*(geometry_box["y_bottom"]-geometry_box["y_top"]))


def independent_x(mark, identity, mapping):
    panel = next(item for item in mapping["panels"] if item["panel"] == mark["panel"])
    if (mapping["intent"] == "comparison" or (mapping["intent"] == "distribution" and mark["role"] == "box")) and identity:
        x_categories = panel["x_categories"]; groups = panel["groups"]
        base = float(x_categories.index(identity["x"]))
        if groups and groups[0] is not None:
            gi = groups.index(identity["group"]); width = 0.72/len(groups)
            base += (gi-(len(groups)-1)/2)*width
        if mark["role"] == "raw_point":
            source_row = mark["source_rows"][0]
            # Recover deterministic within-group offsets from serialized aggregate source order.
            peer_marks = [item for item in mapping["marks"] if item["role"] == "raw_point" and item["panel"] == mark["panel"]]
            # x_category/group are serialized on raw marks; use all raw rows of that aggregate.
            if mark.get("source_cells"):
                pair = (mark["source_cells"][0]["source_row"], mark["source_cells"][0]["column"])
                aggregate = [item for item in mapping["marks"] if item["role"] in ("point", "bar") and item["panel"] == mark["panel"] and pair in {(cell["source_row"], cell["column"]) for cell in item.get("source_cells", [])}]
            else:
                aggregate = [item for item in mapping["marks"] if item["role"] in ("point", "bar") and item["panel"] == mark["panel"] and source_row in item.get("source_rows", [])]
            if aggregate:
                aggregate_rows = aggregate[0]["source_rows"]
                aggregate_cells = aggregate[0].get("source_cells", [])
                if aggregate_cells:
                    aggregate_keys = [(item["source_row"], item["column"]) for item in aggregate_cells]
                    ordered_raw = [item for item in peer_marks if (item["source_cells"][0]["source_row"], item["source_cells"][0]["column"]) in aggregate_keys]
                    ordered_raw.sort(key=lambda item: aggregate_keys.index((item["source_cells"][0]["source_row"], item["source_cells"][0]["column"])))
                else:
                    ordered_raw = [item for item in peer_marks if item["source_rows"][0] in aggregate_rows]
                    ordered_raw.sort(key=lambda item: aggregate_rows.index(item["source_rows"][0]))
                k = ordered_raw.index(mark); n = len(ordered_raw)
                base += (k-(n-1)/2)*min(0.035,0.4/max(1,n))
        return base
    if identity and mapping["intent"] in ("trend", "correlation"):
        raw_x = identity["members"][0].get(mapping["source"].get("x_field"))
        return dt_number(raw_x) if mapping["axes"][0]["x_type"] == "datetime" else number(raw_x)
    return mark.get("x_position")


def svg_font_size_pt(value, unit="px"):
    """Independent CSS unit conversion: 96 px = 72 pt = 1 inch."""
    number = float(value)
    unit = (unit or "px").lower()
    if unit == "px": return number * 72.0 / 96.0
    if unit == "pt": return number
    if unit == "in": return number * 72.0
    if unit == "mm": return number * 72.0 / 25.4
    raise ValueError("unsupported SVG font-size unit " + unit)


def verify_svg(report, svg_path, mapping, config, rows):
    root = ET.parse(svg_path).getroot()
    axis_map = {axis["panel"]: axis for axis in mapping["axes"]}
    geometry_map = {panel: axis_geometry(root, axis) for panel, axis in axis_map.items()}
    text_mode = config.get("export", {}).get("svg_fonttype", "none")
    all_text = "\n".join("".join(element.itertext()) for element in root.iter() if element.tag.endswith("text"))
    if text_mode == "none":
        expected_text = []
        for axis in mapping["axes"]: expected_text.extend([axis["x_label"], axis["y_label"]])
        for panel in mapping["panels"]:
            expected_text.extend(str(value) for value in panel.get("x_categories", []) if value is not None)
            if panel.get("groups", [None])[0] is not None and (mapping["intent"] in ("comparison", "trend", "correlation") or mapping["chart"] == "box"):
                expected_text.extend(str(value) for value in panel["groups"] if value is not None)
        if config.get("title"): expected_text.append(config["title"])
        expected_text.extend(str(item["label"]) for item in mapping.get("significance", []))
        missing = sorted({text for text in expected_text if text and text not in all_text})
        add_check(report, "svg_independent_text", not missing, {"missing": missing, "contains_chinese_or_special": any(ord(char)>127 for char in all_text)})
    else:
        add_check(report, "svg_outlined_text_limitation", True, "Glyph paths mode: text search not applicable; font and geometry remain checked.")
    font_sizes = []
    raw_font_sizes = []
    font_pattern = re.compile(r"(?:^|;)\s*font-size:\s*([0-9.]+)(px|pt|in|mm)?", re.I)
    for element in root.iter():
        match = font_pattern.search(element.attrib.get("style", ""))
        if match:
            points = svg_font_size_pt(match.group(1), match.group(2))
            font_sizes.append(points); raw_font_sizes.append(match.group(1) + (match.group(2) or "px"))
        attribute = element.attrib.get("font-size")
        if attribute:
            attribute_match = re.fullmatch(r"\s*([0-9.]+)(px|pt|in|mm)?\s*", attribute, re.I)
            if attribute_match:
                points = svg_font_size_pt(attribute_match.group(1), attribute_match.group(2))
                font_sizes.append(points); raw_font_sizes.append(attribute)
    minimum = config.get("export", {}).get("min_font_pt", 7)
    if font_sizes:
        add_check(report, "svg_actual_minimum_font", min(font_sizes) >= minimum - 1e-3, {"actual_pt": min(font_sizes), "required_pt": minimum, "all_sizes_pt": sorted(set(font_sizes)), "raw_declarations": sorted(set(raw_font_sizes)), "conversion": "px*72/96"})
    elif text_mode == "none":
        add_check(report, "svg_actual_minimum_font", False, "No font-size declarations found in text SVG")
    for mark in mapping["marks"]:
        if mark["role"] not in ("point", "bar", "raw_point", "scatter_point", "trend_point", "histogram_bin", "box"): continue
        element = id_element(root, mark["svg_id"])
        if element is None:
            add_check(report, "svg_id:" + mark["svg_id"], False, "missing"); continue
        points, anchors = geometry(element)
        box = bbox(points)
        if not anchors and box is None:
            add_check(report, "svg_geometry:" + mark["svg_id"], False, "no path or use anchor"); continue
        identity = mark_identity(mark, rows, mapping)
        x = independent_x(mark, identity, mapping)
        if mark["role"] == "box":
            if box is None or anchors or x is None:
                add_check(report, "svg_box_geometry:" + mark["svg_id"], False, "box patch path or independent grouped x missing"); continue
            axis = axis_map[mark["panel"]]
            center = expected_svg(x, mark["median"], axis, geometry_map[mark["panel"]])
            left = expected_svg(x - mark["width"] / 2, mark["median"], axis, geometry_map[mark["panel"]])
            right = expected_svg(x + mark["width"] / 2, mark["median"], axis, geometry_map[mark["panel"]])
            q1 = expected_svg(x, mark["q1"], axis, geometry_map[mark["panel"]])[1]
            q3 = expected_svg(x, mark["q3"], axis, geometry_map[mark["panel"]])[1]
            mapped_x = close(mark.get("x_position"), x)
            passed = mapped_x and abs((box[0]+box[2])/2-center[0]) <= TOL and abs(box[0]-min(left[0],right[0])) <= TOL and abs(box[2]-max(left[0],right[0])) <= TOL and abs(box[1]-min(q1,q3)) <= TOL and abs(box[3]-max(q1,q3)) <= TOL
            add_check(report, "svg_box_geometry:" + mark["svg_id"], passed, {"actual_box": box, "expected_box": [min(left[0],right[0]),min(q1,q3),max(left[0],right[0]),max(q1,q3)], "independent_x": x, "mapped_x": mark.get("x_position"), "width": mark.get("width"), "tolerance_svg_units": TOL})
            continue
        expected = expected_svg(x, mark["y_position"], axis_map[mark["panel"]], geometry_map[mark["panel"]])
        if anchors:
            actual = anchors[0]
            passed = math.dist(actual, expected) <= TOL
        else:
            actual = ((box[0]+box[2])/2, box[1])
            passed = abs(actual[0]-expected[0]) <= TOL and abs(actual[1]-expected[1]) <= TOL
            if mark["role"] in ("bar", "histogram_bin"):
                baseline = expected_svg(x, mark.get("baseline", 0), axis_map[mark["panel"]], geometry_map[mark["panel"]])
                passed = passed and abs(box[3]-baseline[1]) <= TOL
        add_check(report, "svg_geometry:" + mark["svg_id"], passed, {"actual": actual, "expected": expected, "tolerance_svg_units": TOL})
        if mark.get("error_svg_id"):
            error_element = id_element(root, mark["error_svg_id"])
            error_box = bbox(geometry(error_element)[0]) if error_element is not None else None
            if error_box is None:
                add_check(report, "svg_error_geometry:" + mark["svg_id"], False, "missing error geometry")
            else:
                low = expected_svg(x, mark["error_lower"], axis_map[mark["panel"]], geometry_map[mark["panel"]])[1]
                high = expected_svg(x, mark["error_upper"], axis_map[mark["panel"]], geometry_map[mark["panel"]])[1]
                passed = abs(error_box[1]-min(low,high)) <= TOL and abs(error_box[3]-max(low,high)) <= TOL
                add_check(report, "svg_error_geometry:" + mark["svg_id"], passed, {"actual_y": [error_box[1],error_box[3]], "expected_y": sorted([low,high])})
    for line in [mark for mark in mapping["marks"] if mark["role"] == "trend_line"]:
        element = id_element(root, line["svg_id"]); points, _ = geometry(element)
        expected = [expected_svg(point["x"],point["y"],axis_map[line["panel"]],geometry_map[line["panel"]]) for point in line["points"]]
        passed = len(points) == len(expected) and all(math.dist(a,b) <= TOL for a,b in zip(points,expected))
        add_check(report, "svg_trend_line:" + line["svg_id"], passed, {"actual_vertices": len(points), "expected_vertices": len(expected)})
    for item in mapping.get("scale_bars", []):
        element = id_element(root, item["svg_id"]); points, _ = geometry(element)
        axis = axis_map[item["panel"]]
        xmin, xmax = axis["x_limits"]; ymin, ymax = axis["y_limits"]
        source_scale = config.get("scale_bar", {})
        value = number(source_scale.get("value"))
        if item["axis"] == "x":
            x1 = xmin + 0.08*(xmax-xmin); x2 = x1 + value
            y1 = y2 = ymin + 0.08*(ymax-ymin)
        else:
            x1 = x2 = xmin + 0.08*(xmax-xmin)
            y1 = ymin + 0.08*(ymax-ymin); y2 = y1 + value
        expected = [expected_svg(x1,y1,axis,geometry_map[item["panel"]]), expected_svg(x2,y2,axis,geometry_map[item["panel"]])]
        passed = len(points) >= 2 and close(value,item["value"]) and all(math.dist(a,b) <= TOL for a,b in zip(points,expected))
        add_check(report, "scale_bar:" + item["svg_id"], passed, {"value": item["value"], "unit": item["unit"], "actual": points, "expected": expected})
    for index, item in enumerate(mapping.get("significance", [])):
        source = config.get("significance", [])[index]
        add_check(report, "significance_provenance_%d" % index, close(item["p_value"], number(source["p_value"])) and item["source"].startswith("input configuration"), item)
    if mapping.get("colorbar"):
        field = mapping["colorbar"]["field"]
        values = [number(row.get(field)) for row in rows]; values = [value for value in values if value is not None]
        passed = close(mapping["colorbar"]["min"], min(values)) and close(mapping["colorbar"]["max"], max(values))
        add_check(report, "colorbar_source_range", passed, {"expected": [min(values),max(values)], "mapped": [mapping["colorbar"]["min"],mapping["colorbar"]["max"]]})


def verify_png(report, path, config):
    export = config.get("export", {})
    width = export.get("width_mm",89); dpi = export.get("dpi",300)
    height = export.get("height_mm",70)
    # Multiple facet rows may increase height; SVG physical height is authoritative for that layout.
    with Image.open(path) as image:
        pixels = list(image.size); actual_dpi = [float(value) for value in image.info.get("dpi",(0,0))]
        image.verify()
    expected_width = round(width/25.4*dpi)
    passed = abs(pixels[0]-expected_width)<=1 and len(actual_dpi)==2 and min(actual_dpi)>=dpi-0.1 and pixels[1]>0
    add_check(report, "png_pixels_and_dpi", passed, {"pixels": pixels, "expected_width_within_1px": expected_width, "dpi": actual_dpi, "required_dpi": dpi})


def contract_paths(contract, prefix=""):
    return [prefix + item["path"] for item in iter_fields(contract)]


def verify_contract(report, run):
    result_path = run/"result.json"
    if not result_path.exists():
        add_check(report,"result_contract",False,"result.json missing"); return
    result=load_json(result_path); case_path=run/"snapshot"/"case.json"
    if case_path.exists():
        case=load_json(case_path)
        errors=validate_result_contract(case,result)
        add_check(report,"result_contract",not errors,{"case_id_exact":result.get("case_id")==case.get("case_id"),"declared_paths":contract_paths(case.get("output_contract",{})),"errors":errors})
    else:
        add_check(report,"result_case_snapshot",False,"case snapshot missing; cannot establish original case_id/contract")


def verify_hashes(report, run):
    manifest_path=run/"manifest.json"
    if not manifest_path.exists():
        # During automatic verification the manifest is intentionally written afterwards.
        add_check(report,"manifest_deferred",True,"Manifest is generated after independent verification to include its report."); return
    manifest=load_json(manifest_path); errors=[]
    for item in manifest["files"]:
        path=run/item["path"]
        import hashlib
        actual=hashlib.sha256(path.read_bytes()).hexdigest() if path.is_file() else None
        if actual!=item["sha256"]: errors.append(item["path"])
    add_check(report,"manifest_hashes",not errors,errors)


def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--input",required=True); parser.add_argument("--config",required=True); parser.add_argument("--run",required=True); parser.add_argument("--report",required=True)
    args=parser.parse_args()
    report_path=Path(args.report)
    report={"schema_version":"1.0","status":"failed","generator_imported":False,"checks":[],"errors":[]}
    if report_path.exists():
        print("VERIFICATION_FAILED: refusing to overwrite existing report",file=sys.stderr); return 1
    try:
        config=load_json(args.config); run=Path(args.run); mapping=load_json(run/"element_map.json")
        fields,records=read_original(args.input,config)
        rows=independent_long_rows(fields,records,config,mapping)
        report["source_rows_reread"]=len(records); report["eligible_long_rows_independent"]=len(rows)
        verify_statistics(report,mapping,config,rows)
        verify_svg(report,run/"figure.svg",mapping,config,rows)
        verify_png(report,run/"figure.png",config)
        verify_contract(report,run)
        verify_hashes(report,run)
        report["status"]="pass" if not report["errors"] else "failed"
    except Exception as exc:
        report["errors"].append(type(exc).__name__+": "+str(exc)); report["status"]="failed"
    report_path.parent.mkdir(parents=True,exist_ok=True)
    report_path.write_text(json.dumps(report,ensure_ascii=False,indent=2,sort_keys=True)+"\n",encoding="utf-8")
    print(json.dumps({"status":report["status"],"checks":len(report["checks"]),"errors":report["errors"][:10],"report":str(report_path)},ensure_ascii=False))
    if report["status"]!="pass": print("VERIFICATION_FAILED: independent readback failed",file=sys.stderr); return 1
    return 0


if __name__=="__main__":
    raise SystemExit(main())
