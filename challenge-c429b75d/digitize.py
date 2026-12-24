#!/usr/bin/env python3
"""Metadata-guided digitization of 2-D line and vertical-bar chart images.

Usage: python -X utf8 digitize.py IMAGE META_JSON OUTPUT_DIR

The CSV contains image estimates, never claims to recover original measurements.
Only Python standard library, numpy and Pillow are required.
"""
from __future__ import annotations

import csv
import json
import math
import re
import sys
import xml.etree.ElementTree as ET
from collections import deque
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import numpy as np
from PIL import Image, ImageColor


def first(mapping: Any, names: tuple[str, ...], default: Any = None) -> Any:
    if not isinstance(mapping, dict):
        return default
    lowered = {str(k).lower(): v for k, v in mapping.items()}
    for name in names:
        if name.lower() in lowered and lowered[name.lower()] is not None:
            return lowered[name.lower()]
    return default


def numeric(value: Any) -> float | None:
    if isinstance(value, bool) or value is None:
        return None
    try:
        result = float(value)
        return result if math.isfinite(result) else None
    except (ValueError, TypeError):
        return None


LABEL_KEYS = ("label", "title", "axis_label", "name", "text")
SCALE_WORDS = {"linear", "log", "logarithmic", "log10", "relative", "height", "category", "categorical",
               "date", "time", "datetime", "symlog", "sqrt", "inverse"}


def axis_raw(meta: dict, axis: str) -> dict:
    # Accept both top-level x_axis/y_axis records and an axes:{x:..., y:...} container.
    # Explicit top-level records take precedence when both are present.
    raw = {}
    axes = meta.get("axes")
    if isinstance(axes, dict):
        nested = first(axes, (axis, f"{axis}_axis", f"{axis}axis"), {})
        if isinstance(nested, dict):
            raw = dict(nested)
    elif isinstance(axes, list):
        # axes:[{axis: "x", label: ...}, {axis: "y", ...}] list form.
        for item in axes:
            if not isinstance(item, dict):
                continue
            identity = str(first(item, ("axis", "id", "key", "dim"), "")).lower()
            if not identity and str(item.get("name", "")).lower() in (axis, f"{axis}_axis", f"{axis}axis"):
                identity = axis
            if identity not in (axis, f"{axis}_axis", f"{axis}axis"):
                continue
            nested = {k: v for k, v in item.items() if k not in ("axis", "id", "key", "dim")}
            if str(nested.get("name", "")).lower() in (axis, f"{axis}_axis", f"{axis}axis"):
                nested.pop("name")  # "name" named the axis, not its label
            raw = {**nested, **raw}
    candidates = first(meta, (f"{axis}_axis", f"{axis}axis", f"axis_{axis}"), {})
    if isinstance(candidates, dict):
        raw = {**raw, **dict(candidates)}
    elif isinstance(candidates, str) and candidates.strip():
        # A bare string axis record is a label ("x_axis": "Time (s)") unless it names a scale.
        if candidates.strip().lower() in SCALE_WORDS:
            raw.setdefault("scale", candidates.strip())
        elif first(raw, LABEL_KEYS) is None:
            raw["label"] = candidates
    # Some schemas use x/y as axis objects; numeric x/y values are not axis objects.
    short = meta.get(axis)
    if isinstance(short, dict):
        raw = {**short, **raw}
    for key in (f"{axis}_label", f"{axis}_name", f"{axis}_title", f"{axis}label", f"{axis}_axis_label",
                f"{axis}_axis_name", f"{axis}_axis_title", f"axis_{axis}_label", f"{axis}_label_text"):
        if key in meta and first(raw, LABEL_KEYS) is None:
            raw["label"] = meta[key]
    # {"labels": {"x": ..., "y": ...}} / {"axis_labels": {...}} containers.
    for container in ("axis_labels", "axis_names", "labels", "label_map"):
        mapping = meta.get(container)
        if isinstance(mapping, dict) and first(raw, LABEL_KEYS) is None:
            value = first(mapping, (axis, f"{axis}_axis", f"{axis}axis", f"{axis}_label"))
            if value is not None:
                raw["label"] = value
    for key in (f"{axis}_scale", f"{axis}_type"):
        if key in meta and first(raw, ("scale", "type", "axis_type")) is None:
            raw["scale"] = meta[key]
    for key in (f"{axis}_range", f"{axis}_lim", f"{axis}_limits", f"{axis}_domain"):
        if key in meta and first(raw, ("range", "lim", "limits", "domain")) is None:
            raw["range"] = meta[key]
    for key in (f"{axis}_ticks", f"{axis}_tick_values"):
        if key in meta and first(raw, ("ticks", "tick_values", "values")) is None:
            raw["ticks"] = meta[key]
    for key in (f"{axis}_min", f"{axis}_max"):
        if key in meta and key.split("_")[1] not in raw:
            raw[key.split("_")[1]] = meta[key]
    return raw


def tick_records(raw: dict) -> list[dict[str, float]]:
    ticks = first(raw, ("ticks", "tick_values", "values", "major_ticks"), [])
    if isinstance(ticks, dict):
        # Accept {"0": 80, "10": 200} as value -> pixel, and {value: pixel} lists.
        ticks = [{"value": k, "pixel": v} for k, v in ticks.items()]
    result = []
    if not isinstance(ticks, list):
        return result
    for item in ticks:
        if isinstance(item, dict):
            value = numeric(first(item, ("value", "val", "data", "coordinate", "number", "label")))
            pixel = numeric(first(item, ("pixel", "px", "pixel_position", "position", "pos", "image")))
            if pixel is None:
                pixel = numeric(first(item, ("x_pixel", "y_pixel", "x", "y")))
            if value is not None:
                record = {"value": value}
                if pixel is not None:
                    record["pixel"] = pixel
                result.append(record)
        else:
            value = numeric(item)
            if value is not None:
                result.append({"value": value})
    return result


