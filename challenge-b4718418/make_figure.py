#!/usr/bin/env python3
"""Create multi-channel fluorescence panels using Pillow, NumPy and Matplotlib."""
import json
import math
import re
import sys
import xml.etree.ElementTree as ET
from pathlib import Path

import matplotlib
matplotlib.use("Agg")
import matplotlib.pyplot as plt
import matplotlib.transforms as mtransforms
import numpy as np
from matplotlib.font_manager import FontProperties
from matplotlib.textpath import TextPath
from PIL import Image

plt.rcParams.update({"font.family": "Arial", "font.size": 7,
                     "svg.fonttype": "none", "axes.linewidth": 0.6})


def norm(key):
    return re.sub(r"[^a-z0-9]+", "", str(key).lower())


def ci_get(mapping, key, default=None):
    target = norm(key)
    for candidate, value in mapping.items():
        if norm(candidate) == target:
            return value
    return default


def local(tag):
    return tag.rsplit("}", 1)[-1]


def repair_mojibake(text):
    """Undo a latin-1 mis-decode of UTF-8 bytes (e.g. 'Âµm' -> 'µm'); keep text otherwise."""
    text = str(text)
    if any(ch in text for ch in "ÂÃÎ"):
        try:
            return text.encode("latin-1").decode("utf-8")
        except UnicodeError:
            return text
    return text


def pixel_um(value, unit):
    number = float(value)
    if not math.isfinite(number) or number <= 0:
        raise ValueError("PhysicalSizeX must be finite and positive")
    unit = repair_mojibake(unit or "µm").strip().lower().replace("μ", "µ")
    if unit in ("µm", "um", "micrometer", "micrometre"):
        return number
    if unit in ("nm", "nanometer", "nanometre"):
        return number / 1000.0
    raise ValueError(f"Unsupported PhysicalSizeXUnit: {unit}")


def parse_channel_list(items):
    channels = []
    for index, item in enumerate(items):
        name = ci_get(item, "Name")
        wavelength = ci_get(item, "EmissionWavelength")
        if name is None or wavelength is None:
            raise ValueError(f"Channel {index + 1} lacks Name or EmissionWavelength")
        wavelength = float(wavelength)
        if not math.isfinite(wavelength):
            raise ValueError(f"Invalid emission wavelength for {name}")
        channels.append({"name": str(name), "wavelength_nm": wavelength})
    if not channels:
        raise ValueError("Metadata contains no channels")
    return channels


def parse_ome(description):
    root = ET.fromstring(description)
    pixels = next((e for e in root.iter() if local(e.tag) == "Pixels"), None)
    if pixels is None:
        raise ValueError("OME-XML has no Pixels element")
    size = ci_get(pixels.attrib, "PhysicalSizeX")
    if size is None:
        raise ValueError("OME Pixels lacks PhysicalSizeX")
    unit = ci_get(pixels.attrib, "PhysicalSizeXUnit", "µm")
    bits = int(ci_get(pixels.attrib, "SignificantBits", 16))
    elements = [e for e in pixels if local(e.tag) == "Channel"]
    channels = parse_channel_list([e.attrib for e in elements])
    return pixel_um(size, unit), bits, channels


def sidecar_paths(path):
    candidates = [path.with_suffix(".json")]
    if path.name.lower().endswith(".ome.tif"):
        candidates.insert(0, path.with_name(path.name[:-8] + ".json"))
    elif path.name.lower().endswith(".ome.tiff"):
        candidates.insert(0, path.with_name(path.name[:-9] + ".json"))
    return list(dict.fromkeys(candidates))


def parse_sidecar(path):
    data = json.loads(path.read_text(encoding="utf-8-sig"))
    size = ci_get(data, "PhysicalSizeX")
    if size is None:
        raise ValueError(f"{path.name} lacks PhysicalSizeX")
    unit = ci_get(data, "PhysicalSizeXUnit", "µm")
    bits = int(ci_get(data, "SignificantBits", 16))
    channels = parse_channel_list(ci_get(data, "Channels", []))
    return pixel_um(size, unit), bits, channels


