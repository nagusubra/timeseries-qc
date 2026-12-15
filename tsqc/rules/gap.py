"""Completeness (missing-timestamp) detection — ``GapRule``.

Every other rule maps a value Series to a same-index boolean mask, so it can
only ever flag rows that *exist*. Historians and SCADA systems usually report
an outage by returning **fewer rows**, not NaN rows, which makes the outage
invisible to :class:`~tsqc.rules.builtins.NullRule`.

``GapRule`` closes that hole. It is not applied like a value rule: during
:func:`tsqc.check` an *align-to-expected-grid* stage asks the rule which
expected timestamps are absent (:meth:`GapRule.find_missing`) and inserts one
placeholder row per missing timestamp (value NaN, flagged with the rule level
and the reason ``"missing timestamp"``). Real rows are never changed, dropped,
or re-scored, and value rules never see the inserted rows.
"""

from __future__ import annotations

import datetime as _dt
from dataclasses import dataclass
from typing import Any, Union

import numpy as np
import pandas as pd

from tsqc.rules.base import Rule

TimeLike = Union[str, pd.Timestamp, _dt.datetime, np.datetime64]
DeltaLike = Union[str, pd.Timedelta, _dt.timedelta, np.timedelta64]

_INFER = "infer"


def _to_timedelta(value: DeltaLike | None, name: str) -> pd.Timedelta | None:
    if value is None:
        return None
    try:
        td = pd.Timedelta(value)
    except (TypeError, ValueError) as exc:
        raise ValueError(
            f"{name}={value!r} is not a valid duration. Examples: '1min', '15min', '2h'."
        ) from exc
    if pd.isna(td):
        raise ValueError(f"{name} must not be NaT.")
    return td


def to_utc_timestamp(value: TimeLike | None, tz: str, name: str) -> pd.Timestamp | None:
    """Parse *value* to a UTC Timestamp; naive values are interpreted in *tz*."""
    if value is None:
        return None
    try:
        ts = pd.Timestamp(value)
    except (TypeError, ValueError) as exc:
        raise ValueError(f"{name}={value!r} is not a valid timestamp.") from exc
    if pd.isna(ts):
        raise ValueError(f"{name} must not be NaT.")
    if ts.tzinfo is None:
        try:
            ts = ts.tz_localize(tz, ambiguous="raise", nonexistent="raise")
        except Exception as exc:
            raise ValueError(
                f"{name}={value!r} is ambiguous or does not exist in timezone {tz!r} "
                "(DST transition). Pass a timezone-aware timestamp instead."
            ) from exc
    return ts.tz_convert("UTC")


def _ns(index: pd.DatetimeIndex) -> np.ndarray:
    """UTC epoch nanoseconds, independent of the index's storage unit."""
    return index.tz_convert("UTC").tz_localize(None).to_numpy().astype("datetime64[ns]").astype(np.int64)


@dataclass(frozen=True)
class GapResult:
    """Outcome of :meth:`GapRule.find_missing` for one tag (all times UTC)."""

    missing: pd.DatetimeIndex
    interval: pd.Timedelta
    interval_inferred: bool
    check_start: pd.Timestamp | None
    check_end: pd.Timestamp | None
    window_end: pd.Timestamp | None = None


