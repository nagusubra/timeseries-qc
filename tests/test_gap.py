"""Tests for missing-timestamp (completeness) detection — GapRule & check() kwargs."""

from __future__ import annotations

import warnings

import numpy as np
import pandas as pd
import pytest

import tsqc
from tsqc import CustomRule, FlatlineRule, GapRule, NullRule

# Incident setup: window Day1 00:00 -> Day2 15:00, now Day2 15:16, grace 2h.
DAY1 = "2026-03-01 00:00"
DAY2_END = "2026-03-02 15:00"
NOW = "2026-03-02 15:16"
LATER = "2030-01-01"  # default "now" for tests whose data is not near NOW


def _frame(times, tag="TAG-A", seed=0) -> pd.DataFrame:
    times = pd.DatetimeIndex(times)
    vals = np.random.default_rng(seed).normal(100.0, 5.0, len(times))
    return pd.DataFrame({"timestamp": times, "tag_name": tag, "value": vals})


def _minutes(start, end, freq="1min", tz=None):
    return pd.date_range(start, end, freq=freq, tz=tz)


def _missing(result) -> pd.DataFrame:
    return result.df[result.df["missing_timestamp"]]


def _check(df, **kw):
    kw.setdefault("assume_tz", "UTC")
    kw.setdefault("now", LATER)
    with warnings.catch_warnings():
        warnings.simplefilter("ignore", UserWarning)
        return tsqc.check(df, **kw)


# --------------------------------------------------------------------------- #
#  The incident and the core gap shapes
# --------------------------------------------------------------------------- #


