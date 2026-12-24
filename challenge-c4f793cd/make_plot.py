#!/usr/bin/env python3
"""Aggregate biological replicates and plot design-specified summaries."""
import csv
import json
import math
import sys
from pathlib import Path

import matplotlib
matplotlib.use("Agg")
import matplotlib.pyplot as plt
import matplotlib.ticker as mticker
import numpy as np

plt.rcParams.update({"font.family": "Arial", "font.size": 7,
                     "svg.fonttype": "none", "axes.linewidth": 0.6})


def write_json(path, value):
    path.write_text(json.dumps(value, ensure_ascii=False, indent=2, allow_nan=False) + "\n",
                    encoding="utf-8")


def failure_artifacts(out, message):
    fig = plt.figure(figsize=(8.3 / 2.54, 7.0 / 2.54))
    fig.text(0.06, 0.88, "Statistical plot not generated", fontsize=8, weight="bold")
    fig.text(0.06, 0.76, message[:1000], fontsize=7, wrap=True, va="top")
    fig.savefig(out / "figure.svg")
    fig.savefig(out / "figure.png", dpi=600)
    plt.close(fig)
    (out / "caption.txt").write_text("Figure generation failed: " + message + "\n",
                                     encoding="utf-8")
    write_json(out / "result.json", {"status": "error", "error": message,
               "partial_outputs": ["figure.svg", "figure.png", "caption.txt"]})


def number(value):
    try:
        return float(str(value).strip())
    except (TypeError, ValueError):
        return float("nan")


def missing_identifier(value):
    return str(value).strip().casefold() in ("", "na", "nan", "none")


def beta_continued_fraction(a, b, x):
    # Lentz evaluation used by the regularized incomplete beta function.
    qab, qap, qam = a + b, a + 1.0, a - 1.0
    c = 1.0
    d = 1.0 - qab * x / qap
    if abs(d) < 1e-300:
        d = 1e-300
    d = 1.0 / d
    result = d
    for m in range(1, 201):
        m2 = 2 * m
        aa = m * (b - m) * x / ((qam + m2) * (a + m2))
        d = 1.0 + aa * d
        if abs(d) < 1e-300:
            d = 1e-300
        c = 1.0 + aa / c
        if abs(c) < 1e-300:
            c = 1e-300
        d = 1.0 / d
        result *= d * c
        aa = -(a + m) * (qab + m) * x / ((a + m2) * (qap + m2))
        d = 1.0 + aa * d
        if abs(d) < 1e-300:
            d = 1e-300
        c = 1.0 + aa / c
        if abs(c) < 1e-300:
            c = 1e-300
        d = 1.0 / d
        delta = d * c
        result *= delta
        if abs(delta - 1.0) < 3e-14:
            return result
    raise ArithmeticError("Incomplete beta continued fraction did not converge")


def student_t_cdf(value, df):
    if value == 0:
        return 0.5
    x = df / (df + value * value)
    a = df / 2.0
    front = math.exp(math.lgamma(a + 0.5) - math.lgamma(a) -
                     math.lgamma(0.5) + a * math.log(x) + 0.5 * math.log1p(-x))
    if x == 0.0:
        ibeta = 1.0
    elif x < (a + 1.0) / (a + 1.5):
        ibeta = front * beta_continued_fraction(a, 0.5, x) / a
    else:
        ibeta = 1.0 - math.exp(math.lgamma(a + 0.5) - math.lgamma(a) - math.lgamma(0.5) +
                     0.5 * math.log1p(-x) + a * math.log(x)) * \
                     beta_continued_fraction(0.5, a, 1.0 - x) / 0.5
    tail = 0.5 * ibeta
    return 1.0 - tail if value >= 0 else tail


def t975(df):
    low, high = 0.0, 2.0
    while student_t_cdf(high, df) < 0.975:
        high *= 2.0
    for _ in range(70):
        middle = (low + high) / 2.0
        if student_t_cdf(middle, df) < 0.975:
            low = middle
        else:
            high = middle
    return (low + high) / 2.0