def axis_range(raw: dict, ticks: list[dict[str, float]]) -> tuple[float, float] | None:
    value = first(raw, ("range", "lim", "limits", "domain", "bounds"))
    if isinstance(value, dict):
        lo = numeric(first(value, ("min", "lower", "start", "lo")))
        hi = numeric(first(value, ("max", "upper", "end", "hi")))
    elif isinstance(value, (list, tuple)) and len(value) >= 2:
        lo, hi = numeric(value[0]), numeric(value[1])
    else:
        lo = numeric(first(raw, ("min", "minimum", "lower", "start")))
        hi = numeric(first(raw, ("max", "maximum", "upper", "end")))
    if lo is not None and hi is not None and lo != hi:
        return lo, hi
    values = [t["value"] for t in ticks]
    if len(values) >= 2 and min(values) != max(values):
        return min(values), max(values)
    return None


def explicit_bounds(meta: dict, width: int, height: int) -> tuple[float, float, float, float] | None:
    area = first(meta, ("plot_area", "plot_bbox", "axes_bbox", "chart_area", "plot_box", "axes"), None)
    if isinstance(area, dict):
        left = numeric(first(area, ("left", "x0", "xmin")))
        right = numeric(first(area, ("right", "x1", "xmax")))
        top = numeric(first(area, ("top", "y0", "ymin")))
        bottom = numeric(first(area, ("bottom", "y1", "ymax")))
        x, y = numeric(first(area, ("x",))), numeric(first(area, ("y",)))
        w, h = numeric(first(area, ("width", "w"))), numeric(first(area, ("height", "h")))
        if left is None and x is not None:
            left = x
        if top is None and y is not None:
            top = y
        if right is None and left is not None and w is not None:
            right = left + w
        if bottom is None and top is not None and h is not None:
            bottom = top + h
        if None not in (left, top, right, bottom) and left < right and top < bottom:
            return float(left), float(top), float(right), float(bottom)
    if isinstance(area, (list, tuple)) and len(area) == 4:
        vals = [numeric(v) for v in area]
        if None not in vals:
            # Contract-independent but documented convention: [left, top, right, bottom].
            l, t, r, b = map(float, vals)
            if l < r and t < b:
                return l, t, r, b
    left = numeric(first(meta, ("plot_left", "axis_left")))
    right = numeric(first(meta, ("plot_right", "axis_right")))
    top = numeric(first(meta, ("plot_top", "axis_top")))
    bottom = numeric(first(meta, ("plot_bottom", "axis_bottom")))
    if None not in (left, top, right, bottom) and left < right and top < bottom:
        return float(left), float(top), float(right), float(bottom)
    return None


def longest_run(mask: np.ndarray) -> tuple[int, int, int]:
    padded = np.concatenate(([False], mask, [False])).astype(np.int8)
    changes = np.diff(padded)
    starts = np.flatnonzero(changes == 1)
    ends = np.flatnonzero(changes == -1)
    if len(starts) == 0:
        return 0, 0, 0
    lengths = ends - starts
    index = int(np.argmax(lengths))
    return int(lengths[index]), int(starts[index]), int(ends[index] - 1)


def centers(indices: list[int]) -> list[float]:
    if not indices:
        return []
    groups = []
    current = [indices[0]]
    for value in indices[1:]:
        if value <= current[-1] + 1:
            current.append(value)
        else:
            groups.append(current)
            current = [value]
    groups.append(current)
    return [float(np.mean(group)) for group in groups]


def detect_bounds(rgb: np.ndarray) -> tuple[tuple[float, float, float, float], dict]:
    """Detect long, neutral axis spines; return pixel bounds and measured evidence."""
    height, width = rgb.shape[:2]
    neutral = (rgb.max(axis=2).astype(int) - rgb.min(axis=2).astype(int)) < 35
    dark = (rgb.mean(axis=2) < 145) & neutral
    h_rows = []
    h_segments = {}
    for y in range(height):
        if int(dark[y].sum()) < width * 0.18:
            continue
        run, start, end = longest_run(dark[y])
        if run >= width * 0.28:
            h_rows.append(y)
            h_segments[y] = (start, end, run)
    v_cols = []
    v_segments = {}
    for x in range(width):
        if int(dark[:, x].sum()) < height * 0.18:
            continue
        run, start, end = longest_run(dark[:, x])
        if run >= height * 0.28:
            v_cols.append(x)
            v_segments[x] = (start, end, run)
    hc, vc = centers(h_rows), centers(v_cols)
    if len(hc) >= 2:
        top, bottom = hc[0], hc[-1]
    elif len(hc) == 1:
        bottom = hc[0]
        top = 0.0
    else:
        top, bottom = height * 0.08, height * 0.88
    single_h = len(hc) == 1
    if len(vc) >= 2:
        left, right = vc[0], vc[-1]
    elif len(vc) == 1:
        left = vc[0]
        right = float(width - 1)
    else:
        left, right = width * 0.1, width * 0.95
    # With only left/bottom spines, their actual runs provide the missing edges.
    # Outward tick marks extend those runs beyond the corner, so the detected
    # spine row/column (not the run end) stays the authoritative edge.
    if h_segments and single_h:
        y = min(h_segments, key=lambda p: abs(p - bottom))
        start, end, _ = h_segments[y]
        if len(vc) < 2:
            left = float(left) if vc else float(start)
            right = float(end)
    if v_segments and len(vc) == 1 and (single_h or not hc):
        x = min(v_segments, key=lambda p: abs(p - left))
        start, end, _ = v_segments[x]
        top = float(start)
        bottom = float(bottom) if hc else float(end)
    left = float(np.clip(left, 0, width - 2))
    right = float(np.clip(right, left + 2, width - 1))
    top = float(np.clip(top, 0, height - 2))
    bottom = float(np.clip(bottom, top + 2, height - 1))
    evidence = {"method": "detected_neutral_spines", "horizontal_spine_rows": hc,
                "vertical_spine_columns": vc, "image_size": [width, height]}
    return (left, top, right, bottom), evidence


