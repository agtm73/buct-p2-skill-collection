#!/usr/bin/env python3
"""Independently re-read and recalculate a completed pipeline run.

This checker does not consume generator memory. It verifies contract fields,
checkpoint/artifact hashes, row accounting, descriptive values, the performed
supported independent/paired tests, unit conversions, report table values, and
figure-to-structured-data hashes. It is a local consistency check, not an
official benchmark verifier.
"""
import argparse
import hashlib
import json
import re
import sqlite3
import struct
from decimal import Decimal
from pathlib import Path

import numpy as np
import pandas as pd
from scipy import stats

from result_contract import load_json, validate


def sha256(path):
    h = hashlib.sha256()
    with Path(path).open("rb") as handle:
        for block in iter(lambda: handle.read(1024 * 1024), b""):
            h.update(block)
    return h.hexdigest()


def canonical(value):
    return json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":"), allow_nan=False)


def close(actual, expected, label, errors):
    if actual is None or expected is None:
        if actual is not expected:
            errors.append(f"{label}: null mismatch {actual} != {expected}")
    elif not np.isclose(actual, expected, rtol=1e-10, atol=1e-10):
        errors.append(f"{label}: {actual} != {expected}")


def describe_independent(values):
    values = np.asarray(values, dtype=float)
    if not len(values):
        return {"n": 0}
    return {"n": len(values), "mean": np.mean(values), "sd": np.std(values, ddof=1) if len(values) > 1 else None, "median": np.median(values), "min": np.min(values), "q1": np.quantile(values, 0.25), "q3": np.quantile(values, 0.75), "max": np.max(values)}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--run", required=True)
    args = parser.parse_args()
    run = Path(args.run).resolve()
    errors, checks = [], []
    case = load_json(run / "case.snapshot.json")
    config = load_json(run / "config.snapshot.json")
    result = load_json(run / "result.json")
    results = load_json(run / "stages/04_visualize/results.json")
    contract_errors = validate(case, result)
    errors.extend(contract_errors)
    checks.append({"check": "output_contract", "passed": not contract_errors})
    report_checkpoint_path = run / "checkpoints/05_report.json"
    report_checkpoint = load_json(report_checkpoint_path)
    if report_checkpoint.get("root_result_sha256") != sha256(run / "result.json"):
        errors.append("Root result.json hash differs from report checkpoint binding")
    if report_checkpoint.get("root_report_sha256") != sha256(run / "report.md"):
        errors.append("Root report.md hash differs from report checkpoint binding")
    checks.append({"check": "root_result_and_report_checkpoint_binding", "passed": not any("Root result" in e or "Root report" in e for e in errors)})
    expected_statistics = {"descriptive": results["descriptive"], "inference": results["inference"], "ratio": results.get("ratio"), "structured_results": results["artifacts"]["results"]}
    for name in ("statistics", "statistical_results", "analysis"):
        if name in result and result[name] != expected_statistics:
            errors.append(f"Root result scientific content differs from results.json: {name}")
    if result.get("uncertainty") != results.get("uncertainty"):
        errors.append("Root result uncertainty differs from results.json")
    for name in ("sources", "source_locations"):
        if name in result and result[name] != results["sources"]:
            errors.append(f"Root result sources differ from results.json: {name}")
    checks.append({"check": "root_scientific_content_matches_results", "passed": not any("Root result scientific" in e or "Root result uncertainty" in e or "Root result sources" in e for e in errors)})
    for checkpoint_path in sorted((run / "checkpoints").glob("*.json")):
        checkpoint = load_json(checkpoint_path)
        if not checkpoint.get("valid"):
            errors.append(f"Invalid checkpoint in completed run: {checkpoint_path.name}")
        for artifact in checkpoint.get("outputs", []):
            path = run / artifact["path"]
            if not path.is_file() or sha256(path) != artifact["sha256"]:
                errors.append(f"Checkpoint artifact hash mismatch: {artifact['path']}")
    checks.append({"check": "checkpoint_hashes", "passed": not any("Checkpoint" in e or "checkpoint" in e for e in errors)})
    cleaned = pd.read_csv(run / "stages/02_clean/cleaned.csv", dtype=str, keep_default_na=False)
    quarantine = pd.read_csv(run / "stages/02_clean/quarantine.csv", dtype=str, keep_default_na=False)
    quality = load_json(run / "stages/02_clean/cleaning_summary.json")
    if quality["input_rows"] != len(cleaned) + quarantine["__row_id"].nunique():
        errors.append("Row accounting failed independent cleaned/quarantine recount")
    checks.append({"check": "row_accounting", "input": quality["input_rows"], "cleaned": len(cleaned), "unique_quarantined": int(quarantine["__row_id"].nunique())})
    value = config["analysis"]["value"]
    group = config["analysis"].get("group")
    numeric = pd.to_numeric(cleaned[value].replace("", np.nan), errors="coerce")
    valid = numeric.notna()
    if group:
        valid &= cleaned[group].ne("")
    observed = cleaned[valid].copy()
    observed["numeric"] = numeric[valid].astype(float)
    independent_groups = {"Overall": describe_independent(observed["numeric"])}
    if group:
        for name in sorted(observed[group].unique()):
            independent_groups[name] = describe_independent(observed.loc[observed[group] == name, "numeric"])
    stored_groups = {"Overall": results["descriptive"]["overall"], **results["descriptive"]["by_group"]}
    for name, expected in independent_groups.items():
        stored = stored_groups[name]
        for key, expected_value in expected.items():
            close(stored[key], expected_value, f"descriptive {name}.{key}", errors)
    checks.append({"check": "independent_descriptive_recalculation", "groups": list(independent_groups)})
    inference = results["inference"]
    if inference.get("status") == "performed" and group and config["analysis"].get("design") == "independent":
        names = sorted(observed[group].unique())
        arrays = [observed.loc[observed[group] == name, "numeric"].to_numpy(float) for name in names]
        test = inference["test"]
        if test == "student_independent_t":
            recalculated = stats.ttest_ind(*arrays, equal_var=True)
        elif test == "welch_independent_t":
            recalculated = stats.ttest_ind(*arrays, equal_var=False)
        elif test == "mann_whitney_u":
            recalculated = stats.mannwhitneyu(*arrays, alternative="two-sided", method="auto")
        elif test == "one_way_anova":
            recalculated = stats.f_oneway(*arrays)
        elif test == "kruskal_wallis":
            recalculated = stats.kruskal(*arrays)
        else:
            recalculated = None
        if recalculated is not None:
            close(inference["statistic"], recalculated.statistic, "inference statistic", errors)
            close(inference["p_value"], recalculated.pvalue, "inference p value", errors)
        if test in ("student_independent_t", "welch_independent_t"):
            a, b = arrays
            na, nb = len(a), len(b)
            var_a, var_b = np.var(a, ddof=1), np.var(b, ddof=1)
            alpha = inference["alpha"]
            if test == "student_independent_t":
                df = na + nb - 2
                pooled_variance = ((na - 1) * var_a + (nb - 1) * var_b) / df
                se = np.sqrt(pooled_variance) * np.sqrt(1 / na + 1 / nb)
            else:
                se = np.sqrt(var_a / na + var_b / nb)
                df = (var_a / na + var_b / nb) ** 2 / ((var_a / na) ** 2 / (na - 1) + (var_b / nb) ** 2 / (nb - 1))
            difference = np.mean(a) - np.mean(b)
            expected_ci = difference + np.array([-1, 1]) * stats.t.ppf(1 - alpha / 2, df) * se
            close(inference["degrees_of_freedom"], df, "independent t degrees of freedom", errors)
            close(inference["mean_difference"], difference, "independent t mean difference", errors)
            close(inference["mean_difference_ci95"][0], expected_ci[0], "independent t CI lower", errors)
            close(inference["mean_difference_ci95"][1], expected_ci[1], "independent t CI upper", errors)
            checks.append({"check": "student_or_welch_interval_recalculation", "test": test, "degrees_of_freedom": float(df), "standard_error": float(se)})
        for item in inference.get("posthoc_holm", []):
            pair_arrays = [observed.loc[observed[group] == name, "numeric"].to_numpy(float) for name in item["groups"]]
            pairwise = stats.ttest_ind(*pair_arrays, equal_var=False) if item["test"] == "welch_t" else stats.mannwhitneyu(*pair_arrays, alternative="two-sided")
            close(item["statistic"], pairwise.statistic, "posthoc statistic", errors)
            close(item["raw_p"], pairwise.pvalue, "posthoc raw p", errors)
        if inference.get("posthoc_holm"):
            ordered = sorted(inference["posthoc_holm"], key=lambda item: item["raw_p"])
            running = 0.0
            expected_adjusted = {}
            m = len(ordered)
            for rank, item in enumerate(ordered):
                running = max(running, (m - rank) * item["raw_p"])
                expected_adjusted[tuple(item["groups"])] = min(1.0, running)
            for item in inference["posthoc_holm"]:
                close(item["holm_p"], expected_adjusted[tuple(item["groups"])], "posthoc Holm p", errors)
    elif inference.get("status") == "performed" and group and config["analysis"].get("design") == "paired":
        pair_id = config["analysis"]["pair_id"]
        names = sorted(observed[group].unique())
        wide = observed.pivot(index=pair_id, columns=group, values="numeric").dropna()
        a, b = wide[names[0]].to_numpy(float), wide[names[1]].to_numpy(float)
        if inference["test"] == "paired_t":
            recalculated = stats.ttest_rel(a, b)
        elif inference["test"] == "wilcoxon_signed_rank":
            recalculated = stats.wilcoxon(a - b)
        else:
            recalculated = None
        if recalculated is not None:
            close(inference["statistic"], recalculated.statistic, "paired statistic", errors)
            close(inference["p_value"], recalculated.pvalue, "paired p value", errors)
    checks.append({"check": "independent_inference_recalculation", "test": inference.get("test"), "status": inference.get("status")})
    conversions = load_json(run / "stages/01_ingest_align/unit_conversions.json")
    for index, item in enumerate(conversions):
        expected = Decimal(item["raw_value"]) * Decimal(item["scale"]) + Decimal(item["offset"])
        if Decimal(item["converted_value"]) != expected:
            errors.append(f"Unit conversion {index} failed decimal recalculation")
        if Decimal(item["reverse_value"]) != Decimal(item["raw_value"]):
            errors.append(f"Unit conversion {index} failed reverse recalculation")
    checks.append({"check": "unit_conversion_recalculation", "records": len(conversions)})
    sqlite_sources = [s for s in config["sources"] if s["type"] == "sqlite"]
    for source in sqlite_sources:
        snapshot = next((run / "stages/01_ingest_align/snapshots").glob(source["name"] + ".*"))
        connection = sqlite3.connect(snapshot.as_uri() + "?mode=ro", uri=True)
        try:
            cursor = connection.execute(source["query"])
            query_rows = len(cursor.fetchall())
        finally:
            connection.close()
        normalized = pd.read_csv(run / f"stages/01_ingest_align/normalized_{source['name']}.csv", dtype=str, keep_default_na=False)
        if query_rows != len(normalized):
            errors.append(f"SQLite query row mismatch for {source['name']}: {query_rows} != {len(normalized)}")
    checks.append({"check": "sqlite_snapshot_query", "sources": [s["name"] for s in sqlite_sources]})
    report = (run / "report.md").read_text(encoding="utf-8")
    for name, expected in independent_groups.items():
        if expected["n"] == 0:
            continue
        pattern = re.compile(r"^\| " + re.escape(name) + r" \| (\d+) \| ([^|]+) \| ([^|]+) \| ([^|]+) \|", re.MULTILINE)
        match = pattern.search(report)
        if not match:
            errors.append(f"Report descriptive row absent: {name}")
            continue
        if int(match.group(1)) != expected["n"]:
            errors.append(f"Report n mismatch for {name}")
        for group_index, key in ((2, "mean"), (3, "sd"), (4, "median")):
            expected_text = f"{expected[key]:.6g}" if expected[key] is not None else "not available"
            if match.group(group_index).strip() != expected_text:
                errors.append(f"Report {key} mismatch for {name}: {match.group(group_index).strip()} != {expected_text}")
    checks.append({"check": "report_numbers_from_independent_recalculation", "groups": list(independent_groups)})
    for figure in results["figures"]:
        expected_data = []
        for name in (sorted(observed[group].unique()) if group and figure["kind"] == "grouped_box" else ["all"]):
            values = observed["numeric"].astype(float).tolist() if name == "all" else observed.loc[observed[group] == name, "numeric"].astype(float).tolist()
            row_ids = observed["__row_id"].tolist() if name == "all" else observed.loc[observed[group] == name, "__row_id"].tolist()
            expected_data.append({"group": name, "values": values, "row_ids": row_ids})
        if figure["data"] != expected_data:
            errors.append(f"Figure structured values differ from cleaned data: {figure['id']}")
        data_hash = hashlib.sha256(canonical(expected_data).encode("utf-8")).hexdigest()
        if figure["data_sha256"] != data_hash:
            errors.append(f"Figure data hash mismatch: {figure['id']}")
        for artifact in figure["artifacts"]:
            path = run / artifact["path"]
            if not path.is_file() or sha256(path) != artifact["sha256"]:
                errors.append(f"Figure artifact hash mismatch: {artifact['path']}")
            if path.suffix == ".svg":
                text = path.read_text(encoding="utf-8")
                if f"FIGURE_DATA_SHA256:{data_hash}" not in text or f'data-figure-id="{figure["id"]}"' not in text:
                    errors.append(f"SVG does not bind structured figure data: {path.name}")
            elif path.suffix == ".png":
                raw = path.read_bytes()
                if raw[:8] != b"\x89PNG\r\n\x1a\n":
                    errors.append(f"Invalid PNG: {path.name}")
                else:
                    width, height = struct.unpack(">II", raw[16:24])
                    if width <= 0 or height <= 0:
                        errors.append(f"Empty PNG dimensions: {path.name}")
    checks.append({"check": "figure_structured_data_and_artifacts", "figures": len(results["figures"])})
    manifest_path = run / "manifest.json"
    if manifest_path.is_file():
        manifest = load_json(manifest_path)
        for artifact in manifest["artifacts"]:
            path = run / artifact["path"]
            if not path.is_file() or sha256(path) != artifact["sha256"]:
                errors.append(f"Manifest hash mismatch: {artifact['path']}")
    checks.append({"check": "manifest_hashes", "present": manifest_path.is_file()})
    resume_manifest_path = run / "resume_manifest.json"
    if resume_manifest_path.is_file():
        resume_manifest = load_json(resume_manifest_path)
        for stage in ("ingest_align", "clean"):
            if stage not in resume_manifest.get("reused_stages", []):
                continue
            directory = "01_ingest_align" if stage == "ingest_align" else "02_clean"
            checkpoint = load_json(run / f"checkpoints/{directory}.json")
            for uncertainty in checkpoint.get("provenance", {}).get("cumulative_uncertainties", []):
                if uncertainty not in results.get("uncertainty", []) or uncertainty not in result.get("uncertainty", []):
                    errors.append(f"Reused {stage} uncertainty was not preserved: {uncertainty}")
        checks.append({"check": "reused_stage_uncertainty_provenance", "reused_stages": resume_manifest.get("reused_stages", [])})
    output = {"valid": not errors, "errors": errors, "checks": checks, "scope": "Local synthetic/internal consistency only; not official scoring or a fair A/B comparison."}
    print(json.dumps(output, ensure_ascii=False, indent=2))
    return 0 if not errors else 1


if __name__ == "__main__":
    raise SystemExit(main())