def read_sample(sample, input_dir):
    path = input_dir / str(sample["file"])
    if not path.is_file():
        raise FileNotFoundError(f"Image not found: {path}")
    pages = []
    with Image.open(path) as image:
        description = image.tag_v2.get(270) if hasattr(image, "tag_v2") else None
        if isinstance(description, bytes):
            description = description.decode("utf-8", errors="replace")
        # ASCII tags may be NUL-terminated and may be returned latin-1 decoded.
        description = repair_mojibake(str(description or "")).rstrip("\x00").strip()
        for index in range(getattr(image, "n_frames", 1)):
            image.seek(index)
            array = np.asarray(image).copy()
            if array.ndim != 2 or not np.issubdtype(array.dtype, np.integer):
                raise ValueError(f"{path.name} page {index + 1} is not a 2-D grayscale integer image")
            pages.append(array)
    metadata = None
    errors = []
    if description and "<" in description:
        try:
            metadata = parse_ome(description)
        except Exception as exc:
            errors.append(f"OME-XML: {exc}")
    if metadata is None:
        for candidate in sidecar_paths(path):
            if candidate.is_file():
                try:
                    metadata = parse_sidecar(candidate)
                    break
                except Exception as exc:
                    errors.append(f"{candidate.name}: {exc}")
    if metadata is None:
        detail = "; ".join(errors) if errors else "no OME-XML or same-name JSON metadata"
        raise ValueError(f"Cannot read metadata for {path.name}: {detail}")
    size_um, bits, channels = metadata
    if len(pages) != len(channels):
        raise ValueError(f"{path.name}: {len(pages)} TIFF pages but {len(channels)} channels")
    shapes = {page.shape for page in pages}
    if len(shapes) != 1:
        raise ValueError(f"{path.name}: channel pages have different dimensions")
    if not (1 <= bits <= 16):
        raise ValueError(f"{path.name}: SignificantBits must be between 1 and 16")
    return {"name": str(sample["name"]), "file": str(sample["file"]), "pages": pages,
            "pixel_size_um": size_um, "bit_depth": bits, "channels": channels,
            "shape": pages[0].shape}


def validate_and_order(samples):
    canonical = samples[0]["channels"]
    by_name = {c["name"].strip().casefold(): c for c in canonical}
    if len(by_name) != len(canonical):
        raise ValueError("Duplicate channel names in first sample")
    ordered = sorted(canonical, key=lambda c: (c["wavelength_nm"], c["name"]))
    for sample in samples:
        sample["channel_map"] = {c["name"].strip().casefold(): (i, c)
                                 for i, c in enumerate(sample["channels"])}
        if len(sample["channel_map"]) != len(sample["channels"]):
            raise ValueError(f"Duplicate channel names in {sample['name']}")
        if set(sample["channel_map"]) != set(by_name):
            raise ValueError(f"Channel names differ between {samples[0]['name']} and {sample['name']}")
        for key, canonical_channel in by_name.items():
            actual = sample["channel_map"][key][1]
            if not math.isclose(actual["wavelength_nm"], canonical_channel["wavelength_nm"],
                                rel_tol=0, abs_tol=1e-6):
                raise ValueError(f"Wavelength mismatch for channel {canonical_channel['name']}")
    return ordered


def pseudocolor(wavelength):
    if wavelength < 490:
        return np.array([0.0, 0.0, 1.0])
    if wavelength <= 560:
        return np.array([0.0, 1.0, 0.0])
    if wavelength < 640:
        return np.array([1.0, 0.0, 1.0])
    return np.array([1.0, 1.0, 1.0])


def nice_scale(width_px, pixel_size_um):
    physical_width = width_px * pixel_size_um
    candidates = []
    for exponent in range(-6, 7):
        for mantissa in (1, 2, 5):
            length = mantissa * (10.0 ** exponent)
            fraction = length / physical_width
            if 0.08 <= fraction <= 0.40:
                candidates.append((abs(fraction - 0.20), length, fraction))
    if not candidates:
        raise ValueError("No 1/2/5 × 10^n scale bar fits 8%–40% of image width")
    _, length, fraction = min(candidates)
    if length >= 1:
        value, unit = length, "µm"
    else:
        value, unit = length * 1000.0, "nm"
    label_value = str(int(round(value))) if math.isclose(value, round(value), abs_tol=1e-8) else f"{value:g}"
    return {"length_um": length, "length_px": length / pixel_size_um,
            "fraction": fraction, "label": f"{label_value} {unit}"}


def write_json(path, value):
    path.write_text(json.dumps(value, ensure_ascii=False, indent=2, allow_nan=False) + "\n",
                    encoding="utf-8")


def text_width_pt(text, fontsize=7):
    """Rendered width of `text` in points for Arial at `fontsize` (SVG uses the same font)."""
    try:
        extents = TextPath((0, 0), str(text), size=fontsize,
                           prop=FontProperties(family="Arial")).get_extents()
        return float(extents.width)
    except Exception:
        return 0.5 * fontsize * len(str(text))