def aggregate(rows, fieldnames, design):
    columns = design["columns"]
    required = ("group", "unit", "technical", "value")
    if any(key not in columns for key in required):
        raise ValueError("design.columns must contain group, unit, technical and value")
    for key in ("group", "unit", "value"):
        if not columns[key] or columns[key] not in fieldnames:
            raise ValueError(f"Raw CSV lacks configured {key} column: {columns[key]}")
    technical = columns["technical"]
    if technical is not None and technical not in fieldnames:
        raise ValueError(f"Raw CSV lacks configured technical column: {technical}")
    groups = design["groups"]
    if not isinstance(groups, list) or not groups or len(set(groups)) != len(groups):
        raise ValueError("design.groups must be a non-empty list of unique names")
    scale = design["scale"]
    if scale not in ("linear", "log"):
        raise ValueError("design.scale must be linear or log")
    warnings = []
    totals, counts = {}, {}
    seen = set()
    valid_count = 0
    nonpositive = 0
    for row in rows:
        group = str(row[columns["group"]]).strip()
        unit = str(row[columns["unit"]]).strip()
        value = number(row[columns["value"]])
        if group not in groups or missing_identifier(unit) or not math.isfinite(value):
            continue
        if scale == "log" and value <= 0:
            nonpositive += 1
            continue
        key = (group, unit)
        if technical is None and key in seen:
            raise ValueError("Duplicate group/unit rows although columns.technical is null")
        seen.add(key)
        transformed = math.log10(value) if scale == "log" else value
        totals[key] = totals.get(key, 0.0) + transformed
        counts[key] = counts.get(key, 0) + 1
        valid_count += 1
    if nonpositive:
        warnings.append(f"Excluded {nonpositive} non-positive measurements before log10 transformation")
    if valid_count == 0:
        raise ValueError("No valid measurements remain after filtering")
    aggregated = [{"group": group, "unit": unit,
                   "transformed": total / counts[(group, unit)]}
                  for (group, unit), total in totals.items()]
    for record in aggregated:
        record["value"] = (10.0 ** record["transformed"] if scale == "log"
                           else record["transformed"])
    if design["paired"]:
        complete = None
        for group in groups:
            present = {r["unit"] for r in aggregated if r["group"] == group}
            complete = present if complete is None else complete & present
        complete = complete or set()
        removed = sorted({r["unit"] for r in aggregated} - complete)
        if removed:
            warnings.append(f"Excluded {len(removed)} incomplete paired biological units: " + ", ".join(removed))
        aggregated = [r for r in aggregated if r["unit"] in complete]
        if not aggregated:
            raise ValueError("No biological units have valid data in every target group")
    for group in groups:
        if not any(r["group"] == group for r in aggregated):
            raise ValueError("At least one target group has no valid independent biological units")
    return aggregated, warnings


def summarize(aggregated, design):
    error_type = design["error_bar"]
    if error_type not in ("SD", "SEM", "CI95"):
        raise ValueError("error_bar must be SD, SEM or CI95")
    summaries = []
    for group in design["groups"]:
        values = np.asarray([r["transformed"] for r in aggregated if r["group"] == group], float)
        n = len(values)
        center = float(np.mean(values))
        error = None
        if n >= 2:
            sd = float(np.std(values, ddof=1))
            sem = sd / math.sqrt(n)
            if error_type == "SD":
                error = sd
            elif error_type == "SEM":
                error = sem
            else:
                error = float(t975(n - 1) * sem)
        if design["scale"] == "log":
            center_original = 10.0 ** center
            lower = 10.0 ** (center - error) if error is not None else None
            upper = 10.0 ** (center + error) if error is not None else None
        else:
            center_original = center
            lower = center - error if error is not None else None
            upper = center + error if error is not None else None
        summaries.append({"group": group, "n": n, "center": center_original,
                          "error_on_analysis_scale": error, "lower": lower, "upper": upper,
                          "unit_ids": sorted(r["unit"] for r in aggregated if r["group"] == group)})
    return summaries


