# Changelog

All notable changes to this project will be documented in this file.

The format is based on [Keep a Changelog](https://keepachangelog.com/en/1.1.0/),
and this project adheres to [Semantic Versioning](https://semver.org/spec/v2.0.0.html).
## [Unreleased]

## [0.6.0] - 2026-12-15

### Added
- **Missing-timestamp (completeness) detection.** Historians often report an outage by returning *fewer rows* instead of NaN rows, which no existing rule could see. The new `GapRule` (`tsqc/rules/gap.py`, YAML `check: gap`, default level `bad`) compares each tag's timestamps with its expected sampling grid and inserts one row per missing expected timestamp (value NaN, reason `missing timestamp`). Interior, leading, and trailing gaps are detected, as are tags with zero rows.
- New `tsqc.check()` arguments: `expected_interval` (or `"infer"` = per-tag median step), `gap_factor` (default 1.5), `window_start`, `window_end`, `tail_grace` (ingestion-latency allowance), `now` (deterministic override), and `expected_tags` (flag tags that returned zero rows). Passing any of these enables gap detection.
- A boolean `missing_timestamp` output column marks inserted rows (`qc_missing_timestamp` on a name conflict). A new `QCResult.gap_detection` property reports whether detection ran.
- `summary()` gains `expected_interval`, `expected_rows`, `n_missing_ts`, `pct_missing_ts`, `first_ts`, `last_ts` when gap detection is enabled.
- `issue_summary()` reports missing-timestamp runs as their own segments. `plot()` draws them as a hatched red trace labelled **missing timestamp** (new `missing_color=` argument).
- A warning when a tag returns less than 50% of its expected rows, or when an expected tag has zero rows and no window is given to flag it against.
- Docs: `GapRule` section in the Rule Engine page, a "Detecting outages that show up as missing rows" historian/SCADA example, API/YAML reference updates, and an architecture design note.

### Changed
- `NullRule` docstring and docs now state that it does **not** detect absent rows, and point to `GapRule`.
- Gap detection is opt-in: with none of the new arguments set, output is byte-for-byte identical to 0.5.0.
- `check_timestamps()` ignores rows inserted by gap detection.

### Fixed
- `tsqc.check()` no longer fails with "cannot reindex on an axis with duplicate labels" when the input index has duplicate labels, e.g. after `pd.concat` of per-tag query results without `ignore_index=True`. The caller's labels are kept (they are reset to `0..n-1` only if gap detection inserts rows).
- `plot()` and `export_report()` no longer crash when some timestamps are NaT, e.g. naive times inside a DST spring-forward hour with `assume_tz`. Those rows can't be placed on the time axis, so they are left off the chart but still listed in `issue_summary()` (start/end `NaT`).
- `check_timestamps()` lists `dst_ambiguous` rows in a stable, sorted order instead of set order, so reports are reproducible.

### Infrastructure
- CI test matrix runs on `ubuntu-24.04` with `fail-fast: false` and covers Python 3.9 to 3.13 (`ubuntu-latest` is now 26.04, which has no Python 3.9 in `setup-python`).
- Dependabot: one grouped PR for all `mkdocs*` packages, and `versioning-strategy: increase-if-necessary` for pip, which fixes the weekly pip update job failing on `mkdocs-material[imaging]`.

## [0.5.0] - 2026-08-02

### Changed
- Removed dead code from the library (`_VALID_LEVELS` in checker.py, unused `**kwargs` in `build_timeline_figure`, redundant inner `import warnings` in `_normalize_timestamps`)
- Restored `data/` directory at repo root for generated example datasets (git-ignored, reproducible)
- Fixed example notebooks (`examples/solar_farm.ipynb`, `examples/oilfield.ipynb`) to work end-to-end — generator subprocess paths and rules paths now correctly point to `synthetic_data_generation/`
- Generators (`generate_solar_data.py`, `generate_oilfield_data.py`, `generate_hydro_data.py`) now write CSVs to repo-root `data/` instead of next to the script
- `smoke_test.py` path-anchored to repo root via `ROOT` variable
- Updated all version references from 0.4.2 → 0.5.0 across docs, skills, and agent instructions

### Fixed
- CI workflow now declares read-only `contents` permissions (CodeQL least-privilege)
- Synthetic data generators no longer crash on Windows consoles (replaced unencodable `→` characters in output)
- `synthetic_data_generation/smoke_test.py` resolves `hydro_rules.yaml` from its own directory instead of a non-existent `data/` path
- Corrected package name in `CONTRIBUTING.md` clone command
- Aligned documented coverage threshold (75%) with CI enforcement

## [0.4.2] - 2026-07-07

### Added
- FlatlineRule includes stuck value in reason strings (`flatline @ 42.5000`)
- `Rule.get_reason(series, idx)` extensibility hook for contextual reason strings

### Changed
- External quality reason prefix renamed from `external_quality_value:` to `source_data_quality:`
- Timeline hover tooltip label updated from `Cause:` to `Reason:`

## [0.4.1] - 2026-07-04

### Added
- OutlierRule with three detection methods (Z-score, MAD, IQR)
- Rolling-window mode for all outlier methods
- Batch YAML config validation with structural error reporting
- Fuzzy "Did you mean?" hints for misspelled YAML keys
- External quality column support (historian status column ingestion)
- quality_map YAML config for mapping numeric status codes
- quality_mode parameter (exclusive, combined, none modes)
- issue-report button on docs site
- llms.txt and llms-full.txt for AI crawlers

### Fixed

- Missing OutlierRule import in test fixtures
- Edge case tests for zero-stddev and zero-MAD scenarios
- README image paths to reference docs/assets/images/
- Ruff import sorting compliance (I001)

### Changed

- YAML parser now validates all structural errors before rule construction
- Docs updated for v0.4.1 feature set
- AI instruction files (CLAUDE.md, CLINE.md) updated

## [0.3.2] - 2026-06-28

### Added
- FlatlineRule min_duration parameter
- DeltaRule min_delta/max_delta independent thresholds
- reasons column in issue_summary() output
- timeseries-qc.md skill file for AI coding agents

### Fixed
- Ruff import sorting compliance in checker.py
- Remove tracked build artifacts from git (.pyc, egg-info)

## [0.2.0] - 2026-06-15

### Added
- Timezone-aware display for plot, result.df, and summaries
- Timestamp health checker (gaps, duplicates, freq drift, DST)

### Changed
- Plot x-axis now shows timestamps in original input timezone

## [0.1.3] - 2026-06-01

### Added
- Initial PyPI release
- NullRule, FlatlineRule, DeltaRule, RangeRule built-in rules
- YAML rule configuration
- Plotly quality timeline chart with hover tooltips
- Multi-tag support with per-tag quality summary
- Issue summary with contiguous bad/sus segment detection
- MkDocs documentation site with 20+ pages
- Synthetic data generators (solar, oilfield)
- Example notebooks (solar_farm, oilfield)
