---
title: API Reference — timeseries-qc
description: Complete API reference for timeseries-qc including tsqc.check(), QCResult methods, and all rule classes.
og_title: "timeseries-qc API Reference"
og_description: "Complete API documentation for tsqc.check(), QCResult methods (summary, plot, issue_summary), and all 5 built-in rules."
og_image: "https://nagusubra.github.io/timeseries-qc/assets/images/social-preview.png"
---

# API Reference

## `tsqc.check()`

The main entry point for running quality checks.

```python
result = tsqc.check(
    df: pd.DataFrame,
    *,
    time_col: str = "timestamp",
    tag_col: str | None = "tag_name",
    value_col: str = "value",
    rules: list[Rule] | str | None = None,
    quality_col: str = "quality",
    reasons_col: str = "quality_reasons",
    assume_tz: str | None = None,
    external_quality_col: str | None = None,
    quality_mode: str = "combined",
    quality_map: dict | None = None,
    expected_interval: str | pd.Timedelta | None = None,
    gap_factor: float | None = None,
    tail_grace: str | pd.Timedelta | None = None,
    window_start: str | pd.Timestamp | None = None,
    window_end: str | pd.Timestamp | None = None,
    now: str | pd.Timestamp | None = None,
    expected_tags: list[str] | None = None,
) -> QCResult
```

### Parameters

| Argument | Default | Description |
|----------|---------|-------------|
| `df` | required | Input DataFrame with timestamp, value, and optionally tag_name columns |
| `time_col` | `"timestamp"` | Name of the timestamp column |
| `tag_col` | `"tag_name"` | Name of the tag column. `None` for single-tag mode |
| `value_col` | `"value"` | Name of the value column |
| `rules` | `None` | List of Rule objects, path to a YAML file, or `None` for auto-configured defaults |
| `quality_col` | `"quality"` | Output column name for quality label |
| `reasons_col` | `"quality_reasons"` | Output column name for triggered rule names |
| `assume_tz` | `None` | IANA timezone for tz-naive input, e.g. `"UTC"` or `"America/Chicago"`. Optional if timestamps are already tz-aware — the existing timezone is used as-is. |
| `external_quality_col` | `None` | Name of a column containing pre-existing quality codes from a historian / SCADA system (e.g. 0=good, 1=sus, 2=bad). `None` = feature disabled. Requires a `quality_map` (dict or YAML) to define the value-to-level mapping. |
| `quality_mode` | `"combined"` | One of `"exclusive"`, `"combined"`, `"none"`. `"exclusive"` uses the external column only (skips internal rules). `"combined"` merges external + internal rules with worst-wins (bad > sus > good). `"none"` ignores the external column. |
| `quality_map` | `None` | Dict mapping raw external quality values to tsqc levels, e.g. `{0: "good", 1: "sus", 2: "bad"}`. Alternative to defining the map in a YAML rules file. YAML takes precedence if both given. |
| `expected_interval` | `None` | Missing-timestamp detection: expected sampling interval (e.g. `"1min"`), or `"infer"` for each tag's median step. See [GapRule](rules.md#gaprule-missing-timestamps). |
| `gap_factor` | `None` (1.5) | A step longer than `gap_factor × interval` is a gap. Must be > 1. |
| `tail_grace` | `None` (0) | Ingestion-latency allowance: expected timestamps after `min(window_end, now) − tail_grace` are not flagged. |
| `window_start` | `None` | Start of the queried window (inclusive); enables leading-gap detection. Naive values use the data's timezone. |
| `window_end` | `None` | End of the queried window (inclusive); enables trailing-gap detection (tag stopped reporting). |
| `now` | `None` | Override "current time" used with `tail_grace` (deterministic runs). Does not enable gap detection on its own. |
| `expected_tags` | `None` | Tags that must be present. A listed tag with zero rows is flagged over the whole window. |