def make_caption(design, summaries, technical):
    scale = design["scale"]
    center_text = "geometric mean" if scale == "log" else "arithmetic mean"
    error_text = {"SD": "SD", "SEM": "SEM", "CI95": "95% CI"}[design["error_bar"]]
    n_text = "; ".join(f"{s['group']}: n = {s['n']}" for s in summaries)
    sentences = [f"Each point represents one independent biological sample; n denotes the number of {design['unit_name']} per group ({n_text})."]
    if technical:
        if scale == "log":
            sentences.append("For each biological unit, technical replicates were averaged after log10 transformation before group summaries were calculated.")
        else:
            sentences.append("For each biological unit, technical replicates were averaged before group summaries were calculated.")
    if scale == "log":
        sentences.append(f"Group centers show the {center_text}; error bars show {error_text} calculated on the log10-transformed biological-unit values and back-transformed to the original units.")
    else:
        sentences.append(f"Group centers show the {center_text} and error bars show {error_text} of biological-unit values.")
    if any(s["n"] < 2 for s in summaries):
        sentences.append("Error bars are not defined for groups with n < 2.")
    if design["paired"]:
        sentences.append("Lines connect paired conditions from the same biological unit; biological units missing any target condition were excluded entirely.")
    return " ".join(sentences) + "\n"


