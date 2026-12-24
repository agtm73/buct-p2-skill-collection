---
name: biological-replicate-errorbar-plotting
description: Aggregate technical replicates to independent biological units, apply paired completeness rules, compute linear or log-scale centers and SD/SEM/95% CI error bars, and generate consistent SVG/PNG plots and English captions.
---

# Biological sample counts and error bars

Use for a raw long CSV and the exact `design.json` schema in the task. The design determines all statistical choices; do not substitute another summary or add significance tests.

## Run

```bash
python -X utf8 make_plot.py <raw.csv> <design.json> <output_dir>
```

Successful outputs are `figure.svg`, `figure.png` (600 dpi), `caption.txt`, measured `summary.json`, and `result.json`. Failures return nonzero and retain honest error artifacts.

## Data and independent units

1. Resolve `columns.group`, `unit`, `technical`, and `value`; `technical=null` means one measurement per group/unit. Read UTF-8-BOM, strip group names, coerce scientific notation and missing values numerically, and exclude groups not in the fixed `groups` list.
2. A biological unit, not a well, contributes one point and one to n. Empty/`NA`/`nan` unit identifiers and missing/invalid measurements do not contribute. When technical replicates exist, average all available valid measurements **within each group/unit first**, including designs with unequal numbers of valid technical replicates across units. Duplicate group/unit rows with `technical=null` are ambiguous and produce an error rather than being silently counted twice.
3. For unpaired designs, unit identifiers need only be unique within a group. For paired designs, identifiers span conditions: after unit-level aggregation, intersect units across every target group and remove incomplete units from **all** groups. Draw one `pair-<unit>` line per complete unit using the same deterministic horizontal offset in every condition. Assign evenly spaced offsets within each group (shared across conditions when paired), rather than random jitter, so distinct biological points do not collapse onto one another.

## Analysis scale and errors

- `scale=linear`: unit values are arithmetic means of technical replicates. Group center is the arithmetic mean of unit values. SD uses sample standard deviation (`ddof=1`), SEM is SD/√n, and CI95 is `t(0.975,n-1)*SEM`. Error endpoints are center ± the chosen half-width.
- `scale=log`: reject nonpositive measurements from the log analysis with a warning; take `log10` of each original measurement first. Average technical replicates and calculate group center/error on that log scale. Back-transform each unit and the center/error endpoints by `10**x`; the center is therefore the geometric mean and the error bar may be asymmetric in original units. Use a logarithmic y-axis.
- For n=1, center/n are valid but sample-error half-width is null and no fictitious error bar is drawn. CI95 uses an internal incomplete-beta Student-t CDF and bisection; SciPy is not required.

## Figure and caption contract

- Use configured group order and `y_label`, requested width, height 7.2 cm (at most 8 cm for long group labels), Arial 7 pt, linear x positions, and `svg.fonttype=none`. Long labels use anchored vertical rotation and a larger bottom margin rather than truncation; n labels sit above any automatic y-axis scale/offset annotation. For log axes, use plain `LogFormatter` for major/minor ticks rather than scientific MathText, whose automatically reduced exponents violate the 6–8 pt rule. Set y-limits from all unit points and both error endpoints so nothing is clipped.
- Each biological unit has its own `pts-...` marker, each center a `mean-...` marker, and each defined error line/cap an `err-...` ID. Pair lines appear only for `paired=true`. Mark each group with `n = <integer>`.
- `caption.txt` must state arithmetic or geometric mean, exactly one of SD/SEM/95% CI, that points/n represent independent biological samples using `unit_name`, and per-group n. If technical replicates exist, describe their aggregation. For log scale, state log10 analysis and back-transformation. For paired data, state the meaning of connecting lines and complete-case exclusion.

## Audit and boundaries

Use `summary.json` to audit n, unit IDs, centers, analysis-scale errors, endpoints, point coordinates, and values. The script does not infer pairing from repeated labels in an unpaired design, impute missing conditions, log-transform nonpositive values, calculate p-values, or select error types autonomously.
