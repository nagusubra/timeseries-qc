"""Core check() function — applies QC rules to a timeseries DataFrame."""

from __future__ import annotations

import warnings as _warnings
import zoneinfo
from typing import TYPE_CHECKING

import numpy as np
import pandas as pd

from tsqc.rules.base import Rule
from tsqc.rules.builtins import DeltaRule, FlatlineRule, NullRule
from tsqc.rules.gap import GapRule

if TYPE_CHECKING:
    from tsqc.result import QCResult

# --------------------------------------------------------------------------- #
#  Helpers
# --------------------------------------------------------------------------- #

_LEVEL_ORDER = {"good": 0, "sus": 1, "bad": 2}


def _validate_iana_tz(tz_name: str) -> None:
    """Raise ValueError if tz_name is not a recognised IANA timezone."""
    try:
        zoneinfo.ZoneInfo(tz_name)
    except (zoneinfo.ZoneInfoNotFoundError, KeyError):
        raise ValueError(
            f"{tz_name!r} is not a valid IANA timezone name. "
            "Examples: 'UTC', 'America/Chicago', 'Europe/London'."
        )


def _normalize_timestamps(
    col: pd.Series,
    time_col: str,
    assume_tz: str | None,
) -> tuple[pd.Series, list[pd.Timestamp], str]:
    """Convert timestamps to UTC; return (utc_series, dst_ambiguous_timestamps, display_tz).

    *display_tz* is the timezone the user's data is in — either the *assume_tz*
    value for naive input, or the original timezone of tz-aware input.
    """
    ambiguous_ts: list[pd.Timestamp] = []

    # Try to parse strings → datetime if needed
    if not pd.api.types.is_datetime64_any_dtype(col):
        col = pd.to_datetime(col, utc=False)

    # Check tz-awareness
    if col.dt.tz is None:
        # Tz-naive
        if assume_tz is None:
            raise ValueError(
                f"Column {time_col!r} has no timezone info. "
                "Pass assume_tz='UTC' if your data is UTC, "
                "or assume_tz='America/Chicago' for local time."
            )
        _validate_iana_tz(assume_tz)
        display_tz = assume_tz

        # First attempt — strict (raises on ambiguous/nonexistent)
        try:
            col = col.dt.tz_localize(assume_tz, ambiguous="raise", nonexistent="raise")
        except Exception:
            # Second pass — lenient (NaT for problem rows); record which were NaT
            col_nat = col.dt.tz_localize(assume_tz, ambiguous="NaT", nonexistent="NaT")
            nat_mask = col_nat.isna() & col.notna()
            ambiguous_ts = list(col[nat_mask])
            col = col_nat

        col = col.dt.tz_convert("UTC")
    else:
        # Already tz-aware
        display_tz = str(col.dt.tz)
        if assume_tz is not None and assume_tz != display_tz:
            _warnings.warn(
                f"assume_tz={assume_tz!r} ignored because timestamps already have "
                f"timezone {display_tz!r}. Using the existing timezone.",
                UserWarning,
                stacklevel=3,
            )
        col = col.dt.tz_convert("UTC")

    return col, ambiguous_ts, display_tz


def _build_default_rules(series: pd.Series) -> list[Rule]:
    """Build the default rule set for a single-tag series (3-sigma delta)."""
    std = series.std()
    max_delta = 3 * std if pd.notna(std) and std > 0 else float("inf")
    return [
        NullRule(level="bad"),
        FlatlineRule(window="1h", min_delta=0.0, level="sus"),
        DeltaRule(max_delta=max_delta, level="sus"),
    ]


_LEVEL_LABELS = np.array(["good", "sus", "bad"], dtype=object)


