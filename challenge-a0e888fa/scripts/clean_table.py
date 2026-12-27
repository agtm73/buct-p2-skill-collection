#!/usr/bin/env python3
"""Dictionary/workorder-driven, reversible cleaning for CSV/TSV/JSON tables.

Standard library only. Source files are never opened for writing. The output
directory must be new; files are staged in a temporary sibling and renamed only
after all consistency checks pass.
"""
from __future__ import annotations

import argparse
import copy
import csv
import hashlib
import io
import json
import os
import re
import shutil
import sys
import unicodedata
import uuid
from collections import Counter, defaultdict
from datetime import datetime, timedelta, timezone
from decimal import Decimal, InvalidOperation, localcontext
from pathlib import Path

VERSION = "1.0.1"
MISSING_STATES = {
    "not_detected",
    "below_detection_limit",
    "entry_missing",
    "unclassified_missing",
}
REVIEW_STATES = {
    "entry_missing",
    "unclassified_missing",
    "invalid_number",
    "invalid_unit",
    "invalid_date",
    "invalid_value",
    "out_of_range",
    "conversion_not_reversible",
    "duplicate_conflict",
    "near_duplicate_candidate",
    "key_missing",
    "suspected_mojibake",
}


class RulesError(ValueError):
    """The rules file is structurally invalid; nothing was read from the table."""


class InputError(ValueError):
    """The table cannot be parsed as declared (corruption, BOM, encoding mismatch)."""


class OutputExistsError(ValueError):
    """The requested output directory already exists."""


def json_text(value):
    return json.dumps(value, ensure_ascii=False, indent=2, sort_keys=True) + "\n"


def write_json(path, value):
    Path(path).write_text(json_text(value), encoding="utf-8")


def sha256_bytes(data):
    return hashlib.sha256(data).hexdigest()


def sha256_file(path):
    return sha256_bytes(Path(path).read_bytes())


def decimal_text(value):
    if not value.is_finite():
        raise ValueError("non-finite decimal")
    text = format(value, "f")
    return "0" if value == 0 else text


def stringify(value):
    if value is None:
        return ""
    if value is True:
        return "true"
    if value is False:
        return "false"
    if isinstance(value, (dict, list)):
        return json.dumps(value, ensure_ascii=False, separators=(",", ":"))
    return str(value)


def normalize_text(value, operations):
    result = value
    for operation in operations:
        if operation == "trim":
            result = result.strip()
        elif operation == "collapse_whitespace":
            result = " ".join(result.split())
        elif operation == "casefold":
            result = result.casefold()
        elif operation == "unicode_nfkc":
            result = unicodedata.normalize("NFKC", result)
        else:
            raise ValueError("unknown normalization: " + operation)
    return result


def read_rules(path):
    rules = json.loads(Path(path).read_text(encoding="utf-8-sig"), parse_float=str, parse_int=str)
    if rules.get("schema_version") != "1.0":
        raise RulesError("rules.schema_version must be '1.0'")
    fields = rules.get("fields")
    if not isinstance(fields, dict) or not fields:
        raise RulesError("rules.fields must be a non-empty object")
    for name, cfg in fields.items():
        if cfg.get("type", "string") not in ("string", "decimal", "date", "datetime"):
            raise RulesError("unsupported type for field " + name)
        unit_column = cfg.get("unit", {}).get("column")
        if unit_column and unit_column in fields:
            raise RulesError("unit column must not also be a configured value field: " + unit_column)
        for unit_name, conv in cfg.get("unit", {}).get("conversions", {}).items():
            scale = Decimal(str(conv.get("scale", "1")))
            if scale == 0 or not scale.is_finite():
                raise RulesError("zero/non-finite scale for " + name + ":" + unit_name)
            Decimal(str(conv.get("offset", "0")))
        for state in cfg.get("sentinels", {}).values():
            state_name = state if isinstance(state, str) else state.get("state")
            if state_name not in MISSING_STATES - {"unclassified_missing"}:
                raise RulesError("invalid sentinel state for " + name)
    pk = rules.get("primary_key", [])
    if not isinstance(pk, list) or any(key not in fields for key in pk):
        raise RulesError("primary_key must be a list of configured fields")
    duplicates = rules.get("duplicates", {})
    policy = duplicates.get("conflicting_policy", "review")
    if policy not in ("review", "keep_first", "keep_most_complete", "quarantine_all"):
        raise RulesError("invalid duplicates.conflicting_policy")
    if duplicates.get("identical_policy", "keep_first") not in ("keep_first", "review"):
        raise RulesError("invalid duplicates.identical_policy")
    for key in duplicates.get("near_key_fields", []):
        if key not in fields:
            raise RulesError("near duplicate field is not configured: " + key)
    override_ids = set()
    for override in rules.get("row_overrides", []):
        override_id = override.get("id")
        if not override_id or override_id in override_ids:
            raise RulesError("row_overrides require unique non-empty ids")
        override_ids.add(override_id)
        if not isinstance(override.get("when"), dict) or not override["when"]:
            raise RulesError("row override requires a non-empty exact-match when object: " + override_id)
        for key, value in override["when"].items():
            if key not in fields:
                raise RulesError("row override condition field is not configured: " + key)
            if not isinstance(value, (str, int, float, list)):
                raise RulesError("row override condition values must be scalar or list: " + override_id)
        for key, value in override.get("fields", {}).items():
            if key not in fields:
                raise RulesError("row override target field is not configured: " + key)
            if value.get("type", fields[key].get("type", "string")) != fields[key].get("type", "string"):
                raise RulesError("row override cannot change field type: " + key)
    return rules