class GapRule(Rule):
    """Detect **missing timestamps** (absent rows) and flag them.

    Unlike :class:`NullRule`, which can only flag rows that exist and hold
    NaN, ``GapRule`` compares each tag's timestamps against the expected
    sampling grid and inserts one row per missing expected timestamp
    (value NaN, quality = *level*, reason ``"missing timestamp"``).

    Default level: "bad". Opt-in — never part of the default rule set.

    Parameters:
        expected_interval: Sampling interval, e.g. "1min" / ``pd.Timedelta``.
            None or "infer" = infer per tag as the median step between
            distinct timestamps (falls back to *default_interval* when a tag
            has fewer than 3 distinct timestamps).
        gap_factor: A step larger than ``gap_factor * interval`` is a gap.
            Must be > 1. Default 1.5 (tolerates jitter and off-grid samples).
        window_start: Start of the queried window (inclusive). Enables
            detection of *leading* gaps (data starting late). Naive values
            are interpreted in the data's timezone.
        window_end: End of the queried window (inclusive). Enables detection
            of *trailing* gaps (data ending early / tag stopped reporting).
        tail_grace: Ingestion-latency allowance. Expected timestamps later
            than ``min(window_end, now) - tail_grace`` are never flagged.
            Default 0.
        now: Override "current time" (deterministic tests / replays).
            Default: wall-clock time at ``check()`` time.
        default_interval: Interval used when it cannot be inferred.
            Default "1min".
        level: "bad" (default) or "sus".

    Parameters left as ``None`` can be filled in from the matching
    ``tsqc.check()`` keyword arguments (rule-level values take precedence).

    How expected timestamps are placed:
        * Interior gap between samples ``t0`` and ``t1`` (``t1 - t0 >
          gap_factor * interval``): ``round((t1 - t0) / interval) - 1``
          rows at ``t0 + k * interval`` — the grid is anchored on the real
          data, so off-grid samples (e.g. hh:mm:30) never create false gaps.
        * Leading gap: rows at ``first - k * interval`` that are
          ``>= window_start``.
        * Trailing gap: rows at ``last + k * interval`` that are
          ``<= min(window_end, now) - tail_grace``.
        * A tag with zero rows: the grid ``window_start + k * interval`` up
          to the cut-off (needs both window bounds).
        All arithmetic is done in UTC, so DST transitions and timezone-rule
        changes never create or hide gaps.
    """

    name = "missing timestamp"

    def __init__(
        self,
        expected_interval: DeltaLike | None = None,
        gap_factor: float | None = None,
        window_start: TimeLike | None = None,
        window_end: TimeLike | None = None,
        tail_grace: DeltaLike | None = None,
        now: TimeLike | None = None,
        default_interval: DeltaLike = "1min",
        level: str = "bad",
    ) -> None:
        super().__init__(level=level)
        if isinstance(expected_interval, str) and expected_interval.strip().lower() == _INFER:
            expected_interval = None
        self.expected_interval = _to_timedelta(expected_interval, "expected_interval")
        if self.expected_interval is not None and self.expected_interval <= pd.Timedelta(0):
            raise ValueError(f"expected_interval must be positive, got {expected_interval!r}.")
        if gap_factor is not None and not float(gap_factor) > 1.0:
            raise ValueError(f"gap_factor must be > 1, got {gap_factor!r}.")
        self.gap_factor = float(gap_factor) if gap_factor is not None else None
        self.tail_grace = _to_timedelta(tail_grace, "tail_grace")
        if self.tail_grace is not None and self.tail_grace < pd.Timedelta(0):
            raise ValueError(f"tail_grace must be >= 0, got {tail_grace!r}.")
        self.default_interval = _to_timedelta(default_interval, "default_interval")
        if self.default_interval is None or self.default_interval <= pd.Timedelta(0):
            raise ValueError(f"default_interval must be positive, got {default_interval!r}.")
        # Validated eagerly (format only); converted to UTC once the data tz is known.
        for arg_name, val in (("window_start", window_start), ("window_end", window_end), ("now", now)):
            if val is not None:
                to_utc_timestamp(val, "UTC", arg_name)
        self.window_start = window_start
        self.window_end = window_end
        self.now = now

    def check(self, series: pd.Series) -> pd.Series:
        """Existing rows are never flagged — see :meth:`find_missing`."""
        return pd.Series(False, index=series.index)

    def with_defaults(self, **defaults) -> "GapRule":
        """Return a copy where every unset (None) parameter takes *defaults*."""
        kwargs: dict[str, Any] = {
            "expected_interval": self.expected_interval,
            "gap_factor": self.gap_factor,
            "window_start": self.window_start,
            "window_end": self.window_end,
            "tail_grace": self.tail_grace,
            "now": self.now,
        }
        for key, val in defaults.items():
            if key not in kwargs:
                raise TypeError(f"Unknown GapRule parameter {key!r}.")
            if kwargs[key] is None:
                kwargs[key] = val
        return GapRule(default_interval=self.default_interval, level=self.level, **kwargs)

    @staticmethod
    def infer_interval(timestamps: pd.DatetimeIndex) -> pd.Timedelta | None:
        """Median step between distinct timestamps; None if < 3 distinct samples."""
        ts = pd.DatetimeIndex(timestamps).dropna().unique().sort_values()
        if len(ts) < 3:
            return None
        if ts.tz is None:
            ts = ts.tz_localize("UTC")
        return pd.Timedelta(int(np.median(np.diff(_ns(ts)))), unit="ns")

    def find_missing(
        self,
        timestamps: pd.DatetimeIndex | pd.Series,
        tz: str = "UTC",
    ) -> GapResult:
        """Return the expected timestamps that are absent from *timestamps*.

        Args:
            timestamps: The tag's real timestamps (any order, duplicates and
                NaT allowed). Naive values are interpreted in *tz*.
            tz: Timezone for naive *timestamps* and naive window bounds.

        Returns:
            GapResult with ``missing`` as a sorted UTC DatetimeIndex.
        """
        ts = pd.DatetimeIndex(timestamps)
        ts = ts.tz_localize(tz) if ts.tz is None else ts
        ts = ts.tz_convert("UTC").dropna().unique().sort_values()

        inferred = self.expected_interval is None
        interval = self.expected_interval if not inferred else self.infer_interval(ts)
        if interval is None:
            interval = self.default_interval
        assert interval is not None
        factor = self.gap_factor if self.gap_factor is not None else 1.5
        grace = self.tail_grace if self.tail_grace is not None else pd.Timedelta(0)

        start = to_utc_timestamp(self.window_start, tz, "window_start")
        end = to_utc_timestamp(self.window_end, tz, "window_end")
        now = to_utc_timestamp(self.now, tz, "now")
        if now is None:
            now = pd.Timestamp.now(tz="UTC")
        if start is not None and end is not None and end < start:
            raise ValueError(f"window_end ({end}) is before window_start ({start}).")

        # Latest timestamp that may be flagged: nothing past min(window_end, now) - grace.
        cutoff = (min(end, now) if end is not None else now) - grace

        empty = pd.DatetimeIndex([], tz="UTC")
        if start is not None and cutoff < start:
            return GapResult(empty, interval, inferred, start, cutoff, end)

        step = interval.value
        pieces: list[np.ndarray] = []

        if len(ts) == 0:
            if start is not None and end is not None:
                n = (cutoff.value - start.value) // step + 1
                pieces.append(start.value + np.arange(n, dtype=np.int64) * step)
        else:
            vals = _ns(ts)
            # Interior gaps
            diffs = np.diff(vals)
            gap_pos = np.flatnonzero(diffs > factor * step)
            if gap_pos.size:
                counts = np.maximum(1, np.floor(diffs[gap_pos] / step + 0.5).astype(np.int64) - 1)
                base = np.repeat(vals[gap_pos], counts)
                offsets = np.arange(counts.sum(), dtype=np.int64) - np.repeat(
                    np.cumsum(counts) - counts, counts
                )
                pieces.append(base + (offsets + 1) * step)
            # Leading gap — virtual sample one interval before window_start
            if start is not None:
                lead = vals[0] - start.value
                if lead > (factor - 1) * step:
                    n = lead // step
                    pieces.append(vals[0] - np.arange(n, 0, -1, dtype=np.int64) * step)
            # Trailing gap — virtual sample one interval after the cut-off
            if end is not None:
                trail = cutoff.value - vals[-1]
                if trail > (factor - 1) * step:
                    n = trail // step
                    pieces.append(vals[-1] + np.arange(1, n + 1, dtype=np.int64) * step)

        if not pieces:
            return GapResult(empty, interval, inferred, start, cutoff, end)

        missing_ns = np.unique(np.concatenate(pieces))
        keep = missing_ns <= cutoff.value
        if start is not None:
            keep &= missing_ns >= start.value
        missing = pd.to_datetime(missing_ns[keep], unit="ns", utc=True)
        return GapResult(missing, interval, inferred, start, cutoff, end)

    def __repr__(self) -> str:
        parts = []
        for attr in ("expected_interval", "gap_factor", "window_start", "window_end", "tail_grace", "now"):
            val = getattr(self, attr)
            if val is not None:
                parts.append(f"{attr}={str(val)!r}" if not isinstance(val, float) else f"{attr}={val}")
        parts.append(f"level={self.level!r}")
        return f"GapRule({', '.join(parts)})"