def _join_reason_arrays(reason_arrays: list[np.ndarray], n: int) -> np.ndarray:
    """Pipe-join per-rule reason arrays in rule order (output-identical to prior loop)."""
    reasons = np.full(n, "", dtype=object)
    for arr in reason_arrays:
        nonempty = arr != ""
        if not nonempty.any():
            continue
        both = nonempty & (reasons != "")
        only_new = nonempty & ~both
        if both.any():
            for i in np.flatnonzero(both):
                reasons[i] = f"{reasons[i]}|{arr[i]}"
        reasons[only_new] = arr[only_new]
    return reasons


def _apply_rules_to_tag(
    tag_series: pd.Series,
    rules: list[Rule],
) -> tuple[pd.Series, pd.Series]:
    """Apply rules to a single tag's value series.

    Returns:
        quality: str Series ('good'/'sus'/'bad')
        reasons: str Series with pipe-delimited triggered rule names
        Both Series carry the same index as tag_series.

    Uses int8 level codes with ``np.maximum`` for worst-wins merging and
    vectorised reason arrays (falling back to per-rule ``get_reasons_vectorized``).
    """
    n = len(tag_series)
    codes = np.zeros(n, dtype=np.int8)  # 0=good, 1=sus, 2=bad
    reason_arrays: list[np.ndarray] = []

    for rule in rules:
        flagged_np = np.asarray(rule.check(tag_series), dtype=bool)
        if not flagged_np.any():
            continue

        level_code = np.int8(_LEVEL_ORDER[rule.level])
        np.maximum(codes, level_code, out=codes, where=flagged_np)
        reason_arrays.append(rule.get_reasons_vectorized(tag_series, flagged_np))

    quality = _LEVEL_LABELS[codes]
    reasons = _join_reason_arrays(reason_arrays, n) if reason_arrays else np.full(n, "", dtype=object)

    return (
        pd.Series(quality, index=tag_series.index, dtype=str),
        pd.Series(reasons, index=tag_series.index, dtype=str),
    )


def _validate_quality_map(quality_map: dict) -> None:
    """Raise ValueError if any quality_map value is not good/sus/bad."""
    valid = {"good", "sus", "bad"}
    for key, val in quality_map.items():
        if val not in valid:
            raise ValueError(
                f"quality_map value {val!r} is invalid. "
                f"Must be one of {sorted(valid)}."
            )


def _apply_external_quality_map(
    ext_raw: pd.Series,
    quality_map: dict,
) -> tuple[pd.Series, pd.Series]:
    """Map external quality values to good/sus/bad levels with reasons.

    Returns:
        quality: str Series ('good'/'sus'/'bad')
        reasons: str Series with "source_data_quality: <raw_value>" for non-good rows
    """
    mapped = ext_raw.map(quality_map).fillna("bad")
    levels = mapped.to_numpy(dtype=object)
    raw_vals = ext_raw.to_numpy()

    reasons = np.full(len(levels), "", dtype=object)
    bad_mask = levels != "good"
    if bad_mask.any():
        reasons[bad_mask] = [f"source_data_quality: {v}" for v in raw_vals[bad_mask]]

    return (
        pd.Series(levels, index=ext_raw.index, dtype=str),
        pd.Series(reasons, index=ext_raw.index, dtype=str),
    )


def _merge_external_internal(
    internal_q: pd.Series,
    internal_r: pd.Series,
    external_q: pd.Series,
    external_r: pd.Series,
) -> tuple[pd.Series, pd.Series]:
    """Merge external quality with internal rules using worst-wins logic.

    bad > sus > good — the worse level across both sources wins.
    When external is worse, its reason is appended (pipe-delimited) to
    the existing internal reason string.

    Unmapped external levels default to bad (2); unmapped internal to good (0).
    """
    int_codes = internal_q.map(_LEVEL_ORDER).fillna(0).to_numpy(dtype=np.int8)
    ext_codes = external_q.map(_LEVEL_ORDER).fillna(2).to_numpy(dtype=np.int8)

    use_ext = ext_codes > int_codes
    merged_codes = np.maximum(int_codes, ext_codes)
    merged_q = pd.Series(_LEVEL_LABELS[merged_codes], index=internal_q.index, dtype=str)

    int_r = internal_r.to_numpy(dtype=object)
    ext_r = external_r.to_numpy(dtype=object)
    merged_r = int_r.copy()

    if use_ext.any():
        for i in np.flatnonzero(use_ext):
            ext_reason = ext_r[i]
            if ext_reason:
                int_reason = int_r[i]
                if int_reason:
                    merged_r[i] = f"{int_reason}|{ext_reason}"
                else:
                    merged_r[i] = ext_reason

    return merged_q, pd.Series(merged_r, index=internal_r.index, dtype=str)