@dataclass
class Axis:
    name: str
    label: str
    scale: str
    ticks: list[dict[str, float]]
    data_range: tuple[float, float] | None
    pixel_bounds: tuple[float, float]
    method: str = ""
    coefficients: tuple[float, float] = (1.0, 0.0)  # transformed value = a * pixel + b
    label_source: str = "metadata"

    def calibrate(self) -> None:
        pairs = [(t["pixel"], t["value"]) for t in self.ticks if "pixel" in t]
        transform = math.log10 if self.scale == "log" else (lambda v: v)
        if len(pairs) >= 2:
            px = np.array([p[0] for p in pairs], dtype=float)
            values = np.array([transform(p[1]) for p in pairs], dtype=float)
            if np.ptp(px) > 0:
                a, b = np.polyfit(px, values, 1)
                self.coefficients = float(a), float(b)
                self.method = "least_squares_tick_pixels"
                return
        if self.data_range is None:
            self.data_range = (0.0, 1.0) if self.scale == "relative" else (0.0, 1.0)
        lo, hi = self.data_range
        p0, p1 = self.pixel_bounds
        if self.scale == "log":
            if lo <= 0 or hi <= 0:
                raise ValueError("log axis requires positive limits/ticks")
            lo, hi = math.log10(lo), math.log10(hi)
        a = (hi - lo) / (p1 - p0)
        b = lo - a * p0
        self.coefficients = float(a), float(b)
        self.method = "plot_bounds_and_range"

    def value(self, pixel: float | np.ndarray) -> float | np.ndarray:
        a, b = self.coefficients
        transformed = a * pixel + b
        return 10.0 ** transformed if self.scale == "log" else transformed

    def pixel(self, value: float) -> float:
        transformed = math.log10(value) if self.scale == "log" else value
        a, b = self.coefficients
        return (transformed - b) / a


MATPLOTLIB_TAB10 = [(31, 119, 180), (255, 127, 14), (44, 160, 44), (214, 39, 40), (148, 103, 189),
                    (140, 86, 75), (227, 119, 194), (127, 127, 127), (188, 189, 34), (23, 190, 207)]
MATPLOTLIB_TAB10_NAMES = {"tab:" + name: rgb for name, rgb in zip(
    ("blue", "orange", "green", "red", "purple", "brown", "pink", "gray", "olive", "cyan"), MATPLOTLIB_TAB10)}


def parse_color(value: Any) -> tuple[tuple[int, int, int], str]:
    if isinstance(value, (list, tuple)) and len(value) >= 3:
        channels = list(value[:3])
        values = [float(v) for v in channels]
        # JSON integer triplets are conventional 8-bit RGB, including [0, 0, 1].
        # Only floating-point triplets use the normalized 0..1 convention.
        normalized = any(isinstance(v, float) and not isinstance(v, bool) for v in channels)
        if normalized and all(0.0 <= v <= 1.0 for v in values):
            values = [v * 255.0 for v in values]
        rgb = tuple(int(np.clip(round(v), 0, 255)) for v in values)
        return rgb, "#%02x%02x%02x" % rgb
    text = str(value or "#000000").strip()
    try:
        rgb = ImageColor.getrgb(text)
        if len(rgb) == 4:
            rgb = rgb[:3]
        return tuple(rgb), "#%02x%02x%02x" % rgb
    except ValueError:
        # Matplotlib style names ("tab:blue", "C0".."C9") are not CSS colours.
        key = text.lower()
        if re.fullmatch(r"c[0-9]", key):
            rgb = MATPLOTLIB_TAB10[int(key[1])]
            return rgb, "#%02x%02x%02x" % rgb
        if key in MATPLOTLIB_TAB10_NAMES:
            rgb = MATPLOTLIB_TAB10_NAMES[key]
            return rgb, "#%02x%02x%02x" % rgb
        match = re.search(r"(\d+)\s*,\s*(\d+)\s*,\s*(\d+)", text)
        if match:
            rgb = tuple(int(np.clip(int(v), 0, 255)) for v in match.groups())
            return rgb, "#%02x%02x%02x" % rgb
        return (0, 0, 0), "#000000"


def series_records(meta: dict) -> list[dict]:
    raw = first(meta, ("series", "curves", "datasets", "traces", "plots", "lines", "data_series"), [])
    if isinstance(raw, dict):
        converted = []
        for name, value in raw.items():
            item = dict(value) if isinstance(value, dict) else {}
            item.setdefault("name", name)
            converted.append(item)
        raw = converted
    result = []
    if not isinstance(raw, list):
        raw = []
    for index, item in enumerate(raw, 1):
        if not isinstance(item, dict):
            item = {"name": str(item)}
        name = str(first(item, ("name", "label", "id", "title"), f"series_{index}"))
        rgb, color = parse_color(first(item, ("color", "colour", "rgb", "line_color", "fill"), "#000000"))
        kind = str(first(item, ("type", "kind", "chart_type", "plot_type", "style"), "line")).lower()
        baseline = numeric(first(item, ("baseline", "base", "y0"), first(meta, ("baseline", "y_baseline"), 0.0)))
        result.append({"name": name, "rgb": rgb, "color": color, "kind": kind, "baseline": baseline or 0.0})
    return result


