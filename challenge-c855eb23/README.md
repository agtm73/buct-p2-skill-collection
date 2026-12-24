# S02 battery cycling Skill

Self-contained offline entry: `plot_cycles.py`.

```bash
python -X utf8 plot_cycles.py input.csv request.json output
```

## Input

A UTF-8/UTF-8-BOM CSV and the exact JSON request fields documented in `SKILL.md`. Column order is arbitrary. The implementation supports common cycle/step aliases, English and Chinese step labels, current-sign fallback, V/mV, Ah/mAh, single per-step-reset capacity, and separate cumulative charge/discharge capacity columns.

## Output

- `figure.svg`: required editable-vector plot and GIDs.
- `figure.png`: preview (not required by the task).
- `metrics.json`: computed half-cycle capacities, retention, and CE for every valid cycle.
- `result.json`: `status`, plotted GIDs, missing requested cycles, and warnings; on failure, `status=error` and the actual exception message.

The SVG canvas uses the requested width. Only valid measured values contribute to curves and metrics. Path simplification is disabled so every valid metric cycle retains its SVG vertex and marker. The cycle legend is below the axes to avoid curve collisions. No external service or configuration-supplied “expected result” is used.

## Install and verify

Python 3.9+ with NumPy and Matplotlib is sufficient; pandas and SciPy are not required.

```bash
python -m pip install -r requirements.txt
python -X utf8 ../work/test_skill.py   # repository checkout only; synthetic tests
```

The test scripts are outside the submission package. The official public case passed the independent 100-cycle numeric/SVG regression in `../work/test_public_case.py`; seven additional official-schema synthetic variants passed `../work/test_hidden_variants.py`, including 500-cycle point counts and narrow-figure label placement.
