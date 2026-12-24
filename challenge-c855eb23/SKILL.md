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

The script creates the output directory, writes `figure.svg`, a `figure.png` preview, measured `metrics.json`, and `result.json`. A failed run returns nonzero, writes an honest error `result.json`, and retains an error SVG rather than inventing data. The shipped `example/figure.svg` and `example/metrics.json` were produced by this script on the public `example.csv`/`example_request.json`.

## Required request fields

- `active_mass`, `active_mass_unit` (`mg` or `g`).
- `cycles`: cycle numbers requested for half-cycle curves. Absent cycles are omitted, including their labels.
- `retention_base_cycle`; `retention_of` is `charge` or `discharge`.
- `coulombic_efficiency`: exactly `discharge/charge` or `charge/discharge`.
- `width_cm`: 8.3 or 17.1.

## Processing rules

1. **Resolve columns by meaning, not position.** The field separator is the comma of the header line; a header with no comma but semicolons or tabs (EC-Lab text exports) is split by that character, so a one-column pseudo-header never hides the keywords. Header keywords name the cycle, step, voltage, current, and capacity columns first, including EC-Lab's `Ewe/mV` (voltage), `I/mA` or `I/A` (current), and `Capacity/mA.h`/`mA·h`/`A.h` (capacity unit, dot spelled as a plain `a.h`→`ah`). Any role the header does not identify is inferred from column content: the cycle counter is an integer column that never decreases with at least two distinct values and few distinct values overall (a constant column such as a fixed temperature is never the cycle counter unless it is the only integer candidate, i.e. a one-cycle file); the step column is a short categorical column; a capacity column rises from zero and resets to zero, never creeping down — when the reset rows are blank, a drop counts as a reset only if it coincides with a step change and the column never decreases inside a step; current is piecewise constant and zero on rest rows; voltage is a remaining column in the plausible potential range whose values rise through charge steps and fall through discharge steps, so an unclaimed current column, running counters and time stamps are never mistaken for it. When two capacity columns are found, their phase votes must point to opposite phases (the one rising during charge steps or under positive current is the charge column); otherwise the run fails. Read units from `()`, `[]`, or `/` suffixes; a header without a unit is scaled from magnitude (a few volts versus thousands of millivolts; specific capacity above 20 mAh g⁻¹). Voltage converts mV to V; capacity converts Ah to mAh. If a role still cannot be resolved, the run fails with `Missing required CSV columns` rather than plotting a guessed column.
2. **Classify each row.** `CC_Chg` and `CV_Chg` are charge, `CC_DChg` is discharge, and Rest/静置 is excluded. Explicit discharge terms take precedence because “discharge” contains “charge”. A step label without any of these keywords (for example a numeric step code) is not guessed and the current sign does not stand in for it: the run fails naming the unreadable labels. If no step column exists, positive current is charge, negative current discharge, and zero rest; the current column must contain both signs, otherwise the run fails instead of treating every row as charge. Unknown rows are not guessed into a phase. Within one cycle group a step may restart from zero only once; a second zero-based restart of the same step means the cycle column does not partition the data and the run fails rather than summing the restarts.
3. **Respect capacity recording mode.** With separate charge/discharge capacity columns, use the phase-specific cumulative column, reset by cycle, and include only rows classified into that phase: cumulative values carried through rests or the opposite phase are not curve points. With one per-step-reset capacity column, detect step changes and add the preceding same-phase endpoint as an offset. Concatenate CC+CV charge into one zero-based continuous half-cycle; remove rests. Never interpolate a missing half-cycle.
4. **Convert specific capacity once.** `mass_g = active_mass` for g or `active_mass/1000` for mg; `specific_capacity = capacity_mAh/mass_g`, hence mAh g⁻¹. Drop only rows with nonfinite voltage/capacity from that curve.
5. **Calculate metrics from every available cycle, not only displayed cycles.** Half-cycle capacity is the maximum valid accumulated mAh. Retention is `100*Q_selected(cycle)/Q_selected(base)` only when both exist and the base is nonzero. CE is `100*Q_numerator/Q_denominator` using the requested definition only when both half-cycles exist and the denominator is nonzero. Otherwise the JSON value is null and the point is omitted.
6. **Plot editable SVG text without dropping observations.** Arial, 6 pt body text, linear axes, `svg.fonttype=none`, and units on both panels. Write `mAh g⁻¹` as one plain Unicode `<text>`, never through MathText: MathText is split into one `<tspan>` per glyph whose `font-family` is the font Matplotlib actually resolved, which is DejaVu Sans on a machine without Arial, whereas plain `<text>` keeps the requested `Arial` family in the SVG whatever fonts are installed. Reserve enough right margin for the complete Coulombic-efficiency label. Set `path.simplify=False` so collinear retention/CE values retain one SVG path vertex per measured cycle as well as one marker. Put the cycle legend below the axes, with at most five columns, so `cyclabel-<n>` text and its color handle cannot cross curves. Charge/discharge curves use `chg-<n>`/`dchg-<n>` and legend text `cyclabel-<n>`. Retention and CE lines use `retention` and `ce`. Do not leave IDs for absent requested cycles.

## Checks before delivery

- Compare a CC+CV endpoint with the raw sum of step capacities and verify its specific-capacity scaling.
- Verify a cycle with only one half-cycle has no CE point and no retention point if that is the selected phase.
- Confirm reversed CE configuration reverses numerator and denominator.
- Inspect `metrics.json` against the plotted IDs and confirm `result.json.status` is `success`.
- Count retention/CE path vertices and markers independently; both counts must equal the number of valid cycles, including linear or constant metric series.
- Check every cycle label and legend handle against curve intersections and every pair of cycle labels for overlap at both 8.3 and 17.1 cm.

## Boundaries

Private binary cycler formats, field separators other than comma/semicolon/tab, unsupported units, and cycles with noninteger identifiers are not silently repaired. Ambiguous inputs fail explicitly instead of being plotted by guess: numeric or otherwise unreadable step labels, a current column without both signs when no step column exists, two capacity columns whose phase votes agree, a constant cycle column that lets one step restart from zero inside a single cycle, and a voltage role that no remaining column satisfies. Content inference assumes the usual recording conventions (capacity counted from zero, current zero at rest, voltage rising on charge and falling on discharge); a file whose headers are unrecognized and whose columns do not follow these conventions fails explicitly. No capacity, retention, or efficiency values are fabricated to fill gaps, and a blank capacity row is dropped rather than replaced by zero.