def merge_config(base, overlay):
    result = copy.deepcopy(base)
    for key, value in overlay.items():
        if isinstance(value, dict) and isinstance(result.get(key), dict):
            result[key] = merge_config(result[key], value)
        else:
            result[key] = copy.deepcopy(value)
    return result


def row_field_configs(rules, raw_row):
    fields = rules["fields"]
    applied = []
    for override in rules.get("row_overrides", []):
        operations = override.get("match_normalization", [])
        matches = True
        for key, expected in override["when"].items():
            actual_normalized = normalize_text(stringify(raw_row.get(key, "")), operations)
            expected_values = expected if isinstance(expected, list) else [expected]
            expected_normalized = [normalize_text(stringify(value), operations) for value in expected_values]
            if actual_normalized not in expected_normalized:
                matches = False
                break
        if matches:
            fields = merge_config(fields, override.get("fields", {}))
            applied.append(override["id"])
    return fields, applied


def read_source(path, rules):
    raw = Path(path).read_bytes()
    source_cfg = rules.get("source", {})
    encoding = source_cfg.get("encoding", "utf-8-sig")
    head = raw[:4096]
    if b"\x00" in head or (head and sum(byte < 9 or 14 <= byte < 32 for byte in head) / len(head) > 0.10):
        raise InputError(
            "input contains NUL/control bytes and is not a text table; if it is PDF, Office or a database export, "
            "transcribe it first with the real tool and record the locator (first bytes: %s)" % head[:8].hex())
    text = raw.decode(encoding)  # strict: no silent replacement characters
    if text.startswith("\ufeff") and not encoding.lower().replace("-", "").endswith("sig"):
        raise InputError(
            "UTF-8 BOM found at the start of the input but source.encoding %r does not strip it; "
            "set source.encoding to 'utf-8-sig' (or confirm the real encoding from the source)" % encoding)
    warnings = []
    delimiter = source_cfg.get("delimiter")
    suffix = Path(path).suffix.lower()
    if suffix == ".json" or source_cfg.get("format") == "json":
        data = json.loads(text, parse_float=str, parse_int=str)
        if isinstance(data, dict):
            data = data.get("records")
        if not isinstance(data, list) or any(not isinstance(row, dict) for row in data):
            raise InputError("JSON input must be an array of objects or {records: [...]}")
        headers = []
        for row in data:
            for key in row:
                if key not in headers:
                    headers.append(key)
        if not headers:
            headers = list(rules["fields"])
        rows = [{key: stringify(row.get(key)) for key in headers} for row in data]
    else:
        if delimiter is None:
            try:
                delimiter = csv.Sniffer().sniff(text[:8192], delimiters=",\t;|").delimiter
                warnings.append("delimiter_detected_from_input")
            except csv.Error:
                delimiter = ","
                warnings.append("delimiter_fallback_comma")
        reader = csv.DictReader(io.StringIO(text), delimiter=delimiter)
        headers = reader.fieldnames or []
        if not headers:
            headers = list(rules["fields"])
            warnings.append("input_has_no_header; configured_columns_used_for_empty_output")
        if len(headers) != len(set(headers)):
            raise InputError("duplicate input column names are not supported")
        rows = []
        for line_number, row in enumerate(reader, start=2):
            if None in row:
                raise InputError("extra delimited values near source line " + str(line_number))
            missing = [key for key, value in row.items() if value is None]
            if missing:
                raise InputError(
                    "missing delimited values near source line %s: %d of %d columns empty (file is truncated or rows are ragged; "
                    "fix the transcription instead of cleaning around it)" % (line_number, len(missing), len(headers)))
            rows.append({key: stringify(row.get(key)) for key in headers})
    absent = [key for key in rules["fields"] if key not in headers]
    if absent and rows:
        raise InputError("configured fields absent from input: " + ", ".join(absent))
    if absent:
        raise InputError("configured fields absent from header: " + ", ".join(absent))
    return {
        "raw": raw,
        "headers": headers,
        "rows": rows,
        "encoding": encoding,
        "delimiter": delimiter,
        "warnings": warnings,
    }


def sentinel_for(raw, cfg):
    sentinels = cfg.get("sentinels", {})
    token = raw.strip() if cfg.get("sentinel_match") == "trim" else raw
    if token in sentinels:
        value = sentinels[token]
        return value if isinstance(value, dict) else {"state": value}
    if raw == "":
        return {"state": cfg.get("blank_state", "unclassified_missing")}
    return None


def base_assessment(record_id, row_number, field, raw):
    return {
        "record_id": record_id,
        "source_row": row_number,
        "field": field,
        "raw_value": raw,
        "output_value": "",
        "qc_status": "ok",
        "actions": [],
    }


def add_action(assessment, action, rule, before=None, after=None, **details):
    item = {"action": action, "rule": rule}
    if before is not None:
        item["from"] = before
    if after is not None:
        item["to"] = after
    if details:
        item["details"] = details
    assessment["actions"].append(item)


def parse_decimal(raw, cfg, assessment, field):
    token = raw.strip() if cfg.get("trim_numeric", True) else raw
    if token != raw:
        add_action(assessment, "format_normalization", "fields.%s.trim_numeric" % field, raw, token)
    separator = cfg.get("thousands_separator")
    if separator:
        token = token.replace(separator, "")
        add_action(assessment, "format_normalization", "fields.%s.thousands_separator" % field, raw, token)
    decimal_separator = cfg.get("decimal_separator")
    if decimal_separator and decimal_separator != ".":
        token = token.replace(decimal_separator, ".")
        add_action(assessment, "format_normalization", "fields.%s.decimal_separator" % field, raw, token)
    try:
        value = Decimal(token)
        if not value.is_finite():
            raise InvalidOperation
        return value
    except (InvalidOperation, ValueError):
        return None


