#!/usr/bin/env python3
"""Plot battery charge/discharge and cycling metrics from a CSV and JSON request."""
import csv
import json
import math
import re
import sys
from pathlib import Path

import matplotlib
matplotlib.use("Agg")
import matplotlib.pyplot as plt
import numpy as np

plt.rcParams.update({
    "font.family": "Arial", "font.size": 6,
    "svg.fonttype": "none", "axes.linewidth": 0.6,
    "mathtext.fontset": "custom", "mathtext.rm": "Arial",
    "mathtext.it": "Arial", "mathtext.bf": "Arial",
    # Keep every measured vertex: simplification otherwise collapses collinear
    # retention/CE paths even though their markers remain present.
    "path.simplify": False,
})


def norm(value):
    return re.sub(r"[^a-z0-9\u4e00-\u9fff]+", "", str(value).strip().lower())


def find_column(columns, aliases=(), tokens=()):
    for col in columns:
        if norm(col) in aliases:
            return col
    for col in columns:
        key = norm(col)
        if all(token in key for token in tokens):
            return col
    return None


def capacity_factor(name):
    text = str(name).lower().replace(" ", "").replace("·", ".")
    if "mah" in text or "ma.h" in text:
        return 1.0
    if re.search(r"(?:\(|/|\[)ah(?:\)|$|\])", text):
        return 1000.0
    raise ValueError(f"Capacity column has no supported Ah/mAh unit: {name}")


def voltage_factor(name):
    text = str(name).lower().replace(" ", "")
    return 0.001 if "mv" in text else 1.0


def direction(step, current):
    text = str(step).strip().lower() if step is not None else ""
    if any(word in text for word in ("rest", "静置", "ocv")):
        return "rest"
    if any(word in text for word in ("dchg", "discharge", "放电")):
        return "discharge"
    if any(word in text for word in ("chg", "charge", "充电")):
        return "charge"
    if current is not None and np.isfinite(current):
        if current > 0:
            return "charge"
        if current < 0:
            return "discharge"
        return "rest"
    return "unknown"


def choose_columns(columns):
    columns = list(columns)
    cycle = find_column(columns,
        {"cycleid", "cycleindex", "cycleidx", "cyclenumber", "cycleno", "cycle", "循环号", "循环编号", "循环", "圈号", "圈次"},
        ("cycle",))
    if cycle is None:
        cycle = find_column(columns, tokens=("cyc",))
    if cycle is None:
        cycle = find_column(columns, tokens=("循环",))
    step = find_column(columns, {"steptype", "stepstatus", "stepname", "stepmode", "step", "工步状态", "工步", "工步类型", "工步名称"},
                       ("step",))
    if step is None:
        step = find_column(columns, tokens=("工步",))
    current = find_column(columns, {"current", "currentma", "currenta", "电流"}, ("current",))
    if current is None:
        current = find_column(columns, tokens=("curr",))
    if current is None:
        current = find_column(columns, tokens=("电流",))
    voltage = find_column(columns, {"voltage", "voltagev", "vol", "volv", "volts", "电压", "电位"}, ("volt",))
    if voltage is None:
        voltage = find_column(columns, tokens=("vol",))
    if voltage is None:
        voltage = find_column(columns, tokens=("电压",))
    if voltage is None:
        voltage = find_column(columns, tokens=("电位",))
    charge_cap = discharge_cap = None
    for col in columns:
        key = norm(col)
        if not ("cap" in key or "容量" in key):
            continue
        if any(word in key for word in ("discharge", "dchg", "放电")):
            discharge_cap = col
        elif any(word in key for word in ("charge", "chg", "充电")):
            charge_cap = col
    capacity = None
    if charge_cap is None and discharge_cap is None:
        for col in columns:
            key = norm(col)
            if "cap" in key or "容量" in key:
                capacity = col
                break
    missing = [name for name, col in (("cycle", cycle), ("voltage", voltage))
               if col is None]
    if step is None and current is None:
        missing.append("step or current")
    if capacity is None and charge_cap is None and discharge_cap is None:
        missing.append("capacity")
    if missing:
        raise ValueError("Missing required CSV columns: " + ", ".join(missing))
    return {"cycle": cycle, "step": step, "current": current,
            "voltage": voltage, "capacity": capacity,
            "charge_capacity": charge_cap, "discharge_capacity": discharge_cap}


def number(value):
    try:
        return float(str(value).strip())
    except (TypeError, ValueError):
        return float("nan")


