---
title: Rule Engine — timeseries-qc
description: How the timeseries-qc rule engine works — five built-in rules (NullRule, FlatlineRule, DeltaRule, RangeRule, OutlierRule with zscore/mad/iqr), custom rules, rule ordering, and severity levels.
og_title: Rule Engine — timeseries-qc
og_description: How the timeseries-qc rule engine works — five built-in rules, custom rules, rule ordering, and severity levels.
---

# Rule Engine

!!! abstract "TL;DR"
    Rules evaluate each tag's values and flag rows as `sus` or `bad`. Five built-ins cover nulls, flatlines, deltas, ranges, and outliers; opt-in `GapRule` flags missing timestamps (absent rows); use `CustomRule` for anything else. Worst level wins when multiple rules fire.

The rule engine is the core of `timeseries-qc`. Rules define what constitutes bad or suspect data.

## How do rules work?

Each rule evaluates a pandas Series of values and returns a boolean Series of flagged rows. Rules are applied **per tag** in order. When multiple rules fire for the same row, the worst quality level wins: **bad > sus > good**.

## What built-in rules are available?

`timeseries-qc` ships five value rules — `NullRule`, `FlatlineRule`, `DeltaRule`, `RangeRule`, and `OutlierRule` — plus `GapRule` for missing timestamps (absent rows).

### NullRule

Flags rows where the value is `NaN`, `None`, or `pd.NA`.

- Default level: `bad`
- Configuration: `{check: null, level: bad}`