def convert_unit(value, raw_unit, cfg, assessment, field, row_number, record_id):
    unit_cfg = cfg.get("unit", {})
    aliases = unit_cfg.get("aliases", {})
    lookup_unit = raw_unit.strip() if unit_cfg.get("trim", True) else raw_unit
    canonical = aliases.get(lookup_unit, lookup_unit)
    target = unit_cfg.get("target_unit")
    conversions = unit_cfg.get("conversions", {})
    if not canonical or (target and canonical not in conversions) or (not target and aliases and canonical not in set(aliases.values())):
        return None, canonical, target, None
    if canonical != raw_unit:
        add_action(assessment, "unit_alias", "fields.%s.unit.aliases" % field, raw_unit, canonical)
    if target is None:
        return value, canonical, canonical, None
    conversion = conversions[canonical]
    scale = Decimal(str(conversion.get("scale", "1")))
    offset = Decimal(str(conversion.get("offset", "0")))
    with localcontext() as context:
        context.prec = int(unit_cfg.get("precision", 80))
        converted = value * scale + offset
        recovered = (converted - offset) / scale
        exact = recovered == value
    event = {
        "record_id": record_id,
        "source_row": row_number,
        "field": field,
        "raw_value": assessment["raw_value"],
        "source_value": decimal_text(value),
        "source_unit_raw": raw_unit,
        "source_unit_canonical": canonical,
        "target_value": decimal_text(converted),
        "target_unit": target,
        "scale": decimal_text(scale),
        "offset": decimal_text(offset),
        "inverse_recovered_value": decimal_text(recovered),
        "exact_inverse": exact,
        "formula": "target=source*scale+offset; source=(target-offset)/scale",
    }
    if not exact:
        return None, canonical, target, event
    if canonical != target or scale != 1 or offset != 0:
        add_action(
            assessment,
            "unit_conversion",
            "fields.%s.unit.conversions.%s" % (field, canonical),
            decimal_text(value),
            decimal_text(converted),
            source_unit=canonical,
            target_unit=target,
            scale=decimal_text(scale),
            offset=decimal_text(offset),
            exact_inverse=True,
        )
    return converted, canonical, target, event


def process_decimal(raw, cfg, assessment, field, row, row_number, record_id):
    extra = {"source_value": "", "source_unit": "", "unit": "", "lod": ""}
    initial_unit_cfg = cfg.get("unit", {})
    initial_unit_column = initial_unit_cfg.get("column")
    if initial_unit_cfg:
        initial_raw_unit = stringify(row.get(initial_unit_column, "")) if initial_unit_column else stringify(initial_unit_cfg.get("fixed", ""))
        extra["source_unit"] = initial_raw_unit
        extra["unit"] = initial_raw_unit
    sentinel = sentinel_for(raw, cfg)
    if sentinel:
        state = sentinel["state"]
        assessment["qc_status"] = state
        extra["lod"] = stringify(sentinel.get("lod", ""))
        add_action(assessment, "missing_classified", "fields.%s.sentinels/blank_state" % field, raw, "", state=state)
        return "", extra
    value = parse_decimal(raw, cfg, assessment, field)
    if value is None:
        assessment["qc_status"] = "invalid_number"
        add_action(assessment, "invalid_source_retained_in_snapshot", "fields.%s.type" % field, raw, "")
        return "", extra
    extra["source_value"] = decimal_text(value)
    converted = value
    if "unit" in cfg:
        unit_cfg = cfg["unit"]
        unit_column = unit_cfg.get("column")
        raw_unit = stringify(row.get(unit_column, "")) if unit_column else stringify(unit_cfg.get("fixed", ""))
        extra["source_unit"] = raw_unit
        converted, canonical, target, event = convert_unit(value, raw_unit, cfg, assessment, field, row_number, record_id)
        extra["unit"] = (target or canonical or "") if converted is not None else raw_unit
        if event is not None:
            assessment["conversion_event"] = event
        if converted is None:
            assessment["qc_status"] = "conversion_not_reversible" if event is not None else "invalid_unit"
            add_action(assessment, "invalid_source_retained_in_snapshot", "fields.%s.unit" % field, raw, "", raw_unit=raw_unit)
            return "", extra
    if converted == 0:
        assessment["qc_status"] = "true_zero"
    minimum = cfg.get("valid_min")
    maximum = cfg.get("valid_max")
    below = minimum is not None and (converted < Decimal(str(minimum)) if cfg.get("min_inclusive", True) else converted <= Decimal(str(minimum)))
    above = maximum is not None and (converted > Decimal(str(maximum)) if cfg.get("max_inclusive", True) else converted >= Decimal(str(maximum)))
    if below or above:
        assessment["qc_status"] = "out_of_range"
        action = cfg.get("out_of_range_action", "flag")
        if action == "error":
            raise ValueError("out-of-range value at row %s field %s" % (row_number, field))
        output = "" if action == "null" else decimal_text(converted)
        add_action(assessment, "out_of_range_" + action, "fields.%s.valid_min/valid_max" % field, raw, output)
        return output, extra
    return decimal_text(converted), extra