Passing any of `expected_interval`, `gap_factor`, `tail_grace`, `window_start`, `window_end` or `expected_tags` turns on missing-timestamp detection for every tag. Gap detection is off by default, so output is unchanged unless you opt in. When it is on, one row is inserted per missing expected timestamp (value NaN, quality `bad`, reason `missing timestamp`), and a boolean `missing_timestamp` column is added (`qc_missing_timestamp` if the input already has that column). Real rows are never changed. Inserted rows get new integer index labels after the largest existing label; a non-integer, non-unique, or MultiIndex index is first reset to `0..n-1`.

### Raises

- `ValueError`: Missing columns, unparseable timestamps, tz-naive without `assume_tz`, invalid `assume_tz`, missing YAML file, missing `quality_map` when `external_quality_col` is given and `quality_mode != "none"`, invalid `quality_mode` or `quality_map` values, invalid gap-detection settings (e.g. `gap_factor <= 1`, non-positive `expected_interval`, `window_end` before `window_start`, an ambiguous naive window bound).

## `QCResult`

The object returned by `tsqc.check()`.

### Properties

#### `.df` -> pd.DataFrame

The original DataFrame with `quality` and `quality_reasons` columns appended. Timestamps are in the **input timezone** (the timezone specified via `assume_tz`, or the timezone of tz-aware input).

#### `.display_tz` -> str

IANA timezone used for all timestamp display (chart, summaries, tables). Examples: `"UTC"`, `"America/Edmonton"`, `"America/Chicago"`.

### Methods

#### `.summary()` -> pd.DataFrame

Per-tag quality summary sorted by `pct_bad` descending.

Columns: `tag_name`, `total_rows`, `pct_good`, `pct_sus`, `pct_bad`, `n_good`, `n_sus`, `n_bad`

With missing-timestamp detection enabled, these columns are appended: `expected_interval` (given or inferred), `expected_rows` (distinct real timestamps inside `[window_start, window_end]` + missing), `n_missing_ts`, `pct_missing_ts`, `first_ts` and `last_ts` (first/last **real** sample; `NaT` for a tag with zero rows). Inserted rows count toward `total_rows` and `n_bad`.

#### `.gap_detection` -> bool

`True` when missing-timestamp detection ran (the result has a `missing_timestamp` column).

#### `.plot(tags, start, end, title, height)` -> go.Figure

Return a Plotly multi-tag horizontal quality timeline figure.

Hover tooltips show tag name, quality level, start/end timestamps, duration, and — for suspect/bad segments — the **reason** (e.g. `Reason: null values`, `Reason: flatline @ 42.5000`, `Reason: delta, null values`).

The x-axis and all timestamps are displayed in the **input timezone** — same as `result.df`. Bare `start`/`end` strings (without `+` or `Z`) are interpreted in that input timezone.

| Argument | Default | Description |
|----------|---------|-------------|
| `tags` | `None` | Subset of tag names to display. `None` = all tags |
| `start` | `None` | ISO datetime string to clip the left edge. Bare strings use the input timezone. |
| `end` | `None` | ISO datetime string to clip the right edge. Bare strings use the input timezone. |
| `title` | `"Data Quality Timeline"` | Chart title |
| `height` | `400` | Base figure height in pixels |
| `missing_color` | `"#FF0000"` | Fill colour of missing-timestamp segments, drawn hatched under the legend entry **missing timestamp** |

#### `.issue_summary()` -> pd.DataFrame

Per-issue breakdown of contiguous bad/sus segments.

Columns: `tag_name`, `issue_start_time`, `issue_end_time`, `n_rows_with_issues`, `status`, `totalDuration_hours`, `reasons` (comma-separated rule names that triggered the issue)

Missing-timestamp runs appear as their own segments (reason `missing timestamp`) and always split adjacent issue runs.

#### `.check_timestamps(expected_freq, freq_tolerance)` -> pd.DataFrame

Detect timestamp anomalies.

| Argument | Default | Description |
|----------|---------|-------------|
| `expected_freq` | `None` | Expected frequency (e.g. `"1min"`). `None` = auto-infer |
| `freq_tolerance` | `0.1` | Fraction deviation before flagging drift |