!!! warning "NullRule does not detect absent rows"
    `NullRule` can only flag rows that **exist**. Historians and SCADA systems usually report an outage by returning **fewer rows**, not NaN rows. A tag that stops reporting therefore looks 100% good to `NullRule`. Use [`GapRule`](#gaprule-missing-timestamps) (or `tsqc.check(..., expected_interval=..., window_start=..., window_end=...)`) to detect missing timestamps.

### FlatlineRule

Flags rows where the value has not changed by more than `min_delta` within the preceding `window` time window.

An optional `min_duration` filter suppresses flags for flat runs that are shorter
than the given duration — useful when short-lived flat periods are normal
(e.g. pump starts, cloud edges).

- Default level: `sus`
- Parameters:
  - `window` (required) — pandas offset alias, e.g. `"1h"`, `"30min"`
  - `min_delta` (optional, default `0.0`) — minimum required change to NOT be flagged
  - `min_duration` (optional) — pandas offset string; minimum time a continuous flat run must last before rows are flagged. `None` = no filter
- Configuration:
  ```yaml
  - check: flatline
    window: 1h
    min_delta: 0.001
    level: sus
  ```
  With min_duration:
  ```yaml
  - check: flatline
    window: 5min
    min_delta: 0.001
    min_duration: 30min
    level: sus
  ```

**DST behaviour:** The `window` parameter is measured in **elapsed UTC time** (not wall-clock time). Timestamps are normalised to UTC internally before rule evaluation, so `FlatlineRule(window="1h")` means one elapsed UTC hour. During DST transitions:
- **Spring-forward:** One local wall-clock hour of flat data will span less UTC time (a shorter window), so the rule may flag fewer points than expected.
- **Fall-back:** Ambiguous timestamps are dropped (set to `NaT` and flagged as `bad`), so the rule never evaluates on duplicate local-time rows.

### DeltaRule

Flags rows based on the absolute change from the previous reading. Two
independent thresholds are supported:

- **`max_delta`** — flags when the change is **too large** (sensor spike / step change)
- **`min_delta`** — flags when the change is **too small** (stuck / frozen sensor)

At least one of `min_delta` or `max_delta` must be provided.

- Default level: `sus`
- Parameters:
  - `min_delta` (optional) — minimum required absolute change; changes below this are flagged
  - `max_delta` (optional) — maximum allowed absolute change; changes above this are flagged
- Configuration (only max):
  ```yaml
  - check: delta
    max_delta: 100.0
    level: sus
  ```
  Only min (stuck sensor):
  ```yaml
  - check: delta
    min_delta: 0.5
    level: sus
  ```
  Both bounds:
  ```yaml
  - check: delta
    min_delta: 0.5
    max_delta: 100.0
    level: sus
  ```

### RangeRule

Flags rows where the value is outside `[min, max]`.

- Default level: `bad`
- Parameters: `min` (lower bound, optional), `max` (upper bound, optional)
- Configuration: `{check: range, min: 0, max: 100, level: bad}`

### OutlierRule

Flags rows that are statistical outliers using one of three configurable methods.
Supports both **global** (full-series) and **rolling** (time-windowed) computation.

!!! info "Which method should I use?"
    - **`zscore`** — Classic approach. Best when your data is roughly normally distributed without extreme outliers in the baseline.
    - **`mad`** — Robust variant using Median Absolute Deviation. Less sensitive to extreme values in the baseline statistics. Good for sensor data with occasional spikes.
    - **`iqr`** — Distribution-free. Works well with skewed data. Tukey's fences (k=1.5) is a standard choice.

- Default level: `sus`
- Parameters:
  - `method` (required) — One of `zscore`, `mad`, `iqr`
  - `threshold` (optional, default `3.0` for zscore/mad, `1.5` for iqr) — Sensitivity
  - `window` (optional) — pandas offset alias for rolling mode, e.g. `"24h"`, `"7d"`. Omit or set to `null` for global mode.
  - `min_periods` (optional, default `10`) — Minimum non-NaN observations needed
- Global mode (full-series):
  ```yaml
  - check: outlier
    method: zscore
    threshold: 3.0
    level: sus
  ```
- Rolling mode (time-windowed):
  ```yaml
  - check: outlier
    method: iqr
    threshold: 2.0
    window: 24h
    level: bad
  ```

### GapRule (missing timestamps)

*New in 0.6.0.* Detects **absent rows**: expected timestamps that the data source never returned. Default level: `bad`. Opt-in — it is never part of the default rule set.

Every other rule maps a value Series to a same-index boolean mask, so it can only flag rows that exist. `GapRule` instead runs in an **align-to-expected-grid** stage inside `tsqc.check()`:

1. For each tag, the expected sampling interval is taken from `expected_interval`, or inferred as the median step between distinct timestamps (falling back to `default_interval`, `1min`, when a tag has fewer than 3 samples).
2. Any step longer than `gap_factor × interval` (default 1.5) is a gap. With `window_start` / `window_end`, gaps **before the first** and **after the last** sample are also found — the classic "tag stopped reporting" outage is a trailing gap.
3. One placeholder row is inserted per missing expected timestamp: `value` NaN, tag filled in, quality = rule level, reason `missing timestamp`, and a boolean `missing_timestamp` column set to `True`.
4. Real rows are **never** changed, dropped, or re-scored. Value rules (null, flatline, delta, …) only ever see real rows.

| Parameter | Default | Meaning |
|---|---|---|
| `expected_interval` | `None` (infer) | Sampling interval, e.g. `"1min"`; `None` / `"infer"` = per-tag median step |
| `gap_factor` | `1.5` | A step `> gap_factor × interval` is a gap (must be > 1) |
| `window_start` | `None` | Start of the queried window — enables leading-gap detection |
| `window_end` | `None` | End of the queried window — enables trailing-gap detection |
| `tail_grace` | `0` | Ingestion-latency allowance: nothing after `min(window_end, now) − tail_grace` is flagged |
| `now` | wall clock | Override "current time" (deterministic tests / replays) |
| `default_interval` | `"1min"` | Interval used when it cannot be inferred |
| `level` | `"bad"` | `"bad"` or `"sus"` |

```python
import tsqc

result = tsqc.check(
    df,
    assume_tz="America/Chicago",
    expected_interval="1min",           # or "infer"
    window_start="2026-03-01 00:00",    # naive bounds use the data's timezone
    window_end="2026-03-02 15:00",
    tail_grace="2h",                    # tolerate normal ingestion latency
    expected_tags=["TAG-A", "TAG-B"],   # a listed tag with ZERO rows is flagged too
)
result.summary()[["tag_name", "expected_rows", "n_missing_ts", "pct_missing_ts", "last_ts"]]
```

Passing any of `expected_interval`, `gap_factor`, `tail_grace`, `window_start`, `window_end` or `expected_tags` to `check()` enables gap detection for every tag. A `GapRule` in `rules=` or YAML (`check: gap`) enables it only for the tags it applies to. Its own settings take precedence over the `check()` arguments, which fill in whatever the rule leaves unset.

**How expected timestamps are placed.** All arithmetic is done in UTC, so DST transitions and timezone-rule changes never create or hide gaps.

- **Interior gap** between samples `t0` and `t1`: `round((t1 − t0) / interval) − 1` rows at `t0 + k × interval`. The grid is anchored on the real data, so off-grid samples (e.g. `hh:mm:30`) and small jitter never create false gaps.
- **Leading gap**: rows at `first − k × interval` that are `≥ window_start`.
- **Trailing gap**: rows at `last + k × interval` up to `min(window_end, now) − tail_grace`.
- **Zero rows** (via `expected_tags`, or an empty single-tag frame): the whole grid `window_start + k × interval` up to the cut-off. Needs both window bounds.
- If `window_start` is later than the cut-off (the window is still in the future), nothing is checked and no error is raised.

**Warnings.** `check()` warns when a tag returned less than 50% of its expected rows, and when an expected tag has zero rows but no window is given to flag it against.

**Interaction with other rules.**

- `FlatlineRule` and `OutlierRule` rolling windows only see real rows. A gap at least as long as the flatline `window` breaks a flat run; a shorter gap is bridged by the window, and its time counts toward `min_duration`.
- In `issue_summary()` and `plot()`, a missing-timestamp segment always **separates** the runs on either side, so flat runs are never silently joined across an outage.
- `DeltaRule` compares the samples on either side of a gap (unchanged behaviour).
- `check_timestamps()` ignores inserted rows, so it still reports the raw gap.

**Caveats.**

- Gap detection assumes **regularly sampled** data. Exception-based or compressed historian data (values are only stored on change) has naturally irregular steps; query it as interpolated/sampled data first (e.g. PI `interpolated`), or set a large `gap_factor`.
- For naive local timestamps across a DST fall-back, rows in the repeated hour become NaT and are flagged `bad` (existing behaviour); that hour is *not* additionally reported as missing.

## How does rule ordering work?

Rules run in definition order. Each row starts as `good`; later rules can escalate quality to `sus` or `bad`, and triggered rule names are appended to `quality_reasons`.

1. Start with quality = "good"
2. For each rule, if the rule fires:
   - If rule level is "bad" → quality = "bad"
   - If rule level is "sus" and quality is "good" → quality = "sus"
3. The triggered rule names are appended to `quality_reasons`

## What are severity levels?

`bad` means exclude from analysis; `sus` means investigate. There is no separate "warning" level beyond these two non-good classifications.

- **bad** — data should be excluded from analysis
- **sus** — data may be unreliable and warrants investigation

## How do I create custom rules?

Use `CustomRule` with a function that takes a Series and returns a boolean mask of flagged rows.

```python
from tsqc import CustomRule

def check_negative(series):
    return series < 0

rule = CustomRule(fn=check_negative, name="negative", level="bad")
```

## What are the default rules?

When no rules are provided, `timeseries-qc` auto-configures null, flatline, and 3-sigma delta rules:

```python
NullRule(level="bad")
FlatlineRule(window="1h", min_delta=0.0, level="sus")
DeltaRule(max_delta=3 * std, level="sus")
```

## FAQ

### Do tag rules replace default rules?

No. Tag rules **add** to `default_rules`; they do not replace them.

### Can one row have multiple reasons?

Yes. Triggered rule names are collected in `quality_reasons` (pipe-delimited when both external and internal reasons apply).

### Which outlier method should I pick?

Use `zscore` for roughly normal data, `mad` when the baseline has spikes, and `iqr` for skewed distributions.

### Does FlatlineRule use wall-clock or UTC time?

`window` is measured in **elapsed UTC time**. Timestamps are normalised to UTC before evaluation.

### How do I suppress short flat periods?

Pass `min_duration` on `FlatlineRule` (e.g. `min_duration: 30min`) so short flat runs are not flagged.

### Why does a tag that stopped reporting show 100% good?

Because no rows were returned, there is nothing for `NullRule` (or any value rule) to flag. Enable [missing-timestamp detection](#gaprule-missing-timestamps) with `window_start` / `window_end` (and usually `tail_grace`) so the absent rows are inserted and flagged `bad`.

## Next Steps

- [YAML Configuration](yaml-configuration.md) — configuring rules via YAML
- [API Reference](api-reference.md) — complete rule class documentation
- [User Guide](user-guide.md) — walkthrough with examples
