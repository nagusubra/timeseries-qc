"""Build the Plotly quality timeline figure."""

from __future__ import annotations

import pandas as pd
import plotly.graph_objects as go

_COLOR_MAP = {
    "good": "#008000",
    "sus": "#FFFF00",
    "bad": "#FF0000",
}

# Draw bad first so good segments render on top when segments overlap at borders
_QUALITY_ORDER = ["bad", "sus", "good"]

MISSING_LABEL = "missing timestamp"


def _bar_trace(sub: pd.DataFrame, name: str, color: str, pattern: dict | None = None) -> go.Bar:
    duration_ms = ((sub["end"] - sub["start"]).dt.total_seconds() * 1000).astype(int).tolist()
    marker: dict = {"color": color}
    if pattern is not None:
        marker["pattern"] = pattern
    return go.Bar(
        x=duration_ms,
        y=sub["tag_name"].astype(str).tolist(),
        base=[ts.isoformat() for ts in sub["start"]],
        orientation="h",
        marker=marker,
        hovertext=sub["hover"].tolist(),
        hoverinfo="text",
        name=name,
        legendgroup=name,
        showlegend=True,
        opacity=0.85,
        width=0.5,
        offsetgroup=name,
    )


def _human_duration(seconds: float) -> str:
    """Convert seconds to a human-readable string like '2h 15m' or '45s'."""
    if pd.isna(seconds):
        return "unknown"
    seconds = max(0, int(seconds))
    hours, rem = divmod(seconds, 3600)
    minutes, secs = divmod(rem, 60)
    parts = []
    if hours:
        parts.append(f"{hours}h")
    if minutes:
        parts.append(f"{minutes}m")
    if secs or not parts:
        parts.append(f"{secs}s")
    return " ".join(parts)


def build_timeline_figure(
    segments: pd.DataFrame,
    summary: pd.DataFrame | None = None,
    title: str = "Data Quality Timeline",
    height: int = 400,
    display_tz: str = "UTC",
    missing_color: str = "#FF0000",
) -> go.Figure:
    """Build a Plotly Gantt-style quality timeline figure.

    Args:
        segments: Output of encode_quality_runs() — columns: tag_name, quality,
                  start, end, duration_seconds (+ optional "missing").
        summary: Per-tag summary DataFrame (from QCResult.summary()). Used for
                 Y-axis ordering (worst-first). If None, tags ordered by appearance.
        title: Figure title.
        height: Base figure height in px. Auto-scales +30px per tag beyond 10.
        missing_color: Colour of missing-timestamp segments (segments with
                 ``missing == True``), drawn hatched in their own legend entry.

    Returns:
        plotly.graph_objects.Figure
    """
    if not segments.empty:
        # Segments of rows with NaT timestamps (see encode_quality_runs) have no
        # position on the time axis; they still appear in issue_summary().
        segments = segments[segments["start"].notna() & segments["end"].notna()]
    if segments.empty:
        return go.Figure(layout=go.Layout(title=title))

    # Determine tag order (worst-first by pct_bad)
    if summary is not None and not summary.empty:
        tag_order = list(summary.sort_values("pct_bad", ascending=False)["tag_name"])
    else:
        # Derive ordering from segment quality severity without a full summary pass
        severity = {"bad": 2, "sus": 1, "good": 0}
        worst = (
            segments.assign(_sev=segments["quality"].map(severity))
            .groupby("tag_name")["_sev"]
            .max()
            .sort_values(ascending=False)
        )
        tag_order = list(worst.index)

    present_tags = set(segments["tag_name"].unique())
    tag_order = [t for t in tag_order if t in present_tags]

    n_tags = len(tag_order)
    auto_height = height + max(0, n_tags - 10) * 30

    # Build hover text
    segments = segments.copy()
    segments["duration_str"] = segments["duration_seconds"].map(_human_duration)
    segments["hover"] = (
        "<b>" + segments["tag_name"].astype(str) + "</b><br>"
        + "Quality: " + segments["quality"].astype(str) + "<br>"
        + "Start: " + segments["start"].astype(str) + "<br>"
        + "End: " + segments["end"].astype(str) + "<br>"
        + "Duration: " + segments["duration_str"]
    )

    # Append "Reason: ..." for non-good segments that have reasons
    if "reasons" in segments.columns:
        cause_mask = segments["reasons"].astype(str).str.len() > 0
        segments.loc[cause_mask, "hover"] = (
            segments.loc[cause_mask, "hover"]
            + "<br>Reason: "
            + segments.loc[cause_mask, "reasons"].astype(str)
        )

    fig = go.Figure()

    if "missing" in segments.columns:
        missing_mask = segments["missing"].astype(bool)
        missing_segs = segments[missing_mask]
        segments = segments[~missing_mask]
    else:
        missing_segs = segments.iloc[0:0]

    # One trace per quality level with array-valued x/base (not one trace per segment).
    for quality_level in _QUALITY_ORDER:
        sub = segments[segments["quality"] == quality_level]
        if sub.empty:
            continue

        fig.add_trace(_bar_trace(sub, name=quality_level, color=_COLOR_MAP[quality_level]))

    if not missing_segs.empty:
        fig.add_trace(
            _bar_trace(
                missing_segs,
                name=MISSING_LABEL,
                color=missing_color,
                pattern=dict(shape="/", fgcolor="#FFFFFF", size=6, solidity=0.3),
            )
        )

    fig.update_layout(
        title=title,
        height=auto_height + 60,  # extra room for range slider
        xaxis=dict(
            type="date",
            rangeslider=dict(visible=True, thickness=0.06),
            rangeselector=dict(
                buttons=[
                    dict(count=1, label="1d", step="day", stepmode="backward"),
                    dict(count=7, label="1w", step="day", stepmode="backward"),
                    dict(count=1, label="1m", step="month", stepmode="backward"),
                    dict(step="all", label="All"),
                ],
                bgcolor="#f0f0f0",
                activecolor="#cccccc",
            ),
        ),
        yaxis=dict(
            title="Tag",
            categoryorder="array",
            categoryarray=list(reversed(tag_order)),
        ),
        barmode="overlay",
        legend=dict(title="Quality"),
        showlegend=True,
    )

    return fig