# --------------------------------------------------------------------------- #
#  Missing-timestamp (gap) alignment stage
# --------------------------------------------------------------------------- #

_MISSING_COL = "missing_timestamp"
_LOW_COMPLETENESS = 0.5  # warn when a tag has < 50 % of its expected rows


def _to_ns(times) -> np.ndarray:
    """UTC epoch-nanoseconds for a tz-aware Series/Index (unit-agnostic)."""
    idx = pd.DatetimeIndex(times).tz_convert("UTC").tz_localize(None)
    return idx.to_numpy().astype("datetime64[ns]").astype(np.int64)


def _collect_missing(
    gap_rule: GapRule,
    tag,
    real_times: pd.Series,
    real_pos: np.ndarray,
    tag_pos: np.ndarray,
    display_tz: str,
    inserted: list[dict],
    completeness: dict,
    absent_slot: int | None = None,
    covered_times: pd.Series | None = None,
    n_unplaced: int = 0,
) -> None:
    """Find one tag's missing timestamps and record where to splice them in.

    *real_times* are the tag's non-NaT UTC timestamps in time order and
    *real_pos* their row positions in the caller's original order. Each
    missing row is placed right after the latest real row preceding it
    (leading gaps go before the tag's first row; absent tags go at the end).
    *covered_times* are extra instants treated as present (rows whose
    wall-clock time was DST-ambiguous and became NaT), so they are not
    reported twice.
    """
    probe = real_times
    if covered_times is not None and len(covered_times):
        probe = pd.concat([real_times, covered_times], ignore_index=True)
    res = gap_rule.find_missing(probe, tz=display_tz)
    real_ns = _to_ns(real_times)
    miss_ns = _to_ns(res.missing)

    # Real rows inside the user's window (not the grace cut-off): data that
    # arrived during the grace period still counts as received.
    in_window = np.unique(real_ns)
    if res.check_start is not None:
        in_window = in_window[in_window >= res.check_start.value]
    if res.window_end is not None:
        in_window = in_window[in_window <= res.window_end.value]

    completeness[tag] = {
        "expected_interval": res.interval,
        "interval_inferred": res.interval_inferred,
        "check_start": res.check_start,
        "check_end": res.check_end,
        # Rows whose timestamp became NaT (DST fold) are present, just unplaceable.
        "n_real_in_window": int(in_window.size) + n_unplaced,
        "n_missing": int(miss_ns.size),
    }
    if miss_ns.size == 0:
        return

    prev = np.searchsorted(real_ns, miss_ns, side="left") - 1
    if absent_slot is not None:
        k1 = np.full(miss_ns.size, absent_slot, dtype=np.int64)
        k2 = np.zeros(miss_ns.size, dtype=np.int64)
    else:
        first = int(tag_pos.min())
        has_prev = prev >= 0
        k1 = np.where(has_prev, real_pos[np.maximum(prev, 0)] if real_pos.size else first, first)
        k2 = np.where(has_prev, 1, -1).astype(np.int64)

    inserted.append(
        {
            "tag": tag,
            "times": res.missing,
            "ns": miss_ns,
            "level": gap_rule.level,
            "reason": gap_rule.name,
            "k1": k1.astype(np.int64),
            "k2": k2,
        }
    )