def components(mask: np.ndarray) -> list[dict]:
    """8-connected components, implemented locally to avoid an scipy dependency."""
    visited = np.zeros(mask.shape, dtype=bool)
    result = []
    height, width = mask.shape
    for y, x in np.argwhere(mask):
        y, x = int(y), int(x)
        if visited[y, x]:
            continue
        queue = deque([(y, x)])
        visited[y, x] = True
        coords = []
        while queue:
            cy, cx = queue.popleft()
            coords.append((cy, cx))
            for dy in (-1, 0, 1):
                for dx in (-1, 0, 1):
                    if dy == 0 and dx == 0:
                        continue
                    ny, nx = cy + dy, cx + dx
                    if 0 <= ny < height and 0 <= nx < width and mask[ny, nx] and not visited[ny, nx]:
                        visited[ny, nx] = True
                        queue.append((ny, nx))
        array = np.array(coords, dtype=int)
        ys, xs = array[:, 0], array[:, 1]
        result.append({"coords": array, "area": len(coords), "x0": int(xs.min()), "x1": int(xs.max()),
                       "y0": int(ys.min()), "y1": int(ys.max()), "span": int(xs.max() - xs.min() + 1)})
    return result


def color_mask(crop: np.ndarray, targets: list[tuple[int, int, int]], index: int) -> tuple[np.ndarray, np.ndarray]:
    pixels = crop.astype(np.float32)
    distances = np.stack([np.sqrt(np.sum((pixels - np.array(target, dtype=np.float32)) ** 2, axis=2)) for target in targets])
    nearest = np.argmin(distances, axis=0)
    own = distances[index]
    other = [float(np.linalg.norm(np.array(targets[index], dtype=float) - np.array(t, dtype=float)))
             for j, t in enumerate(targets) if j != index]
    separation = min(other) if other else 255.0
    threshold = min(78.0, max(30.0, separation * 0.38))
    # White/near-white series cannot be distinguished reliably from the background.
    if min(targets[index]) > 242:
        threshold = 0.0
    mask = (nearest == index) & (own <= threshold)
    return mask, own


def components_touch(a: dict, b: dict, clearance: float) -> bool:
    """True when the bounding boxes of two components lie within `clearance` pixels."""
    dx = max(0, max(a["x0"], b["x0"]) - min(a["x1"], b["x1"]))
    dy = max(0, max(a["y0"], b["y0"]) - min(a["y1"], b["y1"]))
    return math.hypot(dx, dy) <= clearance


def component_clusters(comps: list[dict], clearance: float) -> list[list[dict]]:
    """Group same-colour components whose bounding boxes lie within `clearance`."""
    remaining = list(comps)
    clusters = []
    while remaining:
        seed = remaining.pop()
        cluster = [seed]
        changed = True
        while changed:
            changed = False
            for comp in list(remaining):
                if any(components_touch(comp, other, clearance) for other in cluster):
                    cluster.append(comp)
                    remaining = [r for r in remaining if r is not comp]
                    changed = True
        clusters.append(cluster)
    return clusters


def pixel_gap(a: np.ndarray, b: np.ndarray) -> float:
    """Smallest pixel distance between two pixel coordinate arrays."""
    best = float("inf")
    for start in range(0, len(a), 256):
        chunk = a[start:start + 256].astype(float)
        best = min(best, float(np.sqrt(((chunk[:, None, :] - b[None, :, :].astype(float)) ** 2).sum(-1)).min()))
    return best