def timezone_value(name):
    if name in ("UTC", "Z", "+00:00", "-00:00"):
        return timezone.utc
    match = re.fullmatch(r"([+-])(\d{2}):(\d{2})", name or "")
    if match:
        hours, minutes = int(match.group(2)), int(match.group(3))
        if hours > 23 or minutes > 59:
            raise ValueError("invalid UTC offset: " + name)
        delta = timedelta(hours=hours, minutes=minutes)
        return timezone(delta if match.group(1) == "+" else -delta)
    from zoneinfo import ZoneInfo
    return ZoneInfo(name)


def process_temporal(raw, cfg, assessment, field, temporal_type):
    sentinel = sentinel_for(raw, cfg)
    if sentinel:
        assessment["qc_status"] = sentinel["state"]
        add_action(assessment, "missing_classified", "fields.%s.sentinels/blank_state" % field, raw, "", state=sentinel["state"])
        return ""
    formats = cfg.get("input_formats")
    if not formats:
        assessment["qc_status"] = "invalid_date"
        add_action(assessment, "invalid_source_retained_in_snapshot", "fields.%s.input_formats_required" % field, raw, "")
        return ""
    parsed = None
    for format_string in formats:
        try:
            parsed = datetime.strptime(raw, format_string)
            break
        except ValueError:
            pass
    if parsed is None:
        assessment["qc_status"] = "invalid_date"
        add_action(assessment, "invalid_source_retained_in_snapshot", "fields.%s.input_formats" % field, raw, "")
        return ""
    if temporal_type == "date":
        output = parsed.date().isoformat()
    else:
        target_timezone = cfg.get("target_timezone")
        if target_timezone:
            if parsed.tzinfo is None:
                source_timezone = cfg.get("source_timezone")
                if not source_timezone:
                    assessment["qc_status"] = "invalid_date"
                    add_action(assessment, "timezone_unspecified", "fields.%s.source_timezone" % field, raw, "")
                    return ""
                parsed = parsed.replace(tzinfo=timezone_value(source_timezone))
            parsed = parsed.astimezone(timezone_value(target_timezone))
        output = parsed.isoformat()
    if output != raw:
        add_action(assessment, "temporal_normalization", "fields.%s.input_formats" % field, raw, output)
    return output


def mojibake_candidate(value):
    """Return the re-decoded string when `value` looks like UTF-8 misdecoded as cp1252/latin-1.

    Detection only; the engine never applies the repair. U+FFFD can only appear when
    the source itself contains it (decoding is strict).
    """
    if "\ufffd" in value:
        return "contains U+FFFD replacement character"
    for codec in ("cp1252", "latin-1"):
        try:
            repaired = value.encode(codec).decode("utf-8")
        except (UnicodeEncodeError, UnicodeDecodeError):
            continue
        if repaired != value:
            return repaired
    return None


def process_string(raw, cfg, assessment, field):
    sentinel = sentinel_for(raw, cfg)
    if sentinel:
        assessment["qc_status"] = sentinel["state"]
        add_action(assessment, "missing_classified", "fields.%s.sentinels/blank_state" % field, raw, "", state=sentinel["state"])
        return ""
    value = raw
    repairs = cfg.get("text_repairs", {})
    if value in repairs:
        repaired = repairs[value]
        add_action(assessment, "encoding_repair", "fields.%s.text_repairs" % field, value, repaired)
        value = repaired
    normalized = normalize_text(value, cfg.get("normalization", []))
    if normalized != value:
        add_action(assessment, "format_normalization", "fields.%s.normalization" % field, value, normalized)
    value = normalized
    if value:
        candidate = mojibake_candidate(value)
        if candidate:
            assessment["qc_status"] = "suspected_mojibake"
            add_action(
                assessment,
                "suspected_mojibake",
                "engine.mojibake_check",
                raw,
                value,
                evidence=candidate,
                note="value retained unchanged; configure fields.%s.text_repairs only from the dictionary/workorder" % field,
            )
    pattern = cfg.get("pattern")
    allowed = cfg.get("allowed_values")
    invalid = (pattern and re.fullmatch(pattern, value) is None) or (allowed is not None and value not in allowed)
    if invalid:
        assessment["qc_status"] = "invalid_value"
        action = cfg.get("invalid_string_action", "flag")
        output = "" if action == "null" else value
        add_action(assessment, "invalid_value_" + action, "fields.%s.pattern/allowed_values" % field, raw, output)
        return output
    return value


def output_headers(source_headers, fields):
    metadata = ["__record_id", "__source_row", "__row_qc", "__requires_review", "__duplicate_group", "__disposition"]
    result = metadata + list(source_headers)
    for field, cfg in fields.items():
        result.extend([field + "__raw", field + "__qc"])
        if cfg.get("type") == "decimal":
            result.extend([field + "__source_value", field + "__source_unit", field + "__unit", field + "__lod"])
    return result