Returns DataFrame with columns: `tag_name`, `issue_type`, `timestamp`, `description`, `severity`

#### `.export_report(path, title)` -> None

Write a self-contained HTML quality report to `path`.

| Argument | Default | Description |
|----------|---------|-------------|
| `path` | required | File path for the output HTML |
| `title` | `"Data Quality Report"` | Report title |

## Rule Classes

### `NullRule`

Flag rows where value is NaN, None, or pd.NA.

!!! warning
    `NullRule` does **not** detect absent rows (a historian returning fewer rows). Use [`GapRule`](#gaprule) for missing timestamps.

```python
from tsqc import NullRule

rule = NullRule(level="bad")
```

### `GapRule`

Detect missing timestamps (absent rows) and insert one flagged row per missing expected timestamp. Opt-in; default level `bad`. See [Rule Engine → GapRule](rules.md#gaprule-missing-timestamps).

```python
from tsqc import GapRule, NullRule

rule = GapRule(
    expected_interval="1min",   # None / "infer" = per-tag median step
    gap_factor=1.5,
    window_start="2026-03-01 00:00",
    window_end="2026-03-02 15:00",
    tail_grace="2h",
    level="bad",
)
result = tsqc.check(df, rules=[NullRule(), rule], assume_tz="UTC")
```

`GapRule.find_missing(timestamps, tz="UTC")` returns a `GapResult` (`missing`, `interval`, `interval_inferred`, `check_start`, `check_end`, all UTC) for standalone use.

### `FlatlineRule`

Flag rows where the value has not changed by more than `min_delta` within the preceding `window`.

Optional `min_duration` suppresses flags for flat runs shorter than the given duration.

```python
from tsqc import FlatlineRule

rule = FlatlineRule(window="1h", min_delta=0.001, level="sus")
rule = FlatlineRule(window="5min", min_delta=0.0, min_duration="30min", level="sus")
```

### `DeltaRule`

Flag rows based on the absolute change from the previous reading. Supports
two independent thresholds: `max_delta` (spikes) and `min_delta` (stuck sensor).

At least one of `min_delta` or `max_delta` must be provided.

```python
from tsqc import DeltaRule

rule = DeltaRule(max_delta=100.0, level="sus")       # spike detection
rule = DeltaRule(min_delta=0.5, level="sus")          # stuck sensor
rule = DeltaRule(min_delta=0.5, max_delta=100.0)      # both
```

### `RangeRule`

Flag rows where value is outside [min_val, max_val].

```python
from tsqc import RangeRule

rule = RangeRule(min_val=0, max_val=100, level="bad")
```

### `OutlierRule`

Flag rows that are statistical outliers using one of three configurable methods. Supports both **global** (full-series) and **rolling** (time-windowed) computation.

```python
from tsqc import OutlierRule

rule = OutlierRule(method="zscore")                        # global z-score
rule = OutlierRule(method="mad", window="24h")             # rolling MAD
rule = OutlierRule(method="iqr", threshold=2.0)            # Tukey's fences
```

| Parameter | Default | Description |
|-----------|---------|-------------|
| `method` | (required) | One of `"zscore"`, `"mad"`, `"iqr"` |
| `threshold` | `3.0` (zscore/mad), `1.5` (iqr) | Sensitivity |
| `window` | `None` | Pandas offset alias for rolling mode (e.g. `"24h"`); `None` = global |
| `min_periods` | `10` | Minimum non-NaN observations to compute statistics |
| `level` | `"sus"` | Quality level when flag fires |

### `CustomRule`

Wrap an arbitrary user-supplied callable as a QC rule.

```python
from tsqc import CustomRule

rule = CustomRule(fn=lambda s: s > 100, name="my_check", level="bad")
```

## Next Steps

- [Rule Engine](rules.md) — deeper dive into how rules work
- [YAML Configuration](yaml-configuration.md) — configuring rules via YAML
- [User Guide](user-guide.md) — walkthrough with examples