class TestGapShapes:
    def test_trailing_gap_incident(self):
        df = _frame(_minutes(DAY1, "2026-03-02 08:00"))
        assert len(df) == 1921
        rules = [NullRule(), FlatlineRule(window="1h"), CustomRule(lambda s: s < 0, name="neg")]
        r = _check(
            df, rules=rules, window_start=DAY1, window_end=DAY2_END, tail_grace="2h",
            expected_interval="infer", now=NOW,
        )
        miss = _missing(r)
        assert len(miss) == 300
        assert miss["timestamp"].min() == pd.Timestamp("2026-03-02 08:01", tz="UTC")
        assert miss["timestamp"].max() == pd.Timestamp("2026-03-02 13:00", tz="UTC")
        assert (miss["quality"] == "bad").all()
        assert (miss["quality_reasons"] == "missing timestamp").all()
        assert miss["value"].isna().all()
        assert (miss["tag_name"] == "TAG-A").all()

        s = r.summary().iloc[0]
        assert s["n_bad"] == 300 and s["n_missing_ts"] == 300
        assert s["expected_rows"] == 2221
        assert s["expected_interval"] == pd.Timedelta("1min")
        assert s["last_ts"] == pd.Timestamp("2026-03-02 08:00", tz="UTC")
        assert s["first_ts"] == pd.Timestamp(DAY1, tz="UTC")

        issues = r.issue_summary()
        assert len(issues) == 1
        row = issues.iloc[0]
        assert row["status"] == "bad" and row["n_rows_with_issues"] == 300
        assert pd.Timestamp(row["issue_start_time"]) == pd.Timestamp("2026-03-02 08:01", tz="UTC")
        assert row["totalDuration_hours"] == pytest.approx(5.0)
        assert row["reasons"] == "missing timestamp"

    def test_without_gap_detection_incident_is_silent(self):
        """Regression baseline: the old behaviour misses the outage entirely."""
        df = _frame(_minutes(DAY1, "2026-03-02 08:00"))
        r = tsqc.check(df, rules=[NullRule()], assume_tz="UTC")
        assert r.issue_summary().empty
        assert "missing_timestamp" not in r.df.columns
        assert "n_missing_ts" not in r.summary().columns

    def test_interior_gap(self):
        times = _minutes(DAY1, "2026-03-01 06:00")
        gap = (times >= "2026-03-01 02:00") & (times < "2026-03-01 02:30")
        r = _check(_frame(times[~gap]), rules=[NullRule()], expected_interval="1min")
        miss = _missing(r)
        assert len(miss) == 30
        assert miss["timestamp"].min() == pd.Timestamp("2026-03-01 02:00", tz="UTC")
        assert miss["timestamp"].max() == pd.Timestamp("2026-03-01 02:29", tz="UTC")
        issues = r.issue_summary()
        assert len(issues) == 1
        assert pd.Timestamp(issues.iloc[0]["issue_start_time"]) == pd.Timestamp("2026-03-01 02:00", tz="UTC")
        assert pd.Timestamp(issues.iloc[0]["issue_end_time"]) == pd.Timestamp("2026-03-01 02:30", tz="UTC")
        assert issues.iloc[0]["totalDuration_hours"] == pytest.approx(0.5)

    def test_interior_gap_rows_spliced_in_time_order(self):
        times = _minutes(DAY1, "2026-03-01 01:00")
        r = _check(_frame(times.delete(slice(10, 15))), rules=[NullRule()], expected_interval="1min")
        assert r.df["timestamp"].is_monotonic_increasing
        assert len(r.df) == len(times)

    def test_leading_gap(self):
        df = _frame(_minutes("2026-03-01 01:00", "2026-03-01 06:00"))
        r = _check(df, rules=[NullRule()], window_start=DAY1, window_end="2026-03-01 06:00")
        miss = _missing(r)
        assert len(miss) == 60
        assert miss["timestamp"].min() == pd.Timestamp(DAY1, tz="UTC")
        assert miss["timestamp"].max() == pd.Timestamp("2026-03-01 00:59", tz="UTC")
        assert r.df["timestamp"].is_monotonic_increasing

    def test_zero_rows_single_tag(self):
        empty = pd.DataFrame({"timestamp": pd.DatetimeIndex([], tz="UTC"), "value": []})
        r = _check(
            empty, tag_col=None, rules=[NullRule()], window_start=DAY1, window_end=DAY2_END,
            tail_grace="2h", expected_interval="1min",
        )
        assert len(r.df) == 2221
        assert r.df["missing_timestamp"].all()
        assert (r.df["quality"] == "bad").all()
        assert r.summary().iloc[0]["n_missing_ts"] == 2221
        assert len(r.issue_summary()) == 1

    def test_zero_rows_expected_tag(self):
        df = _frame(_minutes(DAY1, DAY2_END), tag="TAG-OK")
        r = _check(
            df, rules=[NullRule()], window_start=DAY1, window_end=DAY2_END, tail_grace="2h",
            expected_tags=["TAG-OK", "TAG-A"],
        )
        summ = r.summary().set_index("tag_name")
        assert summ.loc["TAG-A", "n_missing_ts"] == 2221
        assert summ.loc["TAG-A", "pct_missing_ts"] == 100.0
        assert pd.isna(summ.loc["TAG-A", "first_ts"])
        assert summ.loc["TAG-OK", "n_missing_ts"] == 0
        r.plot()  # must not crash

    def test_zero_rows_without_window_warns(self):
        df = _frame(_minutes(DAY1, "2026-03-01 01:00"), tag="TAG-OK")
        with pytest.warns(UserWarning, match="TAG-A"):
            tsqc.check(df, assume_tz="UTC", rules=[NullRule()], expected_tags=["TAG-OK", "TAG-A"])

    def test_complete_data_inserts_nothing(self):
        df = _frame(_minutes(DAY1, DAY2_END))
        r = _check(df, rules=[NullRule()], window_start=DAY1, window_end=DAY2_END, tail_grace="2h")
        assert not r.df["missing_timestamp"].any()
        assert len(r.df) == len(df)

    def test_15min_inferred(self):
        df = _frame(_minutes(DAY1, DAY2_END, freq="15min"))
        r = _check(df, rules=[NullRule()], window_start=DAY1, window_end=DAY2_END, expected_interval="infer")
        assert not r.df["missing_timestamp"].any()
        assert r.summary().iloc[0]["expected_interval"] == pd.Timedelta("15min")

    def test_trailing_gap_shorter_than_grace_not_flagged(self):
        df = _frame(_minutes(DAY1, "2026-03-02 14:00"))
        r = _check(df, rules=[NullRule()], window_start=DAY1, window_end=DAY2_END, tail_grace="2h")
        assert not r.df["missing_timestamp"].any()

    def test_window_in_future_checks_nothing(self):
        df = _frame(_minutes(DAY1, "2026-03-01 01:00"))
        r = _check(
            df, rules=[NullRule()], window_start="2026-03-02 14:00", window_end="2026-03-03 00:00",
            tail_grace="2h", now=NOW,
        )
        assert not r.df["missing_timestamp"].any()

    def test_no_window_end_means_no_trailing_detection(self):
        df = _frame(_minutes(DAY1, "2026-03-01 06:00"))
        r = _check(df, rules=[NullRule()], expected_interval="1min")
        assert not r.df["missing_timestamp"].any()

    def test_real_rows_unchanged(self):
        times = _minutes(DAY1, "2026-03-01 06:00")
        df = _frame(times.delete(slice(100, 160)))
        df.loc[5, "value"] = np.nan
        df.loc[200:300, "value"] = 42.0
        rules = [NullRule(), FlatlineRule(window="30min")]
        base = tsqc.check(df, rules=rules, assume_tz="UTC")
        gap = _check(df, rules=rules, expected_interval="1min")
        real = gap.df[~gap.df["missing_timestamp"]].drop(columns="missing_timestamp")
        pd.testing.assert_frame_equal(real, base.df)