def process_rows(source, rules):
    fields = rules["fields"]
    processed = []
    assessments = []
    conversions = []
    for index, raw_row in enumerate(source["rows"], start=1):
        record_id = "row-%06d" % index
        row_number = index + (1 if source["delimiter"] is not None else 0)
        row_fields, applied_overrides = row_field_configs(rules, raw_row)
        out = {key: raw_row.get(key, "") for key in source["headers"]}
        out.update({"__record_id": record_id, "__source_row": row_number, "__duplicate_group": "", "__disposition": "retained"})
        row_qc = []
        for field, cfg in row_fields.items():
            raw = raw_row.get(field, "")
            assessment = base_assessment(record_id, row_number, field, raw)
            assessment["applied_overrides"] = applied_overrides
            field_type = cfg.get("type", "string")
            if field_type == "decimal":
                value, extra = process_decimal(raw, cfg, assessment, field, raw_row, row_number, record_id)
                for suffix, item in extra.items():
                    out[field + "__" + suffix] = item
                unit_column = cfg.get("unit", {}).get("column")
                if unit_column and extra.get("unit"):
                    out[unit_column] = extra["unit"]
            elif field_type in ("date", "datetime"):
                value = process_temporal(raw, cfg, assessment, field, field_type)
            else:
                value = process_string(raw, cfg, assessment, field)
            if not assessment["actions"]:
                add_action(assessment, "retain", "fields.%s" % field, raw, value)
            if "conversion_event" in assessment:
                conversions.append(assessment.pop("conversion_event"))
            assessment["output_value"] = value
            out[field] = value
            out[field + "__raw"] = raw
            out[field + "__qc"] = assessment["qc_status"]
            row_qc.append(assessment["qc_status"])
            assessments.append(assessment)
        out["__row_qc"] = ";".join(sorted(set(row_qc))) if row_qc else "not_assessed"
        out["__requires_review"] = any(state in REVIEW_STATES for state in row_qc)
        processed.append({"raw": raw_row, "out": out, "signature": [raw_row.get(h, "") for h in source["headers"]]})
    return processed, assessments, conversions


def row_action(record, action, group, rule, disposition):
    return {
        "record_id": record["out"]["__record_id"],
        "source_row": record["out"]["__source_row"],
        "field": "__row__",
        "raw_value": "",
        "output_value": disposition,
        "qc_status": action,
        "actions": [{"action": action, "rule": rule, "details": {"group_id": group}}],
    }


def resolve_duplicates(processed, rules, headers):
    pk = rules.get("primary_key", [])
    cfg = rules.get("duplicates", {})
    duplicate_rows = []
    row_actions = []
    group_counter = 0
    groups = defaultdict(list)
    for record in processed:
        key_values = [record["out"].get(key, "") for key in pk]
        if pk and any(value == "" for value in key_values):
            record["out"]["__requires_review"] = True
            record["out"]["__row_qc"] += ";key_missing"
            row_actions.append(row_action(record, "key_missing", "", "primary_key", "retained"))
        elif pk:
            groups[tuple(key_values)].append(record)
    for key, members in groups.items():
        if len(members) < 2:
            continue
        group_counter += 1
        group = "pk-dup-%04d" % group_counter
        identical = all(member["signature"] == members[0]["signature"] for member in members)
        if identical:
            policy = cfg.get("identical_policy", "keep_first")
            selected = members[0] if policy == "keep_first" else None
        else:
            policy = cfg.get("conflicting_policy", "review")
            selected = None
            if policy == "keep_first":
                selected = members[0]
            elif policy == "keep_most_complete":
                def completeness(member):
                    return sum(
                        member["out"].get(field, "") != "" and member["out"].get(field + "__qc") in ("ok", "true_zero")
                        for field in rules["fields"]
                    )
                selected = max(enumerate(members), key=lambda pair: (completeness(pair[1]), -pair[0]))[1]
        for member in members:
            is_selected = member is selected
            if policy == "quarantine_all":
                disposition = "quarantined"
            elif selected is not None:
                disposition = "retained" if is_selected else "quarantined"
            else:
                disposition = "retained"
            action = "duplicate_identical" if identical else "duplicate_conflict"
            if disposition == "quarantined":
                member["out"]["__disposition"] = "quarantined"
                member["out"]["__requires_review"] = True
            if not identical:
                member["out"]["__requires_review"] = True
            member["out"]["__row_qc"] += ";" + action
            member["out"]["__duplicate_group"] = group
            duplicate_rows.append({
                "group_id": group,
                "group_type": "primary_key",
                "normalized_key": json.dumps(dict(zip(pk, key)), ensure_ascii=False),
                "record_id": member["out"]["__record_id"],
                "source_row": member["out"]["__source_row"],
                "identical_source_row": identical,
                "policy": policy,
                "selected": is_selected,
                "disposition": disposition,
            })
            row_actions.append(row_action(member, action, group, "duplicates." + ("identical_policy" if identical else "conflicting_policy"), disposition))
    near_fields = cfg.get("near_key_fields", [])
    near_groups = defaultdict(list)
    for record in processed:
        values = []
        for field in near_fields:
            field_cfg = rules["fields"][field]
            operations = cfg.get("near_normalization", field_cfg.get("normalization", ["trim", "casefold"]))
            values.append(normalize_text(record["out"].get(field, ""), operations))
        if near_fields and all(values) and pk:
            near_groups[tuple(values)].append(record)
    near_count = 0
    for key, members in near_groups.items():
        true_keys = {tuple(member["out"].get(field, "") for field in pk) for member in members}
        if len(members) < 2 or len(true_keys) < 2:
            continue
        near_count += 1
        group = "near-candidate-%04d" % near_count
        for member in members:
            old = member["out"]["__duplicate_group"]
            member["out"]["__duplicate_group"] = (old + ";" + group).strip(";")
            member["out"]["__row_qc"] += ";near_duplicate_candidate"
            member["out"]["__requires_review"] = True
            duplicate_rows.append({
                "group_id": group,
                "group_type": "near_candidate",
                "normalized_key": json.dumps(dict(zip(near_fields, key)), ensure_ascii=False),
                "record_id": member["out"]["__record_id"],
                "source_row": member["out"]["__source_row"],
                "identical_source_row": False,
                "policy": "review_only",
                "selected": False,
                "disposition": member["out"]["__disposition"],
            })
            row_actions.append(row_action(member, "near_duplicate_candidate", group, "duplicates.near_key_fields", member["out"]["__disposition"]))
    return duplicate_rows, row_actions