def extract_line(mask: np.ndarray, distances: np.ndarray, left: float, top: float,
                 xaxis: Axis, yaxis: Axis, max_points: int = 1600) -> tuple[list[dict], dict]:
    comps = [c for c in components(mask) if c["area"] >= 2]
    if not comps:
        return [], {"points": 0, "coverage": 0.0, "reason": "no connected pixels matched series color"}
    widest = max(c["span"] for c in comps)
    # Proportional span thresholds fail when crossings cut the curve into short
    # pieces or the series itself is dashed: the legend handle then passes the
    # cut, and JPEG fragments of the real curve are dropped instead.  A legend
    # sample is a small group of same-colour pixels far from every other pixel
    # of that colour; pieces of a curve lie within a few pixels of their
    # neighbours even when dashed or compression-fragmented.  Drop isolated
    # small clusters only (bounding boxes are too coarse: a curved component's
    # box covers the whole legend area).
    clearance = max(12.0, 0.02 * mask.shape[1])
    if len(comps) > 1:
        clusters = component_clusters(comps, clearance)

        def span(cluster):
            return max(c["x1"] for c in cluster) - min(c["x0"] for c in cluster) + 1

        main = max(span(cluster) for cluster in clusters)
        keep = []
        for cluster in clusters:
            if span(cluster) >= main or span(cluster) >= max(3, 0.08 * mask.shape[1]):
                keep.extend(cluster)
                continue
            inside = np.vstack([c["coords"] for c in cluster])
            outside = np.vstack([c["coords"] for other in clusters if other is not cluster for c in other])
            if outside.size == 0 or pixel_gap(inside, outside) <= clearance:
                keep.extend(cluster)
        comps = keep or comps
        # Bounding-box clustering can still fold a legend handle into the
        # curve cluster, so test every short component on its own pixels.
        small = [c for c in comps if c["span"] < max(3, 0.08 * mask.shape[1])]
        dropped = []
        for comp in small:
            inside = comp["coords"]
            outside = np.vstack([c["coords"] for c in comps if c is not comp])
            if outside.size and pixel_gap(inside, outside) > clearance:
                dropped.append(comp)
        if dropped and len(comps) - len(dropped) >= 1:
            comps = [c for c in comps if not any(c is d for d in dropped)]
        widest = max(c["span"] for c in comps)
    selected = comps
    if not selected:
        selected = [max(comps, key=lambda c: (c["span"], c["area"]))]
    selected_mask = np.zeros(mask.shape, dtype=bool)
    for comp in selected:
        yy, xx = comp["coords"][:, 0], comp["coords"][:, 1]
        selected_mask[yy, xx] = True
    observed = {}
    thickness = {}
    color_errors = {}
    for x in range(mask.shape[1]):
        ys = np.flatnonzero(selected_mask[:, x])
        if len(ys):
            observed[x] = float(np.median(ys))
            thickness[x] = float(ys.max() - ys.min() + 1)
            color_errors[x] = float(np.median(distances[ys, x]))
    if not observed:
        return [], {"points": 0, "coverage": 0.0, "reason": "selected components have no columns"}
    xs = sorted(observed)
    # Interpolate only short acquisition gaps (compression/crossings), never extrapolate.
    gap_limit = max(2, round(mask.shape[1] * 0.015))
    for a, b in zip(xs, xs[1:]):
        gap = b - a - 1
        if 0 < gap <= gap_limit:
            for x in range(a + 1, b):
                fraction = (x - a) / (b - a)
                observed[x] = observed[a] * (1 - fraction) + observed[b] * fraction
                thickness[x] = 2.0
                color_errors[x] = float("nan")
    all_x = sorted(observed)
    if len(all_x) > max_points:
        indices = np.linspace(0, len(all_x) - 1, max_points).round().astype(int)
        all_x = [all_x[i] for i in sorted(set(indices))]
    points = []
    for x in all_x:
        px, py = left + 2 + x, top + 2 + observed[x]
        a, _ = yaxis.coefficients
        if yaxis.scale == "log":
            y_value = float(yaxis.value(py))
            uncertainty = abs(y_value * math.log(10) * a * max(0.7, thickness[x] / 2))
        else:
            y_value = float(yaxis.value(py))
            uncertainty = abs(a * max(0.7, thickness[x] / 2))
        points.append({"x": float(xaxis.value(px)), "y": y_value, "px": px, "py": py,
                       "uncertainty_y": float(uncertainty), "interpolated": not math.isfinite(color_errors.get(x, float("nan")))})
    measured_errors = [v for v in color_errors.values() if math.isfinite(v)]
    diagnostics = {"points": len(points), "observed_columns": len(xs), "coverage": len(xs) / mask.shape[1],
                   "components": len(comps), "selected_components": len(selected),
                   "median_line_thickness_px": float(np.median(list(thickness.values()))),
                   "median_color_distance_rgb": float(np.median(measured_errors)) if measured_errors else None,
                   "median_y_uncertainty": float(np.median([p["uncertainty_y"] for p in points])),
                   "interpolated_points": sum(p["interpolated"] for p in points)}
    return points, diagnostics


def extract_bars(mask: np.ndarray, left: float, top: float, xaxis: Axis, yaxis: Axis,
                 baseline: float) -> tuple[list[dict], dict]:
    columns = {}
    for x in range(mask.shape[1]):
        ys = np.flatnonzero(mask[:, x])
        if len(ys) >= 1 and ys.max() - ys.min() + 1 >= 3:
            columns[x] = (int(ys.min()), int(ys.max()))
    if not columns:
        return [], {"points": 0, "bars": 0, "reason": "no vertical runs of at least 3 pixels"}
    groups = []
    current = [columns.keys().__iter__().__next__()] if columns else []
    for x in sorted(columns)[1:]:
        if x - current[-1] <= 2:
            current.append(x)
        else:
            groups.append(current)
            current = [x]
    groups.append(current)
    points = []
    rejected = 0
    baseline_absolute = yaxis.pixel(baseline)
    baseline_local = baseline_absolute - (top + 2)
    baseline_visible = -2 <= baseline_local <= mask.shape[0] + 2
    for group in groups:
        heights = [columns[x][1] - columns[x][0] + 1 for x in group]
        if max(heights) < 4:
            rejected += 1
            continue  # horizontal legend handles and colored text specks
        bottoms = [columns[x][1] for x in group]
        if baseline_visible and abs(float(np.median(bottoms)) - baseline_local) > max(6.0, mask.shape[0] * 0.04):
            rejected += 1
            continue  # vertical legend handle: unlike data sticks it does not share the declared baseline
        interior = group
        if len(group) >= 5:
            interior = group[1:-1]  # avoid antialiased side edges
        tops = np.array([columns[x][0] for x in interior], dtype=float)
        px = left + 2 + float(np.mean(group))
        py = top + 2 + float(np.median(tops))
        a, _ = yaxis.coefficients
        y_value = float(yaxis.value(py))
        uncertainty_px = max(1.0, float(np.std(tops)) / 2 + 0.5)
        uncertainty = abs(y_value * math.log(10) * a * uncertainty_px) if yaxis.scale == "log" else abs(a * uncertainty_px)
        points.append({"x": float(xaxis.value(px)), "y": y_value, "px": px, "py": py,
                       "uncertainty_y": float(uncertainty), "width_px": len(group), "baseline": baseline,
                       "interpolated": False})
    diagnostics = {"points": len(points), "bars": len(points), "candidate_groups": len(groups),
                   "rejected_short_or_off_baseline_groups": rejected,
                   "median_y_uncertainty": float(np.median([p["uncertainty_y"] for p in points])) if points else None}
    return points, diagnostics