def keep_scale_labels_in_images(fig, labels, margin_pt=1.0):
    """After a first draw, move each scale label so its measured box lies inside its image
    (horizontally clamped to the image edges, vertically above the bar).  A label wider than
    its image is centred; one taller than an extremely flat image is centred on it."""
    fig.canvas.draw()
    dpi = fig.dpi
    renderer = fig.canvas.get_renderer()
    margin = margin_pt / 72 * dpi
    for text, ax in labels:
        image_box = ax.images[0].get_window_extent(renderer)
        box = text.get_window_extent(renderer)
        x_lo, x_hi = image_box.x0 + margin, image_box.x1 - margin
        if box.width <= x_hi - x_lo:
            dx = (x_lo - box.x0) if box.x0 < x_lo else ((x_hi - box.x1) if box.x1 > x_hi else 0.0)
        else:
            dx = (image_box.x0 + image_box.x1) / 2 - (box.x0 + box.x1) / 2
        data_per_px = (ax.get_xlim()[1] - ax.get_xlim()[0]) / image_box.width
        x, y = text.get_position()
        text.set_position((x + dx * data_per_px, y))
        if box.height > image_box.height:
            text.set_position((x + dx * data_per_px, 0.5))
            text.set_va("center")
        elif box.y1 > image_box.y1 - margin:
            text.set_position((x + dx * data_per_px, y - (box.y1 - (image_box.y1 - margin)) / image_box.height))


def failure_artifacts(out, message):
    fig = plt.figure(figsize=(8.3 / 2.54, 6.5 / 2.54))
    fig.text(0.05, 0.9, "Fluorescence figure not generated", fontsize=8, weight="bold")
    fig.text(0.05, 0.78, message[:1000], fontsize=7, wrap=True, va="top")
    fig.savefig(out / "figure.svg")
    fig.savefig(out / "figure.pdf")
    fig.savefig(out / "figure.png", dpi=300)
    plt.close(fig)
    write_json(out / "figure_info.json", {"samples": []})
    write_json(out / "result.json", {"status": "error", "error": message,
               "partial_outputs": ["figure.svg", "figure.pdf", "figure.png", "figure_info.json"]})