def write_csv(path, headers, rows):
    with Path(path).open("w", encoding="utf-8", newline="") as handle:
        writer = csv.DictWriter(handle, fieldnames=headers, extrasaction="ignore", lineterminator="\n")
        writer.writeheader()
        for row in rows:
            writer.writerow(row)


def make_report(case_id, source_path, source, rules, processed, assessments, conversions, duplicate_rows, row_actions, issues, cleaned_count, quarantined_count):
    input_count = len(processed)
    field_qc = Counter(item["qc_status"] for item in assessments)
    field_actions = Counter(action["action"] for item in assessments for action in item["actions"])
    row_action_counts = Counter(action["action"] for item in row_actions for action in item["actions"])
    metrics = {}
    for field in rules["fields"]:
        own = [item for item in assessments if item["field"] == field]
        counts = Counter(item["qc_status"] for item in own)
        missing = sum(counts[state] for state in MISSING_STATES)
        metrics[field] = {
            "source_rows": len(own),
            "qc_counts": dict(sorted(counts.items())),
            "missing_not_detected_or_lod_count": missing,
            "missing_not_detected_or_lod_fraction_of_source_rows": (missing / len(own)) if own else None,
            "action_counts": dict(sorted(Counter(action["action"] for item in own for action in item["actions"]).items())),
        }
    pk_groups = {item["group_id"] for item in duplicate_rows if item["group_type"] == "primary_key"}
    near_groups = {item["group_id"] for item in duplicate_rows if item["group_type"] == "near_candidate"}
    checks = {
        "row_balance": cleaned_count + quarantined_count == input_count,
        "field_assessment_count": len(assessments) == input_count * len(rules["fields"]),
        "cleaned_csv_row_count": cleaned_count == sum(item["out"]["__disposition"] == "retained" for item in processed),
        "quarantine_csv_row_count": quarantined_count == sum(item["out"]["__disposition"] == "quarantined" for item in processed),
        "issues_recomputed_from_assessments": len(issues) == sum(
            item["qc_status"] not in ("ok", "true_zero") or any(action["action"] != "retain" for action in item["actions"])
            for item in assessments
        ),
        "unit_conversion_actions_have_exact_inverse": field_actions.get("unit_conversion", 0) == sum(
            item["exact_inverse"] and (item["source_unit_canonical"] != item["target_unit"] or Decimal(item["scale"]) != 1 or Decimal(item["offset"]) != 0)
            for item in conversions
        ),
        "invalid_or_nonreversible_values_withheld": all(
            item["out"].get(field + "__qc") not in ("invalid_number", "invalid_unit", "conversion_not_reversible") or item["out"].get(field) == ""
            for item in processed for field in rules["fields"]
        ),
    }
    review_count = sum(bool(item["out"]["__requires_review"]) for item in processed)
    uncertainties = []
    indirect_unit_columns = {cfg.get("unit", {}).get("column") for cfg in rules["fields"].values()}
    unconfigured = [field for field in source["headers"] if field not in rules["fields"] and field not in indirect_unit_columns]
    if unconfigured:
        uncertainties.append("Unconfigured columns were copied without semantic validation: " + ", ".join(unconfigured))
    for state in sorted(REVIEW_STATES & set(field_qc)):
        uncertainties.append("Review required for source cells classified as " + state)
    mojibake_fields = sorted({item["field"] for item in assessments if item["qc_status"] == "suspected_mojibake"})
    if mojibake_fields:
        uncertainties.append(
            "Possible mojibake detected in %s (%d cells): values look like UTF-8 misdecoded as cp1252/latin-1 and were retained unchanged; "
            "confirm the source encoding and add dictionary-backed text_repairs before publishing."
            % (", ".join(mojibake_fields), field_qc["suspected_mojibake"]))
    if near_groups:
        uncertainties.append("Near-duplicate candidates were retained and require human confirmation.")
    if any(item["qc_status"] == "duplicate_conflict" for item in row_actions):
        uncertainties.append("Conflicting primary-key rows were handled only by the explicit configured policy.")
    if input_count == 0:
        uncertainties.append("Input has no records; no content-level quality conclusion can be drawn.")
        status = "empty_input"
    elif review_count or quarantined_count:
        status = "success_with_review"
    else:
        status = "success"
    report = {
        "report_version": VERSION,
        "case_id": case_id,
        "scope": "source-table cleaning only; no population inference and no imputation",
        "status": status,
        "source": {
            "locator": str(source_path),
            "filename": Path(source_path).name,
            "sha256": sha256_bytes(source["raw"]),
            "bytes": len(source["raw"]),
            "encoding": source["encoding"],
            "delimiter": source["delimiter"],
            "read_warnings": source["warnings"],
        },
        "counts": {
            "input_rows": input_count,
            "cleaned_rows": cleaned_count,
            "quarantined_rows": quarantined_count,
            "rows_requiring_review": review_count,
            "field_assessments": len(assessments),
            "issue_rows": len(issues),
        },
        "field_qc_counts": dict(sorted(field_qc.items())),
        "field_action_counts": dict(sorted(field_actions.items())),
        "row_action_counts": dict(sorted(row_action_counts.items())),
        "applied_row_override_counts": dict(sorted(Counter(override for item in assessments for override in item.get("applied_overrides", [])).items())),
        "field_metrics": metrics,
        "duplicates": {
            "primary_key_group_count": len(pk_groups),
            "near_candidate_group_count": len(near_groups),
            "duplicate_log_rows": len(duplicate_rows),
            "quarantined_duplicate_rows": sum(item["group_type"] == "primary_key" and item["disposition"] == "quarantined" for item in duplicate_rows),
        },
        "conversions": {
            "event_count": len(conversions),
            "exact_inverse_count": sum(item["exact_inverse"] for item in conversions),
            "failed_or_nonreversible_count": sum(not item["exact_inverse"] for item in conversions),
        },
        "unconfigured_columns": unconfigured,
        "uncertainties": uncertainties + source["warnings"],
        "consistency": {"checks": checks, "passed": all(checks.values())},
    }
    return report


