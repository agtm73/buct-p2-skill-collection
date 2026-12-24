# S03 fluorescence panel Skill

Offline entry: `make_figure.py`.

```bash
python -X utf8 make_figure.py input_directory output_directory
```

The input directory must contain `figure.json` and all configured TIFF files. Metadata may be embedded OME-XML or same-name JSON. See `SKILL.md` for the precise mapping, display, wavelength, layout, and scale-bar rules.

## Outputs

- `figure.svg`: editable text plus embedded original-resolution raster microscopy.
- `figure.pdf`: vector layout with raster microscopy.
- `figure.png`: 300 dpi full panel.
- `figure_info.json`: exact sample/pixel-size/bit-depth/display-range structure.
- `result.json`: success/error status and actual scale-bar calculations.

Only NumPy, Matplotlib, and Pillow are used. TIFF pages are read with `PIL.Image.seek`; tifffile and scikit-image are not required. No network or generative imaging is used.

```bash
python -m pip install -r requirements.txt
python -X utf8 ../work/test_skill.py   # repository checkout only; synthetic tests
```

The generated test TIFFs and result images stay under `work/`, outside this text-only package. Public Wenyuan examples were not downloaded or claimed as tested.