# --------------------------------------------------------------------------- #
#  Time zones, duplicates, off-grid samples
# --------------------------------------------------------------------------- #


class TestGapTimeHandling:
    def test_naive_with_assume_tz(self):
        times = _minutes(DAY1, "2026-03-01 06:00").delete(slice(60, 90))
        r = _check(_frame(times), rules=[NullRule()], assume_tz="America/Chicago", expected_interval="1min")
        miss = _missing(r)
        assert len(miss) == 30
        assert str(miss["timestamp"].dt.tz) == "America/Chicago"
        assert miss["timestamp"].min() == pd.Timestamp("2026-03-01 01:00", tz="America/Chicago")

    def test_tz_aware_input(self):
        times = _minutes(DAY1, "2026-03-01 06:00", tz="Asia/Kolkata").delete(slice(60, 90))
        r = _check(_frame(times), rules=[NullRule()], assume_tz=None, window_start=DAY1,
                   window_end="2026-03-01 06:00")
        assert len(_missing(r)) == 30

    @pytest.mark.parametrize(
        "tz, start, end",
        [
            ("America/Chicago", "2026-03-08 00:00", "2026-03-08 06:00"),  # spring forward
            ("America/Chicago", "2026-11-01 00:00", "2026-11-01 04:00"),  # fall back
            ("Asia/Almaty", "2024-02-29 20:00", "2024-03-01 04:00"),  # UTC+6 -> UTC+5 (2024)
            ("America/Mexico_City", "2022-10-30 00:00", "2022-10-30 04:00"),  # last DST ever
        ],
    )
    def test_dst_and_offset_changes_create_no_false_gaps(self, tz, start, end):
        start_l = pd.Timestamp(start, tz=tz)
        end_l = pd.Timestamp(end, tz=tz)
        times = pd.date_range(start_l.tz_convert("UTC"), end_l.tz_convert("UTC"), freq="1min").tz_convert(tz)
        r = _check(_frame(times), rules=[NullRule()], assume_tz=None, window_start=start_l, window_end=end_l)
        assert not r.df["missing_timestamp"].any()

    def test_dst_gap_counted_in_real_time(self):
        """An outage spanning the spring-forward jump is counted in elapsed minutes."""
        tz = "America/Chicago"
        times = pd.date_range("2026-03-08 06:00", "2026-03-08 10:00", freq="1min", tz="UTC").tz_convert(tz)
        # Drop 01:30 CST .. 03:29 CDT local == 07:30 .. 08:29 UTC (60 real minutes)
        utc = times.tz_convert("UTC")
        keep = ~((utc >= "2026-03-08 07:30") & (utc < "2026-03-08 08:30"))
        r = _check(_frame(times[keep]), rules=[NullRule()], assume_tz=None, expected_interval="1min")
        assert len(_missing(r)) == 60

    def test_naive_fall_back_not_double_counted(self):
        """Naive wall-clock data across fall-back: ambiguous rows become NaT (null),
        but their hour must not also be reported as missing timestamps."""
        tz = "America/Chicago"
        local = pd.date_range("2026-11-01 00:00", "2026-11-01 03:00", freq="1min", tz=tz)
        naive = local.tz_localize(None).drop_duplicates()
        r = _check(_frame(naive), rules=[NullRule()], assume_tz=tz, expected_interval="1min")
        assert not r.df["missing_timestamp"].any()
        s = r.summary().iloc[0]
        assert s["expected_rows"] == s["total_rows"] == len(naive)

    def test_duplicates_no_false_gaps(self):
        times = _minutes(DAY1, "2026-03-01 02:00")
        times = times.append(times[::7]).sort_values()
        r = _check(_frame(times), rules=[NullRule()], window_start=DAY1, window_end="2026-03-01 02:00")
        assert not r.df["missing_timestamp"].any()
        assert r.summary().iloc[0]["expected_interval"] == pd.Timedelta("1min")

    def test_off_grid_timestamps_no_false_gaps(self):
        times = _minutes("2026-03-01 00:00:30", "2026-03-01 06:00:30")
        r = _check(_frame(times), rules=[NullRule()], window_start=DAY1, window_end="2026-03-01 06:01",
                   expected_interval="1min")
        assert not r.df["missing_timestamp"].any()

    def test_jitter_no_false_gaps_and_real_gap_found(self):
        rng = np.random.default_rng(1)
        times = _minutes(DAY1, "2026-03-01 06:00")
        jitter = pd.to_timedelta(rng.integers(-15, 16, len(times)), unit="s")
        times = (times + jitter).delete(slice(100, 110))
        r = _check(_frame(times), rules=[NullRule()], expected_interval="infer")
        assert len(_missing(r)) == 10

    def test_check_timestamps_ignores_inserted_rows(self):
        times = _minutes(DAY1, "2026-03-01 02:00").delete(slice(30, 40))
        r = _check(_frame(times), rules=[NullRule()], expected_interval="1min")
        ts = r.check_timestamps()
        gaps = ts[ts["issue_type"] == "gap"]
        assert len(gaps) == 1