def make_markdown_report(report):
    counts = report["counts"]
    lines = [
        "# Data quality report",
        "",
        "Scope: source-table transcription cleaning; no population inference or imputation.",
        "",
        "- case_id: `" + str(report["case_id"]) + "`",
        "- status: **" + report["status"] + "**",
        "- source: `" + report["source"]["filename"] + "`",
        "- source SHA-256: `" + report["source"]["sha256"] + "`",
        "",
        "## Counts computed from emitted artifacts",
        "",
        "| metric | value |",
        "|---|---:|",
    ]
    for key, value in counts.items():
        lines.append("| " + key + " | " + str(value) + " |")
    lines.extend(["", "## Field QC", "", "| field | source rows | missing/ND/BDL | fraction of source rows | QC counts |", "|---|---:|---:|---:|---|"])
    for field, metric in report["field_metrics"].items():
        fraction = metric["missing_not_detected_or_lod_fraction_of_source_rows"]
        lines.append("| %s | %d | %d | %s | %s |" % (
            field,
            metric["source_rows"],
            metric["missing_not_detected_or_lod_count"],
            "n/a" if fraction is None else ("%.6f" % fraction),
            json.dumps(metric["qc_counts"], ensure_ascii=False, sort_keys=True),
        ))
    lines.extend([
        "",
        "## Duplicate and conversion reconciliation",
        "",
        "```json",
        json.dumps({"duplicates": report["duplicates"], "conversions": report["conversions"]}, ensure_ascii=False, indent=2, sort_keys=True),
        "```",
        "",
        "## Consistency checks",
        "",
        "```json",
        json.dumps(report["consistency"], ensure_ascii=False, indent=2, sort_keys=True),
        "```",
        "",
        "## Uncertainty and manual review",
        "",
    ])
    lines.extend("- " + item for item in report["uncertainties"])
    if not report["uncertainties"]:
        lines.append("- None generated by the configured rules; this is not a claim of source completeness.")
    lines.append("")
    return "\n".join(lines)


def run(input_path, rules_path, output_path, case_id):
    output = Path(output_path).resolve()
    if output.exists():
        raise OutputExistsError("output path already exists; refusing to overwrite: " + str(output))
    source_path = Path(input_path).resolve()
    rules_file = Path(rules_path).resolve()
    if output == source_path or output == rules_file:
        raise ValueError("output cannot overwrite an input")
    rules_hash = sha256_file(rules_file)
    rules = read_rules(rules_file)
    source = read_source(source_path, rules)
    output.parent.mkdir(parents=True, exist_ok=True)
    # Path.mkdir inherits the parent ACL on Windows; tempfile.mkdtemp may not.
    temporary = output.parent / ("." + output.name + ".tmp-" + uuid.uuid4().hex)
    temporary.mkdir()
    try:
        (temporary / "snapshot").mkdir()
        snapshot_name = source_path.name if source_path.name != "rules.json" else "source_rules.json"
        shutil.copyfile(source_path, temporary / "snapshot" / snapshot_name)
        shutil.copyfile(rules_file, temporary / "snapshot" / "rules.json")
        processed, assessments, conversions = process_rows(source, rules)
        duplicate_rows, row_actions = resolve_duplicates(processed, rules, source["headers"])
        headers = output_headers(source["headers"], rules["fields"])
        retained = [item["out"] for item in processed if item["out"]["__disposition"] == "retained"]
        quarantined = [item["out"] for item in processed if item["out"]["__disposition"] == "quarantined"]
        issues = [
            item for item in assessments
            if item["qc_status"] not in ("ok", "true_zero") or any(action["action"] != "retain" for action in item["actions"])
        ]
        write_csv(temporary / "cleaned.csv", headers, retained)
        write_csv(temporary / "quarantine.csv", headers, quarantined)
        issue_headers = ["record_id", "source_row", "field", "raw_value", "output_value", "qc_status", "applied_overrides", "actions"]
        write_csv(temporary / "issues.csv", issue_headers, [{**item, "applied_overrides": json.dumps(item.get("applied_overrides", []), ensure_ascii=False), "actions": json.dumps(item["actions"], ensure_ascii=False)} for item in issues])
        with (temporary / "field_actions.jsonl").open("w", encoding="utf-8", newline="\n") as handle:
            for item in assessments:
                handle.write(json.dumps(item, ensure_ascii=False, sort_keys=True) + "\n")
        write_csv(temporary / "duplicates.csv", ["group_id", "group_type", "normalized_key", "record_id", "source_row", "identical_source_row", "policy", "selected", "disposition"], duplicate_rows)
        write_csv(temporary / "conversions.csv", ["record_id", "source_row", "field", "raw_value", "source_value", "source_unit_raw", "source_unit_canonical", "target_value", "target_unit", "scale", "offset", "inverse_recovered_value", "exact_inverse", "formula"], conversions)
        report = make_report(case_id, source_path, source, rules, processed, assessments, conversions, duplicate_rows, row_actions, issues, len(retained), len(quarantined))
        if not report["consistency"]["passed"]:
            raise RuntimeError("internal consistency check failed: " + json.dumps(report["consistency"]))
        write_json(temporary / "quality_report.json", report)
        (temporary / "quality_report.md").write_text(make_markdown_report(report), encoding="utf-8")
        if sha256_file(source_path) != sha256_bytes(source["raw"]) or sha256_file(rules_file) != rules_hash:
            raise RuntimeError("input or rules changed during the run; refusing to publish mixed-version outputs")
        run_log = {
            "engine_version": VERSION,
            "python_version": sys.version,
            "case_id": case_id,
            "input_sha256": sha256_bytes(source["raw"]),
            "rules_sha256": rules_hash,
            "random_seed": None,
            "deterministic_tie_break": "earliest source row",
            "source_modified": False,
            "atomic_publish": True,
            "status": report["status"],
            "artifacts": ["cleaned.csv", "quarantine.csv", "issues.csv", "field_actions.jsonl", "duplicates.csv", "conversions.csv", "quality_report.json", "quality_report.md", "snapshot/"],
        }
        write_json(temporary / "run_log.json", run_log)
        files = sorted(path for path in temporary.rglob("*") if path.is_file())
        manifest = {
            "case_id": case_id,
            "engine_version": VERSION,
            "files": [{"path": str(path.relative_to(temporary)).replace(os.sep, "/"), "bytes": path.stat().st_size, "sha256": sha256_file(path)} for path in files],
        }
        write_json(temporary / "manifest.json", manifest)
        os.rename(str(temporary), str(output))
        return report
    except Exception:
        shutil.rmtree(temporary, ignore_errors=True)
        raise


