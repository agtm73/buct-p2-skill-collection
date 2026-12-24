#!/usr/bin/env python3
"""Plot battery charge/discharge and cycling metrics from a CSV and JSON request."""
import csv
import json
import math
import re
import sys
from pathlib import Path
# run() keeps a local list named ``warnings`` (the JSON warnings), so the
# module is imported under another name.
import warnings as warning_control

import matplotlib
matplotlib.use("Agg")
import matplotlib.pyplot as plt
import matplotlib.text
import numpy as np

plt.rcParams.update({
    "font.family": "Arial", "font.size": 6,
    "svg.fonttype": "none", "axes.linewidth": 0.6,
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


def infer_capacity_factor(values, mass_g):
    """Unit for a capacity column whose header carries no Ah/mAh marker.

    The specific capacity of a battery half-cycle lies well above 20 mAh g-1.
    If reading the raw values as mAh gives less than that, they must be Ah.
    """
    finite = np.asarray([v for v in values if v is not None and np.isfinite(v)], float)
    peak = float(np.abs(finite).max()) if finite.size else 0.0
    return 1000.0 if mass_g > 0 and peak / mass_g < 20.0 else 1.0


def capacity_factor(name, values=None, mass_g=None):
    text = str(name).lower().replace(" ", "").replace("·", ".")
    # EC-Lab writes the unit with a dot: mA.h / A.h.
    text = text.replace("a.h", "ah")
    if "mah" in text:
        return 1.0
    if re.search(r"(?:\(|/|\[)ah(?:\)|$|\])", text):
        return 1000.0
    if values is not None and mass_g:
        return infer_capacity_factor(values, mass_g)
    raise ValueError(f"Capacity column has no supported Ah/mAh unit: {name}")


def infer_voltage_factor(values):
    """Unit for a voltage column whose header carries no V/mV marker.

    Real electrode potentials are a few volts; millivolt records are in the
    thousands. Isolated sentinel rows never move the median.
    """
    finite = np.asarray([v for v in values if v is not None and np.isfinite(v)], float)
    median = float(np.median(np.abs(finite))) if finite.size else 0.0
    return 0.001 if median >= 100.0 else 1.0


def voltage_factor(name, values=None):
    text = str(name).lower().replace(" ", "")
    if "mv" in text:
        return 0.001
    if re.search(r"(?:\(|/|\[)v(?:\)|$|\])", text):
        return 1.0
    if values is not None:
        return infer_voltage_factor(values)
    return 1.0


def direction(step, current):
    text = str(step).strip().lower() if step is not None else ""
    if any(word in text for word in ("rest", "静置", "ocv")):
        return "rest"
    if any(word in text for word in ("dchg", "discharge", "放电")):
        return "discharge"
    if any(word in text for word in ("chg", "charge", "充电")):
        return "charge"
    if text:
        # A step label that is present but unreadable (for example a numeric
        # step code) carries no direction.  The current sign must not stand in
        # for it: that silently turned every row into a charge row.
        return "unknown"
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
    # "ima"/"ia" are the normalised EC-Lab headers I/mA and I/A.
    current = find_column(columns, {"current", "currentma", "currenta", "电流", "ima", "ia"},
                           ("current",))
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
    if voltage is None:
        # EC-Lab names the working-electrode potential Ewe.
        voltage = find_column(columns, tokens=("ewe",))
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
    return {"cycle": cycle, "step": step, "current": current,
            "voltage": voltage, "capacity": capacity,
            "charge_capacity": charge_cap, "discharge_capacity": discharge_cap}


def infer_columns(rows, columns, cols, mass_g):
    """Fill column roles that header keywords could not identify.

    Roles are inferred from what the column contains, not what it is called:
    the cycle counter is an integer column that never decreases and has few
    distinct values; the step column is a short categorical column; capacity
    columns only rise and reset to zero; current is nearly constant per phase;
    voltage is the remaining varying column. Header matches always win.
    """
    values = {col: numbers([row.get(col) for row in rows]) for col in columns}

    def finite(col):
        return values[col][np.isfinite(values[col])]

    numeric = [col for col in columns if finite(col).size >= max(1, len(rows) // 2)]
    taken = {v for v in cols.values() if isinstance(v, str)}

    def claim(col):
        taken.add(col)

    if cols["cycle"] is None:
        # A constant integer column (for example a fixed temperature) must not
        # be mistaken for the cycle counter; it is only accepted when it is the
        # single remaining candidate, i.e. a one-cycle file with no other counter.
        best = constant = None
        for col in numeric:
            if col in taken:
                continue
            v = finite(col)
            if v.size < 2 or np.abs(v - np.rint(v)).max() > 1e-6:
                continue
            if (np.diff(v) < -1e-9).any():
                continue
            distinct = np.unique(v).size
            if distinct > max(2, v.size // 2):
                continue
            if distinct < 2:
                constant = col if constant is None else ""
                continue
            if best is None or distinct < best[0]:
                best = (distinct, col)
        chosen = best[1] if best else (constant or None)
        if chosen:
            cols["cycle"] = chosen
            claim(chosen)

    if cols["step"] is None:
        best = None
        for col in columns:
            if col in taken or col in numeric:
                continue
            texts = [str(row.get(col, "")).strip() for row in rows]
            distinct = len(set(texts))
            if distinct < 1 or distinct > 30:
                continue
            changes = sum(1 for a, b in zip(texts, texts[1:]) if a != b)
            if changes > len(rows) * 0.9:
                continue
            if best is None or distinct < best[0]:
                best = (distinct, col)
        if best:
            cols["step"] = best[1]
            claim(best[1])

    def constancy(col):
        v = finite(col)
        return float((np.diff(v) == 0).mean()) if v.size > 1 else 0.0

    def zero_on_rests(col):
        if not cols["step"]:
            return True
        rests = [values[col][i] for i, row in enumerate(rows)
                 if direction(row[cols["step"]], None) == "rest"]
        rests = [x for x in rests if np.isfinite(x)]
        return not rests or sum(1 for x in rests if x == 0) >= 0.8 * len(rests)

    if cols["current"] is None:
        # Current is held constant within a phase and is zero on rest rows; a
        # cumulative capacity column keeps its last value through a rest.
        signed = [(constancy(c), np.unique(finite(c)).size, c) for c in numeric
                  if c not in taken and (finite(c) < 0).any()]
        steadied = [(constancy(c), np.unique(finite(c)).size, c) for c in numeric
                    if c not in taken and (finite(c) == 0).any()
                    and np.unique(finite(c)).size <= 4 and zero_on_rests(c)]
        pool = [x for x in signed if x[0] >= 0.3] or steadied or signed
        if pool:
            cols["current"] = max(pool)[2]
            claim(cols["current"])

    if cols["capacity"] is None and cols["charge_capacity"] is None \
            and cols["discharge_capacity"] is None:
        capacity_like = []
        for col in numeric:
            if col in taken:
                continue
            v = finite(col)
            if v.size < 3 or (v < 0).any() or np.unique(v).size < 2:
                continue
            peak = float(v.max())
            # Capacity counts up from zero and drops back to zero; counters,
            # voltages and times never touch zero again.
            if peak <= 0 or float(v.min()) > 1e-3 * peak or v[0] > 0.05 * peak:
                continue
            diff = np.diff(v)
            drops = diff < -1e-12
            resets = drops & (v[1:] <= 1e-3 * peak)
            if (diff > 1e-12).sum() >= 2 and resets.sum() >= 1 and drops.sum() == resets.sum():
                capacity_like.append(col)
        if not capacity_like and cols["step"]:
            # Rows that would have carried the reset to zero may be blank.  With
            # a step column the reset is instead "a drop at a step change"; a
            # voltage column decreases inside a discharge step and fails this.
            for col in numeric:
                if col in taken:
                    continue
                all_values = values[col]
                idx = np.flatnonzero(np.isfinite(all_values))
                v = all_values[idx]
                if v.size < 3 or (v < 0).any() or np.unique(v).size < 2:
                    continue
                diff = np.diff(v)
                if (diff > 1e-12).sum() < 2 or not (diff < -1e-12).any():
                    continue

                def block_key(row_index):
                    row = rows[row_index]
                    step = row[cols["step"]] if cols["step"] else None
                    return direction(step, None), (norm(step) if step is not None else "")

                step_changes = [any(block_key(r) != block_key(r - 1)
                                    for r in range(int(idx[i - 1]) + 1, int(idx[i]) + 1))
                                for i in range(1, idx.size)]
                if all(step_changes[i] for i in range(diff.size) if diff[i] < -1e-12):
                    capacity_like.append(col)
        if len(capacity_like) >= 3:
            raise ValueError("Ambiguous capacity columns: " + ", ".join(capacity_like))
        if len(capacity_like) == 1:
            cols["capacity"] = capacity_like[0]
            claim(capacity_like[0])
        elif len(capacity_like) == 2:
            def polarity(col):
                votes = []
                v = values[col]
                for idx in range(1, len(v)):
                    if not (np.isfinite(v[idx]) and np.isfinite(v[idx - 1])
                            and v[idx] > v[idx - 1] + 1e-12):
                        continue
                    if cols["step"]:
                        votes.append(direction(rows[idx][cols["step"]], None))
                    elif cols["current"] and np.isfinite(values[cols["current"]][idx]):
                        sign = np.sign(values[cols["current"]][idx])
                        votes.append("charge" if sign > 0 else "discharge" if sign < 0 else None)
                votes = [x for x in votes if x in ("charge", "discharge")]
                return sum(1 for x in votes if x == "charge") - sum(1 for x in votes if x == "discharge")
            first, second = capacity_like
            score, other = polarity(first), polarity(second)
            # Both columns must point to opposite phases; equal signs (for example
            # a current column that is positive in both phases) cannot assign roles.
            if score > 0 > other:
                cols["charge_capacity"], cols["discharge_capacity"] = first, second
            elif score < 0 < other:
                cols["discharge_capacity"], cols["charge_capacity"] = first, second
            else:
                raise ValueError("Cannot tell charge from discharge capacity columns")
            claim(first)
            claim(second)

    if cols["voltage"] is None:
        current_values = values[cols["current"]] if cols["current"] else np.full(len(rows), np.nan)

        def phase_blocks(col):
            """Finite values of col per consecutive (direction, step) block."""
            blocks, key, block = [], None, []
            for i, row in enumerate(rows):
                step = row[cols["step"]] if cols["step"] else None
                d = direction(step, current_values[i])
                new_key = (d, norm(step) if step is not None else "current") if d in ("charge", "discharge") else None
                if new_key != key:
                    if block:
                        blocks.append((key[0], block))
                    key, block = new_key, []
                if new_key and np.isfinite(values[col][i]):
                    block.append(values[col][i])
            if block:
                blocks.append((key[0], block))
            return blocks

        def voltage_like(col):
            v = finite(col)
            if v.size < 3 or np.unique(v).size < 2:
                return False
            if not (np.diff(v) < -1e-12).any():
                return False
            median = float(np.median(np.abs(v)))
            volts = median * (0.001 if median >= 100.0 else 1.0)
            if not 0.02 <= volts <= 10.0:
                return False
            # Electrode voltage rises through charge steps and falls through
            # discharge steps; an unclaimed positive current column does not
            # (it rises or stays flat through discharge).  Constant blocks (CV)
            # are neutral; at least one informative block and no contradicting
            # block is needed whenever the phase of the rows is known.
            match = mismatch = 0
            for d, block in phase_blocks(col):
                if len(block) < 2:
                    continue
                delta = block[-1] - block[0]
                if abs(delta) <= 1e-12 * max(1.0, abs(block[0])):
                    continue
                if (delta > 0) == (d == "charge"):
                    match += 1
                else:
                    mismatch += 1
            if (cols["step"] or cols["current"]) and (match < 1 or mismatch):
                return False
            return True

        best = None
        for col in numeric:
            if col in taken or not voltage_like(col):
                continue
            distinct = np.unique(finite(col)).size
            if best is None or distinct > best[0]:
                best = (distinct, col)
        if best:
            cols["voltage"] = best[1]
    cols["_values"] = values
    cols["_mass_g"] = mass_g
    return cols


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
                         voltage_factor(cols["voltage"], cols.get("_values", {}).get(cols["voltage"])),
                         capacity_factor(dual_col, cols.get("_values", {}).get(dual_col),
                                         cols.get("_mass_g")), mass_g)
    if cols["capacity"] is None:
        return None
    current_values = (numbers([row[cols["current"]] for row in group])
                      if cols["current"] else np.full(len(group), np.nan))
    steps = [row[cols["step"]] for row in group] if cols["step"] else [None] * len(group)
    volts = numbers([row[cols["voltage"]] for row in group])
    caps = numbers([row[cols["capacity"]] for row in group])
    c_factor = capacity_factor(cols["capacity"], cols.get("_values", {}).get(cols["capacity"]),
                               cols.get("_mass_g"))
    v_factor = voltage_factor(cols["voltage"], cols.get("_values", {}).get(cols["voltage"]))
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
            active.setdefault("first_raw", caps[idx])
            active["v"].append(volts[idx] * v_factor)
            active["q"].append(q)
            last_end[d] = max(last_end[d], q)
    # Within one cycle group every (direction, step) block may start only once.
    # The same step restarting from zero means the cycle column does not
    # partition the data; adding the blocks together would inflate the capacity.
    peak = float(np.nanmax(caps)) if np.isfinite(caps).any() else 0.0
    restarts = {}
    for segment in segments:
        restarts.setdefault(segment["signature"], []).append(segment)
    for signature, group in restarts.items():
        if len(group) >= 2 and peak > 0 and all(
                s.get("first_raw", peak) <= 1e-3 * peak for s in group):
            label = signature[1] if signature[1] != "current" else "current sign"
            raise ValueError(
                f"Capacity resets inside one cycle: step '{label}' restarts from zero "
                f"{len(group)} times within a single cycle group; the cycle column does "
                "not partition the data")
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


def csv_delimiter(header_line):
    """Field separator of the header line.

    Comma is the contract; a header that contains no comma but a semicolon or
    tab (EC-Lab text exports) is split by that character instead, so the
    header keywords are seen by the column resolver.
    """
    if "," in header_line:
        return ","
    if ";" in header_line:
        return ";"
    if "\t" in header_line:
        return "\t"
    return ","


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
        delimiter = csv_delimiter(handle.readline())
        handle.seek(0)
        reader = csv.DictReader(handle, delimiter=delimiter)
        rows = list(reader)
        columns = reader.fieldnames or []
    if not rows:
        raise ValueError("CSV contains no data rows")
    cols = choose_columns(columns)
    cols = infer_columns(rows, columns, cols, mass_g)
    missing = [name for name, col in (("cycle", cols["cycle"]), ("voltage", cols["voltage"]))
               if col is None]
    if cols["step"] is None and cols["current"] is None:
        missing.append("step or current")
    if all(cols[k] is None for k in ("capacity", "charge_capacity", "discharge_capacity")):
        missing.append("capacity")
    if missing:
        raise ValueError("Missing required CSV columns: " + ", ".join(missing))
    if cols["step"] is not None:
        # Direction comes from the step label; a label carrying no phase
        # keyword (numeric codes, opaque abbreviations) is not guessed.
        unreadable = sorted({str(row[cols["step"]]).strip() for row in rows
                             if str(row[cols["step"]]).strip()
                             and direction(row[cols["step"]], None) == "unknown"})
        if unreadable:
            raise ValueError(
                f"Step column '{cols['step']}' has {len(unreadable)} label(s) without a "
                f"charge/discharge/rest keyword (e.g. {unreadable[:5]}); charge and discharge "
                "cannot be separated without recognizable step labels")
    else:
        # Without step labels the current sign is the only direction evidence,
        # so both signs must occur; zero (rest) rows are legitimate but optional.
        current = cols["_values"][cols["current"]]
        finite_current = current[np.isfinite(current)]
        absent_kinds = [name for name, present in (
            ("positive", (finite_current > 0).any()), ("negative", (finite_current < 0).any()))
            if not present]
        if absent_kinds:
            raise ValueError(
                f"Current column '{cols['current']}' has no {', '.join(absent_kinds)} values; "
                "without a step column the current sign alone cannot separate charge "
                "from discharge")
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
    # Plain Unicode text, not MathText: MathText is split into one <tspan> per
    # glyph whose font-family is the font Matplotlib actually resolved, which
    # is DejaVu Sans on a machine without Arial.  Plain <text> keeps the
    # requested family (Arial) in the SVG.
    ax.set_xlabel("Specific capacity (mAh g⁻¹)")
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
    # Windows Arial has no U+207B glyph, which only triggers a layout warning;
    # the SVG keeps the literal character and the viewer substitutes a font.
    with warning_control.catch_warnings():
        warning_control.filterwarnings("ignore", message="Glyph .* missing from font")
        fig.savefig(out / "figure.svg")
    # The optional PNG preview may let Matplotlib fall back to a font that has
    # the superscript-minus glyph; the SVG above keeps Arial for every text.
    for text in fig.findobj(matplotlib.text.Text):
        text.set_fontfamily(["Arial", "DejaVu Sans"])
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
