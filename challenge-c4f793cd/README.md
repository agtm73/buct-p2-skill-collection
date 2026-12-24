# S04 biological replicate statistics Skill

Offline entry: `make_plot.py`.

```bash
python -X utf8 make_plot.py raw.csv design.json output_directory
```

`design.json` must contain `columns`, `groups`, `paired`, `error_bar`, `scale`, `y_label`, `unit_name`, and `width_cm`. Detailed aggregation, pairing, linear/log, and error-bar rules are in `SKILL.md`.

## Outputs

- `figure.svg`: editable-text vector figure with `pts`, `mean`, `err`, and conditional `pair` GIDs.
- `figure.png`: 600 dpi raster figure.
- `caption.txt`: English caption consistent with the actual design and n.
- `summary.json`: computed biological-unit values, n, centers, errors, and endpoints.
- `result.json`: success/error status and actual exclusions/warnings.

Only the Python standard library, NumPy, and Matplotlib are required. The internal Student-t calculation supports CI95 without SciPy/pandas. No external service, p-value test, or imputation is used.

```bash
python -m pip install -r requirements.txt
python -X utf8 ../work/test_skill.py   # repository checkout only; synthetic tests
```

Test inputs and generated images are outside the text-only submission package. Public Wenyuan examples were not downloaded or claimed as tested.