# --------------------------------------------------------------------------- #
#  Interaction with other rules, config, modes
# --------------------------------------------------------------------------- #


class TestGapIntegration:
    def test_flatline_runs_split_by_gap(self):
        times = _minutes(DAY1, "2026-03-01 06:00")
        df = _frame(times)
        df.loc[(times >= "2026-03-01 01:00") & (times < "2026-03-01 05:00"), "value"] = 7.0
        df = df[~((times >= "2026-03-01 02:00") & (times < "2026-03-01 03:00"))].reset_index(drop=True)
        r = _check(df, rules=[FlatlineRule(window="30min")], expected_interval="1min")
        issues = r.issue_summary()
        kinds = [k.split(" @")[0] for k in issues["reasons"]]
        # flatline before the gap, the gap itself, flatline after — never one joined run
        assert kinds.count("missing timestamp") == 1
        assert kinds.count("flatline") == 2
        gap_row = issues[issues["reasons"] == "missing timestamp"].iloc[0]
        assert gap_row["n_rows_with_issues"] == 60

    def test_gap_rule_in_rules_list(self):
        times = _minutes(DAY1, "2026-03-01 02:00").delete(slice(30, 40))
        r = _check(_frame(times), rules=[NullRule(), GapRule(expected_interval="1min", level="sus")])
        miss = _missing(r)
        assert len(miss) == 10 and (miss["quality"] == "sus").all()

    def test_rule_level_overrides_call_level(self):
        times = _minutes(DAY1, "2026-03-01 02:00").delete(slice(30, 40))
        r = _check(_frame(times), rules=[GapRule(gap_factor=20)], gap_factor=1.5, expected_interval="1min")
        assert not r.df["missing_timestamp"].any()

    def test_yaml_gap_rule_per_tag(self, tmp_path):
        p = tmp_path / "rules.yaml"
        p.write_text(
            "default_rules:\n"
            "  - check: null\n"
            "    level: bad\n"
            "tag_rules:\n"
            "  'TAG-A':\n"
            "    - check: gap\n"
            "      expected_interval: 1min\n"
            "      gap_factor: 1.5\n",
            encoding="utf-8",
        )
        times = _minutes(DAY1, "2026-03-01 02:00").delete(slice(30, 40))
        df = pd.concat([_frame(times), _frame(times, tag="TAG-B")], ignore_index=True)
        r = _check(df, rules=str(p))
        summ = r.summary().set_index("tag_name")
        assert summ.loc["TAG-A", "n_missing_ts"] == 10
        assert summ.loc["TAG-B", "n_missing_ts"] == 0
        # call-level kwargs fill in what the YAML rule leaves unset, and enable all tags
        r2 = _check(df, rules=str(p), window_start=DAY1, window_end="2026-03-01 03:00")
        summ2 = r2.summary().set_index("tag_name")
        assert summ2.loc["TAG-A", "n_missing_ts"] == 70
        assert summ2.loc["TAG-B", "n_missing_ts"] == 70

    def test_yaml_gap_defaults_to_bad_and_validates(self, tmp_path):
        from tsqc.config.yaml_parser import parse_yaml_rules

        p = tmp_path / "r.yaml"
        p.write_text("default_rules:\n  - check: gap\n", encoding="utf-8")
        rule = parse_yaml_rules(str(p))["default"][0]
        assert isinstance(rule, GapRule) and rule.level == "bad"
        p.write_text("default_rules:\n  - check: gap\n    gap_factor: 0.5\n", encoding="utf-8")
        with pytest.raises(ValueError, match="gap_factor"):
            parse_yaml_rules(str(p))

    def test_exclusive_quality_mode_still_detects_gaps(self):
        times = _minutes(DAY1, "2026-03-01 02:00").delete(slice(30, 40))
        df = _frame(times)
        df["status"] = 0
        r = _check(df, external_quality_col="status", quality_mode="exclusive",
                   quality_map={0: "good"}, expected_interval="1min")
        miss = _missing(r)
        assert len(miss) == 10 and (miss["quality"] == "bad").all()

    def test_plot_has_missing_legend(self):
        times = _minutes(DAY1, "2026-03-01 02:00").delete(slice(30, 40))
        r = _check(_frame(times), rules=[NullRule()], expected_interval="1min")
        fig = r.plot(missing_color="#AA0000")
        names = [t.name for t in fig.data]
        assert "missing timestamp" in names
        trace = fig.data[names.index("missing timestamp")]
        assert trace.marker.color == "#AA0000"

    def test_export_report(self, tmp_path):
        times = _minutes(DAY1, "2026-03-01 02:00").delete(slice(30, 40))
        r = _check(_frame(times), rules=[NullRule()], expected_interval="1min")
        out = tmp_path / "report.html"
        r.export_report(str(out))
        assert "missing timestamp" in out.read_text(encoding="utf-8")

    def test_low_completeness_warning(self):
        df = _frame(_minutes(DAY1, "2026-03-01 02:00"))
        with pytest.warns(UserWarning, match="less than 50%"):
            tsqc.check(df, assume_tz="UTC", rules=[NullRule()], window_start=DAY1,
                       window_end="2026-03-01 12:00", now=NOW)

    def test_missing_col_name_conflict(self):
        times = _minutes(DAY1, "2026-03-01 02:00").delete(slice(30, 40))
        df = _frame(times)
        df["missing_timestamp"] = "user data"
        with pytest.warns(UserWarning, match="qc_missing_timestamp"):
            r = tsqc.check(df, assume_tz="UTC", rules=[NullRule()], expected_interval="1min", now=NOW)
        assert r.df["qc_missing_timestamp"].sum() == 10
        assert (r.df.loc[~r.df["qc_missing_timestamp"], "missing_timestamp"] == "user data").all()
        assert r.summary().iloc[0]["n_missing_ts"] == 10

    def test_multi_tag_independent(self):
        a = _minutes(DAY1, "2026-03-01 02:00").delete(slice(30, 40))
        b = _minutes(DAY1, "2026-03-01 02:00", freq="5min")
        df = pd.concat([_frame(a), _frame(b, tag="TAG-B")], ignore_index=True)
        r = _check(df, rules=[NullRule()], expected_interval="infer")
        summ = r.summary().set_index("tag_name")
        assert summ.loc["TAG-A", "n_missing_ts"] == 10
        assert summ.loc["TAG-B", "n_missing_ts"] == 0
        assert summ.loc["TAG-B", "expected_interval"] == pd.Timedelta("5min")
        assert r.df.loc[r.df["missing_timestamp"], "tag_name"].eq("TAG-A").all()

    @pytest.mark.parametrize(
        "kwargs",
        [
            {"gap_factor": 1.0},
            {"expected_interval": "0min"},
            {"expected_interval": "banana"},
            {"tail_grace": "-1h"},
            {"window_start": "not a date"},
            {"window_start": "2026-03-02", "window_end": "2026-03-01"},
        ],
    )
    def test_invalid_settings(self, kwargs):
        df = _frame(_minutes(DAY1, "2026-03-01 01:00"))
        with pytest.raises(ValueError):
            tsqc.check(df, assume_tz="UTC", now=NOW, **kwargs)