def numbers(values):
    return np.asarray([number(value) for value in values], dtype=float)


def finite_xy(voltage, capacity, v_factor, c_factor, mass_g):
    v = numbers(voltage) * v_factor
    q = numbers(capacity) * c_factor
    good = np.isfinite(v) & np.isfinite(q)
    return {"voltage": v[good], "capacity_mAh": q[good],
            "specific": q[good] / mass_g, "rows": int(good.sum())}


def build_half(group, which, cols, mass_g):
    dual_col = cols["charge_capacity"] if which == "charge" else cols["discharge_capacity"]
    if dual_col is not None:
        # Per-cycle cumulative dual columns commonly carry their last value through
        # rests and the opposite phase. Only same-phase rows belong to this curve.
        selected_rows = []
        for row in group:
            step = row[cols["step"]] if cols["step"] else None
            current = number(row[cols["current"]]) if cols["current"] else None
            if direction(step, current) == which:
                selected_rows.append(row)
        if not selected_rows:
            return None
        return finite_xy([row[cols["voltage"]] for row in selected_rows],
                         [row[dual_col] for row in selected_rows],
                         voltage_factor(cols["voltage"]), capacity_factor(dual_col), mass_g)
    if cols["capacity"] is None:
        return None
    current_values = (numbers([row[cols["current"]] for row in group])
                      if cols["current"] else np.full(len(group), np.nan))
    steps = [row[cols["step"]] for row in group] if cols["step"] else [None] * len(group)
    volts = numbers([row[cols["voltage"]] for row in group])
    caps = numbers([row[cols["capacity"]] for row in group])
    c_factor = capacity_factor(cols["capacity"])
    v_factor = voltage_factor(cols["voltage"])
    segments = []
    active = None
    last_end = {"charge": 0.0, "discharge": 0.0}
    for idx, (step, curr) in enumerate(zip(steps, current_values)):
        d = direction(step, curr)
        if d == "rest" or d == "unknown":
            active = None
            continue
        signature = (d, norm(step) if step is not None else "current")
        if active is None or active["signature"] != signature:
            active = {"signature": signature, "direction": d,
                      "offset": last_end[d], "v": [], "q": []}
            segments.append(active)
        if active["direction"] == d and np.isfinite(volts[idx]) and np.isfinite(caps[idx]):
            q = caps[idx] * c_factor + active["offset"]
            active["v"].append(volts[idx] * v_factor)
            active["q"].append(q)
            last_end[d] = max(last_end[d], q)
    selected = [s for s in segments if s["direction"] == which and s["q"]]
    if not selected:
        return None
    q = np.concatenate([np.asarray(s["q"], float) for s in selected])
    v = np.concatenate([np.asarray(s["v"], float) for s in selected])
    return {"voltage": v, "capacity_mAh": q, "specific": q / mass_g,
            "rows": int(len(q))}


def endpoint(half):
    if half is None or half["capacity_mAh"].size == 0:
        return None
    value = float(np.nanmax(half["capacity_mAh"]))
    return value if math.isfinite(value) else None


def safe_limits(ax, values, lower_zero=False):
    values = np.asarray([v for v in values if v is not None and np.isfinite(v)], float)
    if not values.size:
        return
    lo, hi = float(values.min()), float(values.max())
    if lower_zero:
        lo = 0.0
    if hi <= lo:
        hi = lo + max(1.0, abs(lo) * 0.1)
    pad = (hi - lo) * 0.06
    ax.set_ylim(lo if lower_zero else lo - pad, hi + pad)


def write_json(path, obj):
    path.write_text(json.dumps(obj, ensure_ascii=False, indent=2, allow_nan=False) + "\n",
                    encoding="utf-8")


def write_result(path, status, **kwargs):
    write_json(path, {"status": status, **kwargs})


def failure_figure(out, message):
    fig = plt.figure(figsize=(8.3 / 2.54, 6.5 / 2.54))
    fig.text(0.05, 0.9, "Battery plot not generated", fontsize=7, weight="bold")
    fig.text(0.05, 0.78, message[:900], fontsize=6, wrap=True, va="top")
    fig.savefig(out / "figure.svg")
    plt.close(fig)