def esc(value: Any) -> str:
    return (str(value).replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;").replace('"', "&quot;"))


def fmt(value: float) -> str:
    if value == 0:
        return "0"
    if abs(value) >= 1e4 or abs(value) < 1e-3:
        return f"{value:.3e}"
    return f"{value:.6g}"


def safe_id(value: str, index: int) -> str:
    cleaned = re.sub(r"[^A-Za-z0-9_.-]+", "-", value).strip("-")
    return f"series-{index}-{cleaned or 'data'}"


def tick_values(axis: Axis, lo: float, hi: float) -> list[float]:
    provided = [t["value"] for t in axis.ticks if min(lo, hi) - 1e-12 <= t["value"] <= max(lo, hi) + 1e-12]
    if len(provided) >= 2:
        return sorted(set(provided))
    if axis.scale == "relative":
        return [0.0, 0.25, 0.5, 0.75, 1.0]
    if axis.scale == "log" and lo > 0 and hi > 0:
        start, end = math.floor(math.log10(min(lo, hi))), math.ceil(math.log10(max(lo, hi)))
        values = [10.0 ** p for p in range(start, end + 1) if min(lo, hi) <= 10.0 ** p <= max(lo, hi)]
        if len(values) >= 2:
            return values
        return [min(lo, hi), max(lo, hi)]
    return [lo + (hi - lo) * i / 5 for i in range(6)]


def make_svg(path: Path, image_size: tuple[int, int], bounds: tuple[float, float, float, float],
             xaxis: Axis, yaxis: Axis, series: list[dict], extracted: list[list[dict]]) -> None:
    width, height = image_size
    left, top, right, bottom = bounds
    # Keep the calibrated plot-frame location; text remains editable SVG text.
    left, right = max(45, left), min(width - 20, right)
    top, bottom = max(20, top), min(height - 35, bottom)
    xlo, xhi = float(xaxis.value(bounds[0])), float(xaxis.value(bounds[2]))
    ybottom, ytop = float(yaxis.value(bounds[3])), float(yaxis.value(bounds[1]))
    ymin, ymax = min(ybottom, ytop), max(ybottom, ytop)

    def sx(x: float) -> float:
        return left + (x - xlo) / (xhi - xlo) * (right - left)

    def sy(y: float) -> float:
        if yaxis.scale == "log":
            y, ymin_t, ymax_t = math.log10(y), math.log10(ymin), math.log10(ymax)
        else:
            y, ymin_t, ymax_t = y, ymin, ymax
        return bottom - (y - ymin_t) / (ymax_t - ymin_t) * (bottom - top)

    lines = [f'<svg xmlns="http://www.w3.org/2000/svg" width="{width}" height="{height}" viewBox="0 0 {width} {height}">',
             '<title>Digitized chart estimate</title>',
             '<desc>Data estimated from raster pixels using supplied metadata; not original measurement records. All labels are text and all data marks are vector primitives.</desc>',
             '<g id="chart" font-family="Arial, Helvetica, sans-serif" font-size="13" fill="#222222">',
             f'<rect id="plot-background" x="{left:.2f}" y="{top:.2f}" width="{right-left:.2f}" height="{bottom-top:.2f}" fill="#ffffff"/>',
             '<g id="axes" stroke="#222222" stroke-width="1" fill="none">',
             f'<line x1="{left:.2f}" y1="{bottom:.2f}" x2="{right:.2f}" y2="{bottom:.2f}"/>',
             f'<line x1="{left:.2f}" y1="{top:.2f}" x2="{left:.2f}" y2="{bottom:.2f}"/>', '</g>']
    xticks, yticks = tick_values(xaxis, xlo, xhi), tick_values(yaxis, ymin, ymax)
    lines.append('<g id="x-ticks">')
    for value in xticks:
        x = sx(value)
        lines.extend([f'<line x1="{x:.2f}" y1="{bottom:.2f}" x2="{x:.2f}" y2="{bottom+5:.2f}" stroke="#222"/>',
                      f'<text x="{x:.2f}" y="{bottom+20:.2f}" text-anchor="middle" stroke="none">{esc(fmt(value))}</text>'])
    lines.append('</g><g id="y-ticks">')
    for value in yticks:
        if yaxis.scale == "log" and value <= 0:
            continue  # non-positive ticks cannot be placed on a log axis
        y = sy(value)
        if not top - 0.1 <= y <= bottom + 0.1:
            continue
        lines.extend([f'<line x1="{left-5:.2f}" y1="{y:.2f}" x2="{left:.2f}" y2="{y:.2f}" stroke="#222"/>',
                      f'<text x="{left-9:.2f}" y="{y+4:.2f}" text-anchor="end" stroke="none">{esc(fmt(value))}</text>'])
    lines.append('</g>')
    lines.append(f'<text id="x-label" x="{(left+right)/2:.2f}" y="{min(height-5,bottom+45):.2f}" text-anchor="middle">{esc(xaxis.label)}</text>')
    lines.append(f'<text id="y-label" x="16" y="{(top+bottom)/2:.2f}" text-anchor="middle" transform="rotate(-90 16 {(top+bottom)/2:.2f})">{esc(yaxis.label)}</text>')
    lines.append('<g id="data" fill="none">')
    for index, (info, points) in enumerate(zip(series, extracted), 1):
        element_id = safe_id(info["name"], index)
        color = info["color"]
        kind = info["kind"]
        # Line width follows the thickness measured in the raster (SVG units are image pixels).
        stroke_width = float(np.clip(numeric(info.get("stroke_width")) or 2.0, 1.0, 8.0))
        lines.append(f'<g id="{esc(element_id)}" data-series="{esc(info["name"])}" data-estimate="raster-digitization" stroke="{color}">')
        if any(word in kind for word in ("bar", "stick", "stem", "vline", "column")):
            for j, point in enumerate(points, 1):
                x, y = sx(point["x"]), sy(point["y"])
                base = sy(point["baseline"])
                base = min(bottom, max(top, base))
                if "bar" in kind or "column" in kind:
                    bar_width = max(1.0, point["width_px"] * (right - left) / max(1, bounds[2] - bounds[0]))
                    y0, y1 = min(y, base), max(y, base)
                    lines.append(f'<rect id="{esc(element_id)}-bar-{j}" x="{x-bar_width/2:.3f}" y="{y0:.3f}" width="{bar_width:.3f}" height="{max(0.1,y1-y0):.3f}" fill="{color}" stroke="{color}" data-x="{point["x"]:.10g}" data-y="{point["y"]:.10g}"/>')
                else:
                    lines.append(f'<line id="{esc(element_id)}-stem-{j}" x1="{x:.3f}" y1="{base:.3f}" x2="{x:.3f}" y2="{y:.3f}" stroke-width="{max(1.0,point["width_px"]):.2f}" data-x="{point["x"]:.10g}" data-y="{point["y"]:.10g}"/>')
        elif points:
            # Split unsupported long gaps instead of inventing a continuous segment.
            max_gap = max(4.0, (bounds[2] - bounds[0]) * 0.035)
            segments = []
            current = [points[0]]
            for point in points[1:]:
                if point["px"] - current[-1]["px"] > max_gap:
                    segments.append(current)
                    current = [point]
                else:
                    current.append(point)
            segments.append(current)
            for j, segment in enumerate(segments, 1):
                d = " ".join(("M" if k == 0 else "L") + f"{sx(p['x']):.3f},{sy(p['y']):.3f}" for k, p in enumerate(segment))
                lines.append(f'<path id="{esc(element_id)}-path-{j}" d="{d}" fill="none" stroke="{color}" stroke-width="{stroke_width:.2f}" stroke-linejoin="round" stroke-linecap="round"/>')
        lines.append('</g>')
    lines.append('</g><g id="legend" font-size="13">')
    legend_x, legend_y = right - 145, top + 18
    for index, info in enumerate(series):
        y = legend_y + index * 20
        handle_width = float(np.clip(numeric(info.get("stroke_width")) or 2.0, 1.0, 8.0))
        lines.append(f'<line x1="{legend_x:.2f}" y1="{y-4:.2f}" x2="{legend_x+25:.2f}" y2="{y-4:.2f}" stroke="{info["color"]}" stroke-width="{handle_width:.2f}"/>')
        lines.append(f'<text x="{legend_x+32:.2f}" y="{y:.2f}" fill="#222">{esc(info["name"])}</text>')
    lines.extend(['</g>', '</g>', '</svg>'])
    path.write_text("\n".join(lines) + "\n", encoding="utf-8")


def prepare_axes(meta: dict, bounds: tuple[float, float, float, float]) -> tuple[Axis, Axis]:
    left, top, right, bottom = bounds
    axes = []
    for name, pixels in (("x", (left, right)), ("y", (bottom, top))):
        raw = axis_raw(meta, name)
        scale = str(first(raw, ("scale", "axis_type", "type"), "linear")).lower()
        if any(word in scale for word in ("relative", "ratio", "height", "proportion", "fraction", "normalized", "normalised")):
            scale = "relative"
        elif "log" in scale:
            scale = "log"
        else:
            scale = "linear"
        label = axis_label(raw)
        ticks = tick_records(raw)
        limits = axis_range(raw, ticks)
        if scale == "relative" and limits is None:
            limits = (0.0, 1.0)
        axis = Axis(name, label, scale, ticks, limits, pixels)
        axis.calibrate()
        axis.label_source = "metadata" if label else "missing_in_metadata"
        axes.append(axis)
    return axes[0], axes[1]


def axis_label(raw: dict) -> str:
    """Axis name exactly as supplied (stripped); '' when metadata provides none.

    Unwrap {"text": ...} / single-item list forms.  No placeholder is invented:
    make_svg still emits an empty editable <text> element for a missing name.
    """
    value = first(raw, LABEL_KEYS, "")
    if isinstance(value, dict):
        value = first(value, ("text", "label", "title", "name", "value"), "")
    elif isinstance(value, (list, tuple)):
        value = value[0] if value else ""
    return str(value).strip()


def write_csv(path: Path, series: list[dict], extracted: list[list[dict]]) -> int:
    count = 0
    with path.open("w", encoding="utf-8", newline="") as handle:
        writer = csv.writer(handle)
        writer.writerow(["series", "x", "y"])
        for info, points in zip(series, extracted):
            for point in points:
                writer.writerow([info["name"], f"{point['x']:.10g}", f"{point['y']:.10g}"])
                count += 1
    return count


def finalize_result(out: Path, result: dict) -> dict:
    """Add the current Harbor case's exact output-contract fields when available."""
    case_path = Path("/input/case.json")
    if not case_path.is_file():
        return result
    try:
        case = json.loads(case_path.read_text(encoding="utf-8"))
    except Exception as exc:
        result["status"] = "partial"
        result["contract_error"] = f"{type(exc).__name__}: {exc}"
        return result
    result["case_id"] = case.get("case_id")
    if result.get("status") == "success":
        result["status"] = "complete"
    contract = case.get("output_contract") or {}
    if not isinstance(contract, dict):
        result["status"] = "partial"
        result["contract_error"] = "output_contract is not an object"
        return result
    for key, spec in contract.items():
        if not isinstance(spec, dict):
            continue
        kind = spec.get("type")
        value = spec.get("value")
        if kind == "path":
            candidate = out / Path(str(value or key)).name
            result[key] = value if candidate.is_file() else None
            if spec.get("required") and not candidate.is_file():
                result["status"] = "partial" if result.get("status") == "complete" else "failed"
        elif key in result:
            continue
        elif key in ("uncertainty", "uncertainties"):
            result[key] = [result.get("uncertainty") or result.get("error") or "Image-derived estimates; see diagnostics.json"]
        elif key == "evidence":
            result[key] = ["diagnostics.json"]
        elif kind == "array":
            result[key] = result.get("outputs", [])
        elif kind == "object":
            result[key] = {"outputs": result.get("outputs", []), "row_count": result.get("row_count", 0),
                           "series_count": result.get("series_count", 0)}
        elif kind == "boolean":
            result[key] = result.get("status") == "complete"
        elif kind == "number":
            result[key] = result.get("row_count", 0)
        else:
            result[key] = value if value is not None else result.get("status")
    result.setdefault("uncertainties", ["CSV values are image-derived estimates; see diagnostics.json"])
    return result


def write_result(out: Path, result: dict) -> None:
    (out / "result.json").write_text(json.dumps(finalize_result(out, result), ensure_ascii=False, indent=2), encoding="utf-8")


def failure_outputs(out: Path, message: str) -> None:
    out.mkdir(parents=True, exist_ok=True)
    (out / "data.csv").write_text("series,x,y\n", encoding="utf-8")
    (out / "diagnostics.json").write_text(json.dumps({"status": "failed", "error": message, "estimated_data": False}, ensure_ascii=False, indent=2), encoding="utf-8")
    write_result(out, {"status": "failed", "row_count": 0, "series_count": 0,
                       "outputs": ["data.csv"], "error": message, "uncertainty": message})


def main(argv: list[str]) -> int:
    if len(argv) != 4:
        print("Usage: python -X utf8 digitize.py IMAGE META_JSON OUTPUT_DIR", file=sys.stderr)
        return 2
    image_path, meta_path, out = Path(argv[1]), Path(argv[2]), Path(argv[3])
    out.mkdir(parents=True, exist_ok=True)
    try:
        meta = json.loads(meta_path.read_text(encoding="utf-8"))
        with Image.open(image_path) as image:
            rgb_image = image.convert("RGB")
            rgb = np.asarray(rgb_image)
            image_size = rgb_image.size
        height, width = rgb.shape[:2]
        bounds = explicit_bounds(meta, width, height)
        if bounds is None:
            bounds, bound_evidence = detect_bounds(rgb)
        else:
            bound_evidence = {"method": "metadata_plot_area", "image_size": [width, height]}
        xaxis, yaxis = prepare_axes(meta, bounds)
        series = series_records(meta)
        if not series:
            raise ValueError("meta.json contains no series records")
        left, top, right, bottom = bounds
        # Two-pixel inset excludes axis spines; absolute coordinates are recovered by +left/+top offsets.
        x0, x1 = max(0, int(math.ceil(left)) + 2), min(width, int(math.floor(right)) - 1)
        y0, y1 = max(0, int(math.ceil(top)) + 2), min(height, int(math.floor(bottom)) - 1)
        if x1 <= x0 or y1 <= y0:
            raise ValueError("plot area is too small for digitization")
        crop = rgb[y0:y1, x0:x1]
        # Calibration and extraction use the same inset convention.
        xaxis.pixel_bounds = (left, right)
        yaxis.pixel_bounds = (bottom, top)
        targets = [info["rgb"] for info in series]
        masks = [color_mask(crop, targets, i) for i in range(len(series))]
        extracted, series_diagnostics = [], []
        for i, info in enumerate(series):
            mask, distances = masks[i]
            if any(word in info["kind"] for word in ("bar", "stick", "stem", "vline", "column")):
                points, diag = extract_bars(mask, left, top, xaxis, yaxis, info["baseline"])
            else:
                points, diag = extract_line(mask, distances, left, top, xaxis, yaxis)
                info["stroke_width"] = diag.get("median_line_thickness_px")
            diag.update({"name": info["name"], "color": info["color"], "type": info["kind"],
                         "matched_pixels": int(mask.sum()), "estimate_not_original_data": True})
            extracted.append(points)
            series_diagnostics.append(diag)
        row_count = write_csv(out / "data.csv", series, extracted)
        make_svg(out / "figure.svg", image_size, bounds, xaxis, yaxis, series, extracted)
        # Parse our own output as a structural check; fail honestly if malformed.
        root = ET.parse(out / "figure.svg").getroot()
        if any(e.tag.endswith("image") for e in root.iter()):
            raise RuntimeError("internal safeguard: raster image element appeared in SVG")
        diagnostics = {
            "status": "success" if all(series_diagnostics) and all(d["points"] > 0 for d in series_diagnostics) else "partial",
            "estimate_not_original_data": True,
            "source_image": image_path.name,
            "image_size": [width, height],
            "plot_bounds_pixels": {"left": left, "top": top, "right": right, "bottom": bottom},
            "bounds_evidence": bound_evidence,
            "calibration": {
                "x": {"label": xaxis.label, "label_source": xaxis.label_source, "scale": xaxis.scale, "method": xaxis.method,
                      "range_at_plot_bounds": [float(xaxis.value(left)), float(xaxis.value(right))]},
                "y": {"label": yaxis.label, "label_source": yaxis.label_source, "scale": yaxis.scale, "method": yaxis.method,
                      "range_at_plot_bounds": [float(yaxis.value(bottom)), float(yaxis.value(top))]}
            },
            "sampling": "line: one median center per matched pixel column, short gaps only interpolated; bars: median top per contiguous vertical-run group",
            "uncertainty": "diagnostics are pixel-sampling/color-fit estimates; CSV schema remains exactly series,x,y",
            "series": series_diagnostics,
            "row_count": row_count
        }
        (out / "diagnostics.json").write_text(json.dumps(diagnostics, ensure_ascii=False, indent=2), encoding="utf-8")
        status = diagnostics["status"]
        write_result(out, {"status": status, "row_count": row_count,
            "series_count": len(series), "outputs": ["data.csv", "figure.svg"],
            "diagnostics": "diagnostics.json", "estimate_not_original_data": True})
        return 0
    except Exception as exc:
        message = f"{type(exc).__name__}: {exc}"
        failure_outputs(out, message)
        print(f"digitize.py: {message}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    raise SystemExit(main(sys.argv))
