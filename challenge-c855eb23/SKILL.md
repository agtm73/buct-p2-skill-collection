---
name: battery-cycle-plotting
description: Process battery CSV test records and a JSON request to plot semantically correct charge/discharge curves, capacity retention, and Coulombic efficiency with required SVG element IDs.
---

# Battery charge/discharge and cycling plots

Use this Skill for UTF-8 comma-separated battery long tables plus the request schema defined below. The executable is authoritative and runs offline.

## Run

```bash
python -X utf8 plot_cycles.py <data.csv> <request.json> <output_dir>
```

The script creates the output directory, writes `figure.svg`, a `figure.png` preview, measured `metrics.json`, and `result.json`. A failed run returns nonzero, writes an honest error `result.json`, and retains an error SVG rather than inventing data.

## Required request fields

- `active_mass`, `active_mass_unit` (`mg` or `g`).
- `cycles`: cycle numbers requested for half-cycle curves. Absent cycles are omitted, including their labels.
- `retention_base_cycle`; `retention_of` is `charge` or `discharge`.
- `coulombic_efficiency`: exactly `discharge/charge` or `charge/discharge`.
- `width_cm`: 8.3 or 17.1.

## Processing rules

1. **Resolve columns by meaning, not position.** Recognize common English/Chinese cycle, step, voltage, current, and capacity variants. Read units from `()`, `[]`, or `/` suffixes. Voltage converts mV to V; capacity converts Ah to mAh. Unsupported or absent units are errors.
2. **Classify each row.** `CC_Chg` and `CV_Chg` are charge, `CC_DChg` is discharge, and Rest/静置 is excluded. Explicit discharge terms take precedence because “discharge” contains “charge”. If no step column exists, positive current is charge, negative current discharge, and zero rest. Unknown rows are not guessed into a phase.
3. **Respect capacity recording mode.** With separate charge/discharge capacity columns, use the phase-specific cumulative column, reset by cycle, and include only rows classified into that phase: cumulative values carried through rests or the opposite phase are not curve points. With one per-step-reset capacity column, detect step changes and add the preceding same-phase endpoint as an offset. Concatenate CC+CV charge into one zero-based continuous half-cycle; remove rests. Never interpolate a missing half-cycle.
4. **Convert specific capacity once.** `mass_g = active_mass` for g or `active_mass/1000` for mg; `specific_capacity = capacity_mAh/mass_g`, hence mAh g⁻¹. Drop only rows with nonfinite voltage/capacity from that curve.
5. **Calculate metrics from every available cycle, not only displayed cycles.** Half-cycle capacity is the maximum valid accumulated mAh. Retention is `100*Q_selected(cycle)/Q_selected(base)` only when both exist and the base is nonzero. CE is `100*Q_numerator/Q_denominator` using the requested definition only when both half-cycles exist and the denominator is nonzero. Otherwise the JSON value is null and the point is omitted.
6. **Plot editable SVG text without dropping observations.** Arial, 6 pt body text, linear axes, `svg.fonttype=none`, and units on both panels. Use the custom Arial mathtext font set for `mAh g⁻¹`; do not emit a DejaVu Sans superscript or a missing U+207B glyph. Reserve enough right margin for the complete Coulombic-efficiency label. Set `path.simplify=False` so collinear retention/CE values retain one SVG path vertex per measured cycle as well as one marker. Put the cycle legend below the axes, with at most five columns, so `cyclabel-<n>` text and its color handle cannot cross curves. Charge/discharge curves use `chg-<n>`/`dchg-<n>` and legend text `cyclabel-<n>`. Retention and CE lines use `retention` and `ce`. Do not leave IDs for absent requested cycles.

## Checks before delivery

- Compare a CC+CV endpoint with the raw sum of step capacities and verify its specific-capacity scaling.
- Verify a cycle with only one half-cycle has no CE point and no retention point if that is the selected phase.
- Confirm reversed CE configuration reverses numerator and denominator.
- Inspect `metrics.json` against the plotted IDs and confirm `result.json.status` is `success`.
- Count retention/CE path vertices and markers independently; both counts must equal the number of valid cycles, including linear or constant metric series.
- Check every cycle label and legend handle against curve intersections and every pair of cycle labels for overlap at both 8.3 and 17.1 cm.

## Boundaries

Private binary cycler formats, non-CSV delimiters, ambiguous numeric step codes, unsupported units, and cycles with noninteger identifiers are not silently repaired. No capacity, retention, or efficiency values are fabricated to fill gaps.
