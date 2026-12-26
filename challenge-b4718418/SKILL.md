---
name: fluorescence-panel-scalebars
description: Build publication panels from multipage 16-bit grayscale TIFFs with OME-XML or sidecar metadata, wavelength-sorted channels, shared raw-intensity display ranges, pseudocolor merges, physical scale bars, and required metadata outputs.
---

# Fluorescence microscopy panels and scale bars

Use for `figure.json` plus 1–4 multipage grayscale integer TIFF samples. The script uses Pillow page seeking and does not require tifffile or scikit-image.

## Run

```bash
python -X utf8 make_figure.py <input_dir> <output_dir>
```

Successful outputs are `figure.svg`, `figure.pdf`, `figure.png` (300 dpi), `figure_info.json`, and an honest `result.json`. Failures return nonzero and retain error artifacts; no microscopy content is synthesized.

## Input resolution

1. Read `width_cm` (8.3 or 17.1) and `samples` in array order. Each sample requires `name` and `file`; rows follow this order.
2. Use `PIL.Image` and `seek(i)` to copy every page as an unmodified 2-D integer array. All channels in one sample must have the same shape. Never crop, rotate, flip, stretch, denoise, segment, or redraw structures.
3. Prefer valid OME-XML from TIFF tag 270. Strip a trailing NUL and repair a latin-1 mis-decode of UTF-8 bytes (e.g. `Âµm` → `µm`) before parsing. Parse `Pixels` without assuming an XML namespace prefix. Read `PhysicalSizeX`, `PhysicalSizeXUnit` (default µm), `SignificantBits` (default 16), and channel `Name`/`EmissionWavelength`. If OME metadata is unavailable, try same-name JSON (including the `.ome.tif` stem); all JSON keys are case-insensitive.
4. Convert nm to µm by division by 1000; accept µm, μm, and um in input. Output labels only use µm or nm. Page count must equal channel count.

## Channels and intensity mapping

1. Match pages by case-insensitive stripped **channel name**, never by assuming identical page order. Require the same channel set and wavelengths in every sample. Sort columns by emission wavelength ascending, then sample rows in configuration order.
2. For each channel, pool raw pixels from all samples. Use the same linear raw `[min, max]` for every sample; this guarantees `display_min <= pooled median` and `display_max >= pooled 99th percentile`. For a constant pooled channel use `[value, value+1]`. Record these raw-scale limits in `figure_info.json` in plotted column order.
3. Draw each single channel exactly once with `imshow(raw, cmap='gray', vmin=display_min, vmax=display_max, interpolation='nearest', resample=False, aspect='equal', gid='img-i-k')`. Export SVG and PDF at 300 dpi as well as PNG: Matplotlib rasterizes their embedded images at the save dpi, so the default 100 dpi can violate the embedded-resolution contract.
4. For two or more channels, normalize each channel with its shared limits, multiply by its wavelength color, **add**, then clip RGB to [0,1]: <490 nm blue, 490–560 nm green, >560 and <640 nm magenta, ≥640 nm white. Use one `imshow` with `merge-i`; single-channel cases have no Merge column.

## Layout and scale bars

- Preserve each full field and original aspect ratio. Use editable text (`svg.fonttype=none`), Arial, and 7 pt labels. Titles are `chlabel-k` and `chlabel-merge`; row labels are `name-i`. When a column title is wider than its panel (e.g. 4 channels at 8.3 cm), all titles are rotated 90° and the top margin grows to keep them on the canvas.
- On each sample's first channel, choose a 1/2/5 × 10^n physical length closest to 20% of that image width while remaining within 8%–40%. Convert to pixels as `length_um/pixel_size_um` independently per sample.
- Draw a white butt-cap line (`scalebar-i`) at 6% of the panel height and its value (`scalelabel-i`) just above it, both relative to the panel; after a first draw the label is shifted horizontally so its measured box stays inside that image and never touches the rotated row label. Butt caps avoid adding unrecorded length. Do not approximate pixel size from another sample.

## Output verification

`figure_info.json` has exactly a top-level `samples` list; each entry contains `name`, `pixel_size_um`, `bit_depth`, and `channels` with `name`, `display_min`, `display_max`. Check row/channel order, shared ranges, all required GIDs, and PNG resolution. `result.json` additionally records actual scale-bar lengths and output status.

## Boundaries

RGB images, inconsistent channel sets, missing/ambiguous metadata, unequal within-sample channel shapes, unsupported physical units, and impossible scale-bar ranges are reported as errors. No count, diagnosis, or segmentation is performed.