def run(raw_path, design_path, out):
    design = json.loads(design_path.read_text(encoding="utf-8-sig"))
    required = ("columns", "groups", "paired", "error_bar", "scale", "y_label",
                "unit_name", "width_cm")
    missing = [key for key in required if key not in design]
    if missing:
        raise ValueError("Missing design fields: " + ", ".join(missing))
    if not isinstance(design["paired"], bool):
        raise ValueError("design.paired must be true or false")
    width = float(design["width_cm"])
    if not math.isfinite(width) or width <= 0:
        raise ValueError("width_cm must be positive")
    with raw_path.open("r", encoding="utf-8-sig", newline="") as handle:
        reader = csv.DictReader(handle)
        raw = list(reader)
        fieldnames = reader.fieldnames or []
    aggregated, warnings = aggregate(raw, fieldnames, design)
    summaries = summarize(aggregated, design)
    groups = design["groups"]
    positions = {group: i for i, group in enumerate(groups)}
    paired = design["paired"]
    units = sorted({r["unit"] for r in aggregated})

    def evenly_spaced_jitter(unit_ids):
        # Random offsets can make distinct biological points almost completely
        # overlap. Even spacing keeps every point visible and is shared across
        # conditions for paired units.
        offsets = np.linspace(-0.4, 0.4, len(unit_ids)) if len(unit_ids) > 1 else [0.0]
        return dict(zip(unit_ids, offsets))

    shared_jitter = evenly_spaced_jitter(units)
    long_groups = any(len(group) > 12 for group in groups)
    # Vertical anchored labels avoid the SVG right-alignment translation bug
    # and fit narrow multi-group canvases without changing the group text.
    figure_height = 7.9 if long_groups else 7.2
    fig, ax = plt.subplots(figsize=(width / 2.54, figure_height / 2.54))
    point_records = []
    colors = plt.cm.Set2(np.linspace(0, 0.85, len(groups)))
    for gi, group in enumerate(groups):
        subset = sorted((r for r in aggregated if r["group"] == group), key=lambda r: r["unit"])
        jitter_values = (shared_jitter if paired else
                         evenly_spaced_jitter([r["unit"] for r in subset]))
        for pi, row in enumerate(subset, start=1):
            x = gi + jitter_values[row["unit"]]
            ax.plot([x], [row["value"]], "o", ms=1.8, color=colors[gi],
                    markeredgecolor="black", markeredgewidth=0.3,
                    gid=f"pts-{gi + 1}-{pi}", zorder=5)
            point_records.append({"group": group, "unit": row["unit"],
                                  "x": x, "value": float(row["value"])})
    if paired:
        for unit in units:
            subset = [r for r in aggregated if r["unit"] == unit]
            if len(subset) != len(groups):
                continue
            xs = [positions[group] + shared_jitter[unit] for group in groups]
            ys = [float(next(r["value"] for r in subset if r["group"] == group)) for group in groups]
            ax.plot(xs, ys, "-", color="0.65", lw=0.6, zorder=1, gid=f"pair-{unit}")
    for gi, summary in enumerate(summaries):
        # A short mean line leaves the biological points visible; a large filled
        # marker can completely hide a central point in paired or dense groups.
        ax.plot([gi - 0.12, gi + 0.12], [summary["center"]] * 2, color="black",
                lw=1.2, gid=f"mean-{gi + 1}", zorder=4)
        if summary["error_on_analysis_scale"] is not None:
            ax.plot([gi, gi], [summary["lower"], summary["upper"]], color="black",
                    lw=0.9, gid=f"err-{gi + 1}", zorder=4)
            cap = 0.055
            ax.plot([gi - cap, gi + cap], [summary["lower"]] * 2, color="black",
                    lw=0.9, gid=f"err-{gi + 1}-lower", zorder=4)
            ax.plot([gi - cap, gi + cap], [summary["upper"]] * 2, color="black",
                    lw=0.9, gid=f"err-{gi + 1}-upper", zorder=4)
    ax.set_xticks(range(len(groups)), groups)
    ax.set_xlim(-0.45, len(groups) - 0.55)
    ax.set_ylabel(design["y_label"])
    if design["scale"] == "log":
        ax.set_yscale("log")
        # Matplotlib's default scientific log formatter renders exponents at
        # 0.7x font size (4.9 pt here), violating the required 6-8 pt text.
        # Plain LogFormatter keeps adaptive decade/minor labels at 7 pt.
        ax.yaxis.set_major_formatter(mticker.LogFormatter(base=10, labelOnlyBase=True))
        ax.yaxis.set_minor_formatter(mticker.LogFormatter(base=10, labelOnlyBase=False))
    for gi, summary in enumerate(summaries):
        # Keep n clear of a possible ScalarFormatter scale/offset annotation.
        ax.text(gi, 1.08, f"n = {summary['n']}", transform=ax.get_xaxis_transform(),
                ha="center", va="bottom", fontsize=7)
    if long_groups:
        plt.setp(ax.get_xticklabels(), rotation=90, ha="right", va="top",
                 rotation_mode="anchor")
    all_values = [p["value"] for p in point_records]
    all_values += [s[k] for s in summaries for k in ("lower", "upper") if s[k] is not None]
    lo, hi = min(all_values), max(all_values)
    if design["scale"] == "log":
        if math.isclose(lo, hi):
            ax.set_ylim(lo / 1.5, hi * 1.5)
        else:
            ax.set_ylim(lo / 1.25, hi * 1.35)
    else:
        pad = (hi - lo) * 0.12 if hi > lo else max(1.0, abs(hi) * 0.15)
        ax.set_ylim(lo - pad, hi + pad)
    ax.spines[["top", "right"]].set_visible(False)
    fig.subplots_adjust(left=0.18, right=0.97, top=0.84,
                        bottom=0.52 if long_groups else 0.25)
    fig.savefig(out / "figure.svg")
    fig.savefig(out / "figure.png", dpi=600)
    plt.close(fig)
    caption = make_caption(design, summaries, design["columns"]["technical"])
    (out / "caption.txt").write_text(caption, encoding="utf-8")
    write_json(out / "summary.json", {"scale": design["scale"],
               "error_bar": design["error_bar"], "paired": paired, "groups": summaries,
               "points": point_records})
    write_json(out / "result.json", {"status": "success", "summary": "summary.json",
               "caption": "caption.txt", "outputs": ["figure.svg", "figure.png"],
               "png_dpi": 600, "warnings": warnings})
    return 0


def main(argv):
    if len(argv) != 4:
        print("Usage: python make_plot.py <raw.csv> <design.json> <output_dir>", file=sys.stderr)
        return 2
    out = Path(argv[3])
    out.mkdir(parents=True, exist_ok=True)
    try:
        return run(Path(argv[1]), Path(argv[2]), out)
    except Exception as exc:
        try:
            failure_artifacts(out, str(exc))
        except Exception as nested:
            print(f"Primary error: {exc}; failure reporting error: {nested}", file=sys.stderr)
        print(f"ERROR: {exc}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    raise SystemExit(main(sys.argv))