def _ambiguous_candidates(
    raw_times: pd.Series | None, nat_idx: pd.Index, tz: str
) -> pd.Series | None:
    """Both possible UTC instants of naive rows that became NaT (DST fold)."""
    if raw_times is None or len(nat_idx) == 0:
        return None
    raw = pd.to_datetime(raw_times.loc[nat_idx]).dropna()
    if raw.empty or raw.dt.tz is not None:
        return None
    n = len(raw)
    parts = [
        raw.dt.tz_localize(tz, ambiguous=np.full(n, flag), nonexistent="NaT")
        for flag in (True, False)
    ]
    return pd.concat(parts, ignore_index=True).dropna().dt.tz_convert("UTC")


def _splice_missing_rows(
    out: pd.DataFrame,
    inserted: list[dict],
    *,
    time_col: str,
    tag_col: str | None,
    quality_col: str,
    reasons_col: str,
    missing_col: str,
) -> pd.DataFrame:
    """Insert placeholder rows (value NaN) without touching real rows.

    Real rows keep their labels and relative order. Inserted rows get new
    integer labels continuing after the largest existing label; a
    non-integer index is replaced by a fresh RangeIndex.
    """
    n = len(out)
    idx = out.index
    if n and (isinstance(idx, pd.MultiIndex) or not pd.api.types.is_integer_dtype(idx.dtype)):
        out = out.reset_index(drop=True)
        idx = out.index
    start = int(idx.max()) + 1 if n else 0
    m = sum(int(d["ns"].size) for d in inserted)
    new_labels = np.arange(start, start + m, dtype=np.int64)

    k1 = np.concatenate([np.arange(n, dtype=np.int64)] + [d["k1"] for d in inserted])
    k2 = np.concatenate([np.zeros(n, dtype=np.int64)] + [d["k2"] for d in inserted])
    k3 = np.concatenate([np.zeros(n, dtype=np.int64)] + [d["ns"] for d in inserted])
    order = np.lexsort((k3, k2, k1))

    labels = np.concatenate([idx.to_numpy(dtype=np.int64), new_labels])[order]
    combined = out.reindex(labels)

    ins_cols: dict[str, object] = {
        time_col: pd.to_datetime(np.concatenate([d["ns"] for d in inserted]), unit="ns", utc=True),
        quality_col: np.concatenate([np.full(d["ns"].size, d["level"], dtype=object) for d in inserted]),
        reasons_col: np.concatenate([np.full(d["ns"].size, d["reason"], dtype=object) for d in inserted]),
    }
    if tag_col is not None and tag_col in combined.columns:
        ins_cols[tag_col] = np.concatenate(
            [np.full(d["ns"].size, d["tag"], dtype=object) for d in inserted]
        )

    pos = np.flatnonzero(order >= n)
    src = order[pos] - n
    for col, values in ins_cols.items():
        taken = values[src]  # type: ignore[index]
        if n == 0:
            # every row is inserted: replace the whole column (no partial setitem)
            combined[col] = np.asarray(taken) if col != time_col else taken
        else:
            combined.iloc[pos, combined.columns.get_loc(col)] = taken
    is_missing = np.zeros(len(combined), dtype=bool)
    is_missing[pos] = True
    combined[missing_col] = is_missing
    return combined


def _warn_low_completeness(completeness: dict) -> None:
    low = []
    for tag, s in completeness.items():
        expected = s["n_real_in_window"] + s["n_missing"]
        if expected and s["n_real_in_window"] < _LOW_COMPLETENESS * expected:
            low.append(f"{tag} ({s['n_real_in_window']}/{expected} rows)")
    if low:
        _warnings.warn(
            f"{len(low)} tag(s) returned less than {_LOW_COMPLETENESS:.0%} of their expected "
            f"rows; missing timestamps were flagged: {', '.join(low)}",
            UserWarning,
            stacklevel=3,
        )


# --------------------------------------------------------------------------- #
#  Public check() function
# --------------------------------------------------------------------------- #