def run(csv_path, request_path, out):
    out.mkdir(parents=True, exist_ok=True)
    req = json.loads(request_path.read_text(encoding="utf-8-sig"))
    required = ("active_mass", "active_mass_unit", "cycles", "retention_base_cycle",
                "retention_of", "coulombic_efficiency", "width_cm")
    absent = [key for key in required if key not in req]
    if absent:
        raise ValueError("Missing request fields: " + ", ".join(absent))
    if req["active_mass_unit"] not in ("mg", "g"):
        raise ValueError("active_mass_unit must be mg or g")
    mass = float(req["active_mass"])
    if not math.isfinite(mass) or mass <= 0:
        raise ValueError("active_mass must be finite and positive")
    mass_g = mass / 1000.0 if req["active_mass_unit"] == "mg" else mass
    if req["retention_of"] not in ("charge", "discharge"):
        raise ValueError("retention_of must be charge or discharge")
    if req["coulombic_efficiency"] not in ("discharge/charge", "charge/discharge"):
        raise ValueError("Unsupported coulombic_efficiency definition")
    if float(req["width_cm"]) not in (8.3, 17.1):
        raise ValueError("width_cm must be 8.3 or 17.1")
    with csv_path.open("r", encoding="utf-8-sig", newline="") as handle:
        reader = csv.DictReader(handle)
        rows = list(reader)
        columns = reader.fieldnames or []
    if not rows:
        raise ValueError("CSV contains no data rows")
    cols = choose_columns(columns)
    cycle_groups = {}
    for row in rows:
        cycle = number(row[cols["cycle"]])
        if math.isfinite(cycle) and math.isclose(cycle, round(cycle), abs_tol=1e-8):
            cycle_groups.setdefault(int(round(cycle)), []).append(row)
    if not cycle_groups:
        raise ValueError("No finite integer cycle identifiers")
    halves = {}
    for cycle in sorted(cycle_groups):
        group = cycle_groups[cycle]
        halves[cycle] = {
            "charge": build_half(group, "charge", cols, mass_g),
            "discharge": build_half(group, "discharge", cols, mass_g),
        }
    endpoints = {c: {kind: endpoint(halves[c][kind]) for kind in ("charge", "discharge")}
                 for c in halves}
    base_cycle = int(req["retention_base_cycle"])
    base = endpoints.get(base_cycle, {}).get(req["retention_of"])
    if base is None or base == 0:
        base = None
    numerator, denominator = req["coulombic_efficiency"].split("/")
    records = []
    for cycle in sorted(halves):
        charge = endpoints[cycle]["charge"]
        discharge = endpoints[cycle]["discharge"]
        selected = endpoints[cycle][req["retention_of"]]
        retention = 100.0 * selected / base if base and selected is not None else None
        top, bottom = endpoints[cycle][numerator], endpoints[cycle][denominator]
        ce = 100.0 * top / bottom if top is not None and bottom not in (None, 0) else None
        records.append({"cycle": cycle, "charge_capacity_mAh": charge,
                        "discharge_capacity_mAh": discharge,
                        "retention_percent": retention, "coulombic_efficiency_percent": ce})
    warnings = []
    requested = [int(c) for c in req["cycles"]]
    missing_cycles = [c for c in requested if c not in halves]
    if missing_cycles:
        warnings.append("Requested cycles absent from data and omitted: " + str(missing_cycles))
    if base is None:
        warnings.append("Retention base half-cycle is absent or zero; retention points omitted")
    width = float(req["width_cm"])
    fig = plt.figure(figsize=(width / 2.54, 7.2 / 2.54))
    grid = fig.add_gridspec(1, 2, width_ratios=[1.25, 1], wspace=0.42)
    ax = fig.add_subplot(grid[0, 0])
    perf = fig.add_subplot(grid[0, 1])
    colors = plt.cm.viridis(np.linspace(0.05, 0.9, max(1, len(requested))))
    handles, labels, label_cycles = [], [], []
    plotted = []
    for color, cycle in zip(colors, requested):
        if cycle not in halves:
            continue
        cycle_handle = None
        for kind, prefix in (("charge", "chg"), ("discharge", "dchg")):
            half = halves[cycle][kind]
            if half is None or half["rows"] == 0:
                continue
            line, = ax.plot(half["specific"], half["voltage"], lw=0.8,
                            color=color, gid=f"{prefix}-{cycle}")
            if cycle_handle is None:
                cycle_handle = line
            plotted.append(f"{prefix}-{cycle}")
        if cycle_handle is not None:
            handles.append(cycle_handle)
            labels.append(str(cycle))
            label_cycles.append(cycle)
    # Use the custom Arial mathtext font set for a readable superscript unit;
    # a literal U+207B is missing from the public renderer's Arial substitute.
    ax.set_xlabel("Specific capacity (mAh g$^{-1}$)")
    ax.set_ylabel("Voltage (V)")
    ax.set_title("Charge/discharge", fontsize=7)
    if handles:
        # An in-axes "best" legend can still cross curves (especially with nine
        # requested cycles).  A horizontal figure legend is deterministically
        # outside every curve while retaining one editable text GID per cycle.
        legend = fig.legend(handles, labels, title="Cycle", fontsize=6, title_fontsize=6,
                            loc="lower center", bbox_to_anchor=(0.5, 0.005),
                            ncol=min(len(handles), 5), frameon=False,
                            handlelength=1.6, handletextpad=0.4, columnspacing=0.8)
        for text, cycle in zip(legend.get_texts(), label_cycles):
            text.set_gid(f"cyclabel-{cycle}")
    all_specific = [v for c in requested if c in halves for kind in ("charge", "discharge")
                    if halves[c][kind] is not None for v in halves[c][kind]["specific"]]
    all_voltage = [v for c in requested if c in halves for kind in ("charge", "discharge")
                   if halves[c][kind] is not None for v in halves[c][kind]["voltage"]]
    safe_limits(ax, all_specific, lower_zero=True)
    safe_limits(ax, all_voltage)
    retention_points = [(r["cycle"], r["retention_percent"]) for r in records
                        if r["retention_percent"] is not None]
    ce_points = [(r["cycle"], r["coulombic_efficiency_percent"]) for r in records
                 if r["coulombic_efficiency_percent"] is not None]
    if retention_points:
        perf.plot([p[0] for p in retention_points], [p[1] for p in retention_points],
                  "o-", ms=2.5, lw=0.8, color="tab:blue", gid="retention")
    perf.set_xlabel("Cycle number")
    perf.set_ylabel("Capacity retention (%)", color="tab:blue")
    perf.tick_params(axis="y", colors="tab:blue")
    ce_ax = perf.twinx()
    if ce_points:
        ce_ax.plot([p[0] for p in ce_points], [p[1] for p in ce_points],
                   "s--", ms=2.2, lw=0.8, color="tab:orange", gid="ce")
    ce_ax.set_ylabel("Coulombic efficiency (%)", color="tab:orange")
    ce_ax.tick_params(axis="y", colors="tab:orange")
    perf.set_title("Cycling performance", fontsize=7)
    perf.set_xlim(min(halves) - 0.5, max(halves) + 0.5)
    safe_limits(perf, [p[1] for p in retention_points])
    safe_limits(ce_ax, [p[1] for p in ce_points])
    # Reserve room for the twin-axis label.  At right=0.90 the public 8.3 cm
    # SVG put "Coulombic efficiency (%)" at x=237.13 on a 235.28 pt canvas.
    fig.subplots_adjust(left=0.10, right=0.84, bottom=0.30, top=0.88)
    fig.savefig(out / "figure.svg")
    fig.savefig(out / "figure.png", dpi=200)
    plt.close(fig)
    write_json(out / "metrics.json", {"active_mass_g": mass_g, "cycles": records,
               "retention_base_cycle": base_cycle, "retention_of": req["retention_of"],
               "coulombic_efficiency": req["coulombic_efficiency"]})
    write_result(out / "result.json", "success", figure="figure.svg",
                 preview="figure.png", metrics="metrics.json", plotted_gids=plotted,
                 requested_cycles=requested, missing_cycles=missing_cycles,
                 warnings=warnings)
    return 0


def main(argv):
    if len(argv) != 4:
        print("Usage: python plot_cycles.py <data.csv> <request.json> <output_dir>", file=sys.stderr)
        return 2
    out = Path(argv[3])
    out.mkdir(parents=True, exist_ok=True)
    try:
        return run(Path(argv[1]), Path(argv[2]), out)
    except Exception as exc:
        try:
            failure_figure(out, str(exc))
            write_result(out / "result.json", "error", error=str(exc),
                         error_type=type(exc).__name__, partial_outputs=["figure.svg"])
        except Exception as nested:
            print(f"Primary error: {exc}; failure reporting error: {nested}", file=sys.stderr)
        print(f"ERROR: {exc}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    raise SystemExit(main(sys.argv))