def run(input_dir, out):
    config_path = input_dir / "figure.json"
    config = json.loads(config_path.read_text(encoding="utf-8-sig"))
    if float(config.get("width_cm", 0)) not in (8.3, 17.1):
        raise ValueError("figure.json width_cm must be 8.3 or 17.1")
    entries = config.get("samples")
    if not isinstance(entries, list) or not 1 <= len(entries) <= 4:
        raise ValueError("figure.json samples must contain 1–4 entries")
    for entry in entries:
        if not isinstance(entry, dict) or "name" not in entry or "file" not in entry:
            raise ValueError("Each sample needs name and file")
    samples = [read_sample(entry, input_dir) for entry in entries]
    ordered = validate_and_order(samples)
    ranges = {}
    for channel in ordered:
        key = channel["name"].strip().casefold()
        arrays = []
        for sample in samples:
            page_index = sample["channel_map"][key][0]
            arrays.append(sample["pages"][page_index].ravel())
        pooled = np.concatenate(arrays)
        low = float(np.min(pooled))
        high = float(np.max(pooled))
        if high <= low:
            high = low + 1.0
        # Full raw range guarantees low <= pooled median and high >= pooled p99.
        ranges[key] = (low, high)
    nrows = len(samples)
    merge = len(ordered) >= 2
    ncols = len(ordered) + int(merge)
    width_cm = float(config["width_cm"])
    width_in = width_cm / 2.54
    panel_width = width_in * 0.86 / ncols
    heights = [panel_width * s["shape"][0] / s["shape"][1] + 0.22 for s in samples]
    height_in = max(2.0, sum(heights) + 0.45)
    top = 0.94
    # A column title wider than its panel is set vertically; the top margin then grows to fit it.
    title_names = [c["name"] for c in ordered] + (["Merge"] if merge else [])
    widest_title_pt = max(text_width_pt(name) for name in title_names)
    rotate_titles = widest_title_pt + 6.0 > panel_width * 72
    if rotate_titles:
        margin_in = max(0.06 * height_in, (widest_title_pt + 6.0) / 72)
        height_in += margin_in - 0.06 * height_in
        top = 1 - margin_in / height_in
    fig = plt.figure(figsize=(width_in, height_in))
    grid = fig.add_gridspec(nrows, ncols, left=0.10, right=0.995, bottom=0.03,
                            top=top, wspace=0.06, hspace=0.28,
                            height_ratios=[s["shape"][0] / s["shape"][1] for s in samples])
    info = {"samples": []}
    scale_records = []
    scale_labels = []
    for i, sample in enumerate(samples, start=1):
        info_channels = []
        normalized = []
        for k, channel in enumerate(ordered, start=1):
            key = channel["name"].strip().casefold()
            page_index = sample["channel_map"][key][0]
            raw = sample["pages"][page_index]
            low, high = ranges[key]
            norm_image = np.clip((raw.astype(float) - low) / (high - low), 0, 1)
            normalized.append(norm_image)
            ax = fig.add_subplot(grid[i - 1, k - 1])
            ax.imshow(raw, cmap="gray", vmin=low, vmax=high, interpolation="nearest",
                      resample=False, aspect="equal", gid=f"img-{i}-{k}")
            ax.set_xticks([])
            ax.set_yticks([])
            if i == 1:
                title_kwargs = {"rotation": 90, "va": "bottom"} if rotate_titles else {}
                ax.set_title(channel["name"], fontsize=7, pad=3, **title_kwargs)
                ax.title.set_gid(f"chlabel-{k}")
            info_channels.append({"name": channel["name"], "display_min": low,
                                  "display_max": high})
            if k == 1:
                ax.text(-0.09, 0.5, sample["name"], transform=ax.transAxes,
                        rotation=90, ha="center", va="center", fontsize=7,
                        gid=f"name-{i}")
                scale = nice_scale(raw.shape[1], sample["pixel_size_um"])
                h, w = raw.shape
                x0 = 0.06 * (w - 1)
                # x in data pixels, y relative to the axes box (which equals the drawn image).
                bar_transform = mtransforms.blended_transform_factory(ax.transData, ax.transAxes)
                ax.plot([x0, x0 + scale["length_px"]], [0.06, 0.06], color="white",
                        lw=2.2, solid_capstyle="butt", transform=bar_transform, gid=f"scalebar-{i}")
                label = ax.text(x0 + scale["length_px"] / 2, 0.10, scale["label"], color="white",
                                fontsize=7, ha="center", va="bottom", transform=bar_transform,
                                gid=f"scalelabel-{i}")
                scale_labels.append((label, ax))
                scale_records.append({"sample": sample["name"], **scale})
        if merge:
            rgb = np.zeros((*sample["shape"], 3), dtype=float)
            for channel, values in zip(ordered, normalized):
                rgb += values[..., None] * pseudocolor(channel["wavelength_nm"])
            rgb = np.clip(rgb, 0, 1)
            ax = fig.add_subplot(grid[i - 1, ncols - 1])
            ax.imshow(rgb, interpolation="nearest", resample=False, aspect="equal", gid=f"merge-{i}")
            ax.set_xticks([])
            ax.set_yticks([])
            if i == 1:
                ax.set_title("Merge", fontsize=7, pad=3, **title_kwargs)
                ax.title.set_gid("chlabel-merge")
        info["samples"].append({"name": sample["name"], "pixel_size_um": sample["pixel_size_um"],
                                "bit_depth": sample["bit_depth"], "channels": info_channels})
    # SVG/PDF otherwise rasterize embedded images at the figure's default dpi,
    # which can violate the required min(source width, 300-dpi panel width).
    keep_scale_labels_in_images(fig, scale_labels)
    fig.savefig(out / "figure.svg", dpi=300)
    fig.savefig(out / "figure.pdf", dpi=300)
    fig.savefig(out / "figure.png", dpi=300)
    plt.close(fig)
    write_json(out / "figure_info.json", info)
    write_json(out / "result.json", {"status": "success", "figure_info": "figure_info.json",
               "outputs": ["figure.svg", "figure.pdf", "figure.png"],
               "png_dpi": 300, "scale_bars": scale_records, "warnings": []})
    return 0


def main(argv):
    if len(argv) != 3:
        print("Usage: python make_figure.py <input_dir> <output_dir>", file=sys.stderr)
        return 2
    out = Path(argv[2])
    out.mkdir(parents=True, exist_ok=True)
    try:
        return run(Path(argv[1]), out)
    except Exception as exc:
        try:
            failure_artifacts(out, str(exc))
        except Exception as nested:
            print(f"Primary error: {exc}; failure reporting error: {nested}", file=sys.stderr)
        print(f"ERROR: {exc}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    raise SystemExit(main(sys.argv))