class TestGapRuleUnit:
    def test_find_missing_direct(self):
        rule = GapRule(expected_interval="1min", window_start=DAY1, window_end="2026-03-01 00:10", now=NOW)
        ts = pd.DatetimeIndex(["2026-03-01 00:02", "2026-03-01 00:03", "2026-03-01 00:07"], tz="UTC")
        res = rule.find_missing(ts)
        got = [t.strftime("%H:%M") for t in res.missing]
        assert got == ["00:00", "00:01", "00:04", "00:05", "00:06", "00:08", "00:09", "00:10"]

    def test_infer_fallback_with_few_samples(self):
        rule = GapRule(default_interval="5min", now=NOW)
        res = rule.find_missing(pd.DatetimeIndex(["2026-03-01 00:00", "2026-03-01 00:30"], tz="UTC"))
        assert res.interval == pd.Timedelta("5min") and res.interval_inferred
        assert len(res.missing) == 5

    def test_check_never_flags_existing_rows(self):
        s = pd.Series([1.0, np.nan])
        assert not GapRule().check(s).any()


class TestGapEdgeCases:
    """Input-shape and boundary cases guarding future refactors (#81)."""

    BASE_TIMES = _minutes(DAY1, "2026-03-01 00:59").delete(slice(20, 30))  # 10 missing

    def _run(self, df=None, **kw):
        kw.setdefault("rules", [NullRule()])
        kw.setdefault("expected_interval", "1min")
        return _check(_frame(self.BASE_TIMES) if df is None else df, **kw)

    def test_expected_rows_counts_only_window(self):
        r = self._run(window_start="2026-03-01 00:10", window_end="2026-03-01 00:40")
        s = r.summary().iloc[0]
        assert s["n_missing_ts"] == 10
        assert s["expected_rows"] == 31  # 00:10..00:40 inclusive
        assert s["total_rows"] == 60  # real rows outside the window are kept
        assert s["pct_missing_ts"] == pytest.approx(round(100 * 10 / 31, 2))

    def test_rows_in_grace_period_count_as_received(self):
        df = _frame(_minutes(DAY1, DAY2_END))
        r = _check(df, rules=[NullRule()], window_start=DAY1, window_end=DAY2_END, tail_grace="2h", now=NOW)
        s = r.summary().iloc[0]
        assert s["n_missing_ts"] == 0 and s["expected_rows"] == 2341

    @pytest.mark.parametrize(
        "index",
        [
            pd.Index([f"r{i}" for i in range(50)]),
            pd.MultiIndex.from_arrays([range(50), range(50)]),
        ],
        ids=["string", "multiindex"],
    )
    def test_non_integer_index_reset(self, index):
        df = _frame(self.BASE_TIMES).set_index(index)
        r = self._run(df)
        assert pd.api.types.is_integer_dtype(r.df.index.dtype)
        assert sorted(r.df.index) == list(range(60))  # 0..49 real (reset), 50..59 inserted

    def test_shuffled_input_keeps_real_row_order(self):
        df = _frame(self.BASE_TIMES).sample(frac=1, random_state=3)
        r = self._run(df)
        real = r.df[~r.df["missing_timestamp"]]
        assert list(real.index) == list(df.index)
        assert r.df.index[~r.df["missing_timestamp"]].is_unique and r.df.index.is_unique
        # each inserted row follows the real row that precedes it in time
        pos = np.flatnonzero(r.df["missing_timestamp"].to_numpy())
        assert r.df["timestamp"].iloc[pos[0] - 1] == pd.Timestamp("2026-03-01 00:19", tz="UTC")

    def test_categorical_tag_and_int_values(self):
        df = _frame(self.BASE_TIMES)
        df["tag_name"] = df["tag_name"].astype("category")
        df["value"] = np.arange(len(df))
        r = self._run(df)
        miss = _missing(r)
        assert len(miss) == 10 and miss["value"].isna().all()
        assert (miss["tag_name"].astype(str) == "TAG-A").all()

    def test_string_timestamps(self):
        df = _frame(self.BASE_TIMES)
        df["timestamp"] = df["timestamp"].dt.strftime("%Y-%m-%d %H:%M:%S")
        assert len(_missing(self._run(df))) == 10

    def test_default_rules_with_gap_kwargs(self):
        r = self._run(rules=None)
        assert len(_missing(r)) == 10

    def test_sus_gap_combined_with_external_quality(self):
        df = _frame(self.BASE_TIMES)
        df["st"] = 0
        r = self._run(df, rules=[NullRule(), GapRule(level="sus")], external_quality_col="st",
                      quality_map={0: "good"})
        assert (_missing(r)["quality"] == "sus").all()

    def test_tz_aware_bounds_on_naive_data(self):
        r = self._run(assume_tz="America/Chicago",
                      window_start=pd.Timestamp("2026-03-01 06:00", tz="UTC"),  # == 00:00 CST
                      window_end=pd.Timestamp("2026-03-01 06:59", tz="UTC"))
        assert len(_missing(r)) == 10

    def test_ambiguous_naive_bound_raises(self):
        with pytest.raises(ValueError, match="ambiguous or does not exist"):
            self._run(assume_tz="America/Chicago", window_start="2026-11-01 01:30")

    def test_expected_tags_requires_tag_col(self):
        df = _frame(self.BASE_TIMES).drop(columns="tag_name")
        with pytest.raises(ValueError, match="expected_tags requires tag_col"):
            self._run(df, tag_col=None, expected_tags=["TAG-A"])

    def test_single_row_uses_default_interval(self):
        df = _frame(pd.DatetimeIndex([DAY1]))
        r = _check(df, rules=[GapRule(default_interval="2min")], window_start=DAY1,
                   window_end="2026-03-01 00:10")
        assert len(_missing(r)) == 5  # 00:02, 00:04, ... 00:10

    @pytest.mark.parametrize("step_s, expected", [(89, 0), (90, 0), (91, 1), (120, 1), (180, 2)])
    def test_gap_factor_boundary_is_strict(self, step_s, expected):
        times = _minutes(DAY1, "2026-03-01 00:10")
        later = _minutes("2026-03-01 00:10", "2026-03-01 00:20") + pd.Timedelta(seconds=step_s - 60)
        df = _frame(times.append(later[1:]))
        assert len(_missing(self._run(df))) == expected

    def test_deterministic_with_now(self):
        a = self._run(window_start=DAY1, window_end="2026-03-01 02:00", tail_grace="30min", now=NOW)
        b = self._run(window_start=DAY1, window_end="2026-03-01 02:00", tail_grace="30min", now=NOW)
        pd.testing.assert_frame_equal(a.df, b.df)
        assert len(_missing(a)) == 10 + 31  # interior + trailing 01:00..01:30 (02:00 - 30min grace)

    def test_last_gap_rule_wins_in_yaml(self, tmp_path):
        p = tmp_path / "r.yaml"
        p.write_text(
            "default_rules:\n  - check: gap\n    gap_factor: 50\n"
            "tag_rules:\n  'TAG-*':\n    - check: gap\n      gap_factor: 1.5\n",
            encoding="utf-8",
        )
        r = _check(_frame(self.BASE_TIMES), rules=str(p), expected_interval="1min")
        assert len(_missing(r)) == 10