def classify_failure(exc, output):
    """Map an exception to (category, hint) for the structured failure record."""
    message = str(exc)
    if isinstance(exc, OutputExistsError):
        return "output_exists", "Choose a new --output directory or move the existing one; prior results are never overwritten."
    if isinstance(exc, UnicodeDecodeError):
        return "encoding_error", (
            "Source bytes do not match rules.source.encoding=%r (byte offset %d). Determine the real encoding from the "
            "publisher/workorder and set source.encoding explicitly; the engine never decodes with replacement characters."
            % (exc.encoding, exc.start))
    if isinstance(exc, json.JSONDecodeError):
        return "input_corrupt", "JSON input is not well-formed; re-export or re-transcribe the table and record its locator instead of guessing."
    if isinstance(exc, csv.Error):
        return "input_corrupt", "CSV parsing failed (for example NUL bytes or an unterminated quote); inspect the raw file and re-export it."
    if isinstance(exc, RulesError):
        return "invalid_rules", "Fix the rules file against schemas/cleaning_rules.schema.json and the actual dictionary/workorder."
    if isinstance(exc, InputError):
        return "input_corrupt", "The table does not match its declared structure (ragged rows, BOM/encoding mismatch, missing columns); repair the transcription, do not clean around it."
    if isinstance(exc, FileNotFoundError):
        return "input_not_found", "Check the --input and --rules paths against case.json; do not fabricate a replacement table."
    if isinstance(exc, PermissionError):
        return "permission_denied", "Check read permission on --input/--rules and write permission in the --output parent; the engine never changes permissions."
    if isinstance(exc, (FileExistsError, NotADirectoryError, IsADirectoryError)):
        return "output_not_writable", "The --output parent is not a usable directory; choose an output path under a writable work directory."
    if output.exists():
        return "output_not_writable", "The output directory could not be created; choose a writable location."
    return "run_failed", "Keep this message with the input hash in result.json as a failed/partial status; do not publish a success status."


def failure_record(exc, args, output):
    category, hint = classify_failure(exc, output)
    record = {
        "status": "failed",
        "category": category,
        "error_type": type(exc).__name__,
        "message": str(exc),
        "engine_version": VERSION,
        "input": args.input,
        "rules": args.rules,
        "output": args.output,
        "output_published": Path(args.output).exists(),
        "source_modified": False,
        "hint": hint,
    }
    for key, path in (("input_sha256", args.input), ("rules_sha256", args.rules)):
        try:
            record[key] = sha256_file(path)
        except OSError:
            record[key] = None
    return record


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--input", required=True, help="CSV, TSV or JSON array; read-only")
    parser.add_argument("--rules", required=True, help="cleaning rules JSON, schema_version 1.0")
    parser.add_argument("--output", required=True, help="new output directory")
    parser.add_argument("--case-id", required=True)
    parser.add_argument("--failure-report", help="optional new JSON file for the structured failure record (never overwritten)")
    args = parser.parse_args()
    try:
        report = run(args.input, args.rules, args.output, args.case_id)
    except Exception as exc:
        record = failure_record(exc, args, Path(args.output))
        print("CLEANING_FAILED: %s: %s" % (type(exc).__name__, exc), file=sys.stderr)
        print("CLEANING_FAILURE_JSON: " + json.dumps(record, ensure_ascii=False, sort_keys=True), file=sys.stderr)
        if args.failure_report:
            destination = Path(args.failure_report)
            try:
                if destination.exists():
                    raise OutputExistsError("failure report path already exists; refusing to overwrite: " + str(destination))
                destination.parent.mkdir(parents=True, exist_ok=True)
                write_json(destination, record)
            except Exception as report_exc:
                print("FAILURE_REPORT_NOT_WRITTEN: %s" % report_exc, file=sys.stderr)
        return 1
    print(json.dumps({"status": report["status"], "output": str(Path(args.output).resolve()), "counts": report["counts"], "consistency_passed": report["consistency"]["passed"]}, ensure_ascii=False))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