def check(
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
) -> "QCResult":
    """Run quality checks on a timeseries DataFrame.

    Args:
        df: Input DataFrame with timestamp, tag_name, and value columns.
        time_col: Name of the timestamp column. Default "timestamp".
        tag_col: Name of the tag column. None = single-tag mode ("default").
        value_col: Name of the value column. Default "value".
        rules: List of Rule objects, path to a YAML file, or None for defaults.
        quality_col: Output column name for quality label. Default "quality".
        reasons_col: Output column name for triggered rule names. Default "quality_reasons".
        assume_tz: IANA timezone name for tz-naive input. Required if timestamps have no tz.
        external_quality_col: Name of a column in *df* that contains pre-existing
            quality codes from a historian / SCADA system (e.g. 0=good, 1=sus, 2=bad).
            None = feature disabled. Requires *quality_map* (dict or YAML) to define
            how raw values map to good/sus/bad.
        quality_mode: One of "exclusive", "combined", "none". Ignored when
            *external_quality_col* is None.
            - "exclusive" — use the external column **only**; skip all internal rules.
            - "combined" — merge external + internal with worst-wins (bad > sus > good).
            - "none" — ignore the external column; pure internal rules only.
            Default "combined" when *external_quality_col* is provided.
        quality_map: Dict mapping raw external quality values to tsqc levels, e.g.
            {0: "good", 1: "sus", 2: "bad", 3: "bad", 4: "bad"}. Alternative to
            defining the map in a YAML rules file. YAML takes precedence if both given.
        expected_interval: Missing-timestamp (gap) detection: expected sampling
            interval, e.g. "1min", or "infer" to use each tag's median step.
        gap_factor: A step larger than ``gap_factor * interval`` is a gap. Default 1.5.
        tail_grace: Ingestion-latency allowance; expected timestamps later than
            ``min(window_end, now) - tail_grace`` are not flagged. Default 0.
        window_start: Start of the queried window (inclusive); enables
            leading-gap detection. Naive values use the data's timezone.
        window_end: End of the queried window (inclusive); enables
            trailing-gap detection (tag stopped reporting).
        now: Override "current time" used with *tail_grace* (deterministic runs).
        expected_tags: Tags that must be present. A listed tag with zero rows
            is checked over the whole window instead of being silently absent.

            Passing any of *expected_interval*, *gap_factor*, *tail_grace*,
            *window_start*, *window_end* or *expected_tags* enables gap
            detection for every tag (an implicit ``GapRule``, level "bad").
            A ``GapRule`` in *rules* / YAML (``check: gap``) enables it for the
            tags it applies to; its own settings take precedence over these
            arguments. Gap detection inserts one row per missing expected
            timestamp (value NaN, reason "missing timestamp") and adds a
            boolean ``missing_timestamp`` column; real rows are never changed.

    Returns:
        QCResult wrapping the annotated DataFrame.

    Raises:
        ValueError: Missing columns, unparseable timestamps, tz-naive without assume_tz,
                    invalid assume_tz, missing YAML file, missing quality_map when required,
                    invalid quality_mode or quality_map values, invalid gap settings.
    """
    from tsqc.result import QCResult  # avoid circular import

    # --- Gap (missing-timestamp) detection settings ---
    call_gap_active = any(
        v is not None
        for v in (expected_interval, gap_factor, tail_grace, window_start, window_end, expected_tags)
    )
    if expected_tags is not None:
        if tag_col is None:
            raise ValueError("expected_tags requires tag_col (multi-tag mode).")
        if isinstance(expected_tags, str):
            expected_tags = [expected_tags]
    # Constructing the implicit rule validates the arguments early.
    implicit_gap = (
        GapRule(
            expected_interval=expected_interval,
            gap_factor=gap_factor,
            tail_grace=tail_grace,
            window_start=window_start,
            window_end=window_end,
            now=now,
        )
        if call_gap_active
        else None
    )
    # One "now" for every tag so results are consistent within a run.
    gap_defaults = {
        "expected_interval": expected_interval,
        "gap_factor": gap_factor,
        "tail_grace": tail_grace,
        "window_start": window_start,
        "window_end": window_end,
        "now": now if now is not None else pd.Timestamp.now(tz="UTC"),
    }

    # --- Validate external_quality_col & quality_mode ---
    _VALID_QUALITY_MODES = {"exclusive", "combined", "none"}
    if external_quality_col is not None:
        if external_quality_col not in df.columns:
            raise ValueError(
                f"Column {external_quality_col!r} (external_quality_col) not found "
                f"in DataFrame. Available columns: {list(df.columns)}"
            )
        if quality_mode not in _VALID_QUALITY_MODES:
            raise ValueError(
                f"quality_mode must be one of {sorted(_VALID_QUALITY_MODES)}, "
                f"got {quality_mode!r}."
            )

    # --- Validate required columns ---
    required = [time_col, value_col]
    if tag_col is not None:
        required.append(tag_col)
    missing = [c for c in required if c not in df.columns]
    if missing:
        raise ValueError(
            f"Required column(s) not found in DataFrame: {missing}. "
            f"Available columns: {list(df.columns)}"
        )

    # --- Resolve rules argument ---
    if isinstance(rules, str):
        from tsqc.config.yaml_parser import parse_yaml_rules

        parsed = parse_yaml_rules(rules)
        # Store for later use per-tag; rules stays as the parsed dict
        yaml_rules = parsed
        rules = None  # sentinel: use yaml_rules per tag
    else:
        yaml_rules = None

    # --- Resolve quality_map (YAML takes precedence over param) ---
    resolved_quality_map: dict | None = None
    if yaml_rules is not None and yaml_rules.get("quality_map"):
        resolved_quality_map = yaml_rules["quality_map"]
    elif quality_map is not None:
        resolved_quality_map = quality_map
    if external_quality_col is not None and quality_mode != "none" and resolved_quality_map is None:
        raise ValueError(
            f"external_quality_col={external_quality_col!r} requires a quality_map "
            f"when quality_mode={quality_mode!r}. "
            "Provide one via YAML rules file or the quality_map= parameter."
        )
    if resolved_quality_map is not None:
        _validate_quality_map(resolved_quality_map)

    # --- Work on a copy ---
    out = df.copy()
    # Reordering below is label-based, so duplicate index labels (common after
    # pd.concat of per-tag query results) get a temporary 0..n-1 index. The
    # caller's labels are restored at the end when no rows were inserted.
    duplicate_index: pd.Index | None = None
    if not out.index.is_unique:
        duplicate_index = out.index
        out = out.reset_index(drop=True)
    original_row_order = out.index

    # --- Normalize timestamps ---
    # Raw values are kept only to place DST-ambiguous (NaT) rows for gap detection.
    raw_times = out[time_col] if assume_tz is not None else None
    ts_col, ambiguous_ts, display_tz = _normalize_timestamps(out[time_col], time_col, assume_tz)
    out[time_col] = ts_col

    # --- Determine tags ---
    if tag_col is None or tag_col not in out.columns:
        out["_tag_internal"] = "default"
        _tag_col = "_tag_internal"
    else:
        _tag_col = tag_col

    quality_parts = []
    reasons_parts = []

    # Determine whether to run internal rules and/or external quality
    run_internal = quality_mode != "exclusive"
    run_external = (
        external_quality_col is not None
        and quality_mode != "none"
        and resolved_quality_map is not None
    )

    # Sort once globally so each tag group is a contiguous, time-ordered slice.
    out = out.sort_values([_tag_col, time_col], kind="mergesort")

    def _resolve_tag_rules(tag_name: str, tag_series: pd.Series) -> list[Rule]:
        if yaml_rules is not None:
            from tsqc.config.yaml_parser import get_rules_for_tag

            resolved = get_rules_for_tag(yaml_rules, tag_name)
            return resolved if resolved else _build_default_rules(tag_series)
        if rules is not None:
            return list(rules)
        return _build_default_rules(tag_series)

    def _gap_rule_for(tag_rules: list[Rule] | None) -> GapRule | None:
        # The last GapRule wins (tag-specific YAML rules come after defaults).
        candidates = [r for r in (tag_rules or []) if isinstance(r, GapRule)]
        base = candidates[-1] if candidates else implicit_gap
        return base.with_defaults(**gap_defaults) if base is not None else None

    # Row positions in the caller's order, used to splice inserted rows in place.
    row_positions = pd.Index(original_row_order)
    gap_seen = False
    inserted: list[dict] = []
    completeness: dict = {}

    for tag, tag_df in out.groupby(_tag_col, sort=False):
        original_idx = tag_df.index

        # Drop NaT rows before rules processing.
        # NaT rows (from DST ambiguity) are "bad" by default; rolling requires
        # a monotonic, NaT-free DatetimeIndex.
        nat_time_mask = tag_df[time_col].isna()
        valid_df = tag_df.loc[~nat_time_mask]
        nat_df = tag_df.loc[nat_time_mask]

        valid_idx = valid_df.index
        valid_df_indexed = valid_df.set_index(time_col)
        tag_series = valid_df_indexed[value_col].astype(float)

        # Rules are resolved when internal rules run, or when an explicit rule
        # set may carry a GapRule (gap detection runs in every quality_mode).
        tag_rules: list[Rule] | None = None
        if run_internal or yaml_rules is not None or rules is not None:
            tag_rules = _resolve_tag_rules(str(tag), tag_series)

        # --- Internal rules (value rules only ever see real rows) ---
        if run_internal:
            assert tag_rules is not None
            value_rules = [r for r in tag_rules if not isinstance(r, GapRule)]
            internal_q, internal_r = _apply_rules_to_tag(tag_series, value_rules)
        else:
            internal_q = internal_r = None

        # --- Missing timestamps (align to expected grid) ---
        gap_rule = _gap_rule_for(tag_rules)
        if gap_rule is not None:
            gap_seen = True
            _collect_missing(
                gap_rule, tag, valid_df[time_col], row_positions.get_indexer(valid_idx),
                row_positions.get_indexer(original_idx), display_tz, inserted, completeness,
                covered_times=_ambiguous_candidates(raw_times, nat_df.index, display_tz),
                n_unplaced=len(nat_df),
            )

        # --- External quality ---
        if run_external:
            ext_vals = valid_df_indexed[external_quality_col]
            external_q, external_r = _apply_external_quality_map(ext_vals, resolved_quality_map)  # type: ignore[arg-type]
        else:
            external_q = external_r = None

        # --- Combine ---
        if external_q is not None and internal_q is not None:
            # combined mode
            q, r = _merge_external_internal(internal_q, internal_r, external_q, external_r)  # type: ignore[arg-type]
        elif external_q is not None:
            # exclusive mode
            q, r = external_q, external_r  # type: ignore[union-attr]
        else:
            # internal-only mode
            q, r = internal_q, internal_r  # type: ignore[union-attr]

        q.index = valid_idx
        r.index = valid_idx

        # NaT-timestamped rows are always "bad" (NullRule implicit)
        if not nat_df.empty:
            nat_q = pd.Series("bad", index=nat_df.index, dtype=str, name=quality_col)
            nat_r = pd.Series("null values", index=nat_df.index, dtype=str, name=reasons_col)
            q = pd.concat([q, nat_q])
            r = pd.concat([r, nat_r])

        # Restore this tag's original (pre-sort) row order within the tag slice
        q = q.reindex(original_idx)
        r = r.reindex(original_idx)

        quality_parts.append(q.rename(quality_col))
        reasons_parts.append(r.rename(reasons_col))

    # --- Expected tags that returned zero rows ---
    # Single-tag mode with an empty frame is treated as one absent tag.
    absent_candidates = [str(t) for t in expected_tags] if expected_tags is not None else []
    if tag_col is None and len(out) == 0:
        absent_candidates = ["default"]
    silent_tags: list[str] = []
    if absent_candidates:
        present = set(out[_tag_col].astype(str).unique()) if len(out) else set()
        for ordinal, tag in enumerate(dict.fromkeys(absent_candidates)):
            if tag in present:
                continue
            tag_rules = None
            if run_internal or yaml_rules is not None or rules is not None:
                tag_rules = _resolve_tag_rules(tag, pd.Series(dtype=float))
            gap_rule = _gap_rule_for(tag_rules)
            if gap_rule is None or gap_rule.window_start is None or gap_rule.window_end is None:
                if expected_tags is not None:
                    silent_tags.append(tag)
                if gap_rule is None:
                    continue
            gap_seen = True
            _collect_missing(
                gap_rule, tag, pd.Series([], dtype="datetime64[ns, UTC]"),
                np.array([], dtype=np.intp), np.array([], dtype=np.intp), display_tz,
                inserted, completeness, absent_slot=len(out) + ordinal,
            )
    if silent_tags:
        _warnings.warn(
            f"Expected tag(s) returned zero rows and no GapRule/window applies, so they "
            f"cannot be flagged: {silent_tags}. Pass window_start/window_end to flag them.",
            UserWarning,
            stacklevel=2,
        )

    # --- Handle column conflict: use temp names for output if needed ---
    _output_qc = quality_col
    _output_rc = reasons_col
    if external_quality_col is not None and quality_col == external_quality_col:
        _output_qc = f"_{quality_col}_qc_temp"
        _output_rc = f"_{reasons_col}_qc_temp"

    if quality_parts:
        out[_output_qc] = pd.concat(quality_parts)
        out[_output_rc] = pd.concat(reasons_parts)
    else:  # empty input
        out[_output_qc] = pd.Series([], index=out.index, dtype=object)
        out[_output_rc] = pd.Series([], index=out.index, dtype=object)

    # Drop internal tag column if we added it
    if _tag_col == "_tag_internal":
        out = out.drop(columns=["_tag_internal"])

    # --- Auto-rename output quality columns if they conflict with input ---
    if _output_qc != quality_col:
        new_qc = f"qc_{quality_col}"
        new_rc = f"qc_{reasons_col}"
        _warnings.warn(
            f"Input column {external_quality_col!r} conflicts with output column "
            f"{quality_col!r}. Renaming output to {new_qc!r} / {new_rc!r}.",
            UserWarning,
            stacklevel=2,
        )
        out = out.rename(columns={_output_qc: new_qc, _output_rc: new_rc})
        quality_col = new_qc
        reasons_col = new_rc

    # Restore the caller's original row order (we sorted by tag/time above).
    out = out.reindex(original_row_order)

    # --- Splice in one flagged row per missing expected timestamp ---
    missing_col: str | None = None
    if gap_seen:
        missing_col = _MISSING_COL
        if missing_col in out.columns:
            missing_col = f"qc_{_MISSING_COL}"
            _warnings.warn(
                f"Input column {_MISSING_COL!r} conflicts with the gap-detection output "
                f"column. Writing it to {missing_col!r} instead.",
                UserWarning,
                stacklevel=2,
            )
        out[missing_col] = False
        if inserted:
            out = _splice_missing_rows(
                out, inserted, time_col=time_col, tag_col=tag_col, quality_col=quality_col,
                reasons_col=reasons_col, missing_col=missing_col,
            )
        _warn_low_completeness(completeness)

    if duplicate_index is not None and len(out) == len(duplicate_index):
        out.index = duplicate_index

    # Convert timestamps back to the display timezone so the user sees
    # their original local timestamps in result.df, plot(), etc.
    out[time_col] = out[time_col].dt.tz_convert(display_tz)

    return QCResult(
        df=out,
        time_col=time_col,
        tag_col=tag_col,
        value_col=value_col,
        quality_col=quality_col,
        reasons_col=reasons_col,
        ambiguous_timestamps=ambiguous_ts,
        display_tz=display_tz,
        missing_col=missing_col,
        completeness=completeness if gap_seen else None,
    )
