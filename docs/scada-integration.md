---
title: SCADA Integration — timeseries-qc
description: Integrate timeseries-qc with SCADA historians (OSIsoft PI, Wonderware, Ignition) including external quality columns and timezone handling.
---

# SCADA Integration

!!! abstract "TL;DR"
    Extract historian data to a DataFrame with `timestamp`, `tag_name`, and `value`, pass `assume_tz` for wall-clock-naive timestamps, and optionally map status codes with `external_quality_col` + `quality_map`. Use `quality_mode="combined"` to merge historian codes with internal rules, or `"exclusive"` to trust the historian alone.

`timeseries-qc` fits into SCADA data pipelines for automated quality monitoring without replacing the historian.

## Data Pipeline Integration

1. **Extract** data from SCADA historian (OSIsoft PI, Wonderware, Ignition, etc.)
2. **Transform** data into the expected DataFrame format (`timestamp`, `tag_name`, `value`)
3. **Check** quality with `tsqc.check()`
4. **Report** via `result.export_report()` or store `result.df` back to the historian / data lake

## CSV-Based Integration

Many SCADA systems can export data as CSV. Load and check with:

```python
import pandas as pd
import tsqc

df = pd.read_csv("export.csv", parse_dates=["timestamp"])
result = tsqc.check(df, rules="plant_rules.yaml", assume_tz="UTC")
print(result.summary())
result.export_report("scada_qc.html")
```

## Database Integration

For SCADA systems with SQL access:

```python
import pandas as pd
import tsqc
from sqlalchemy import create_engine

engine = create_engine("postgresql://user:pass@host:5432/scada")
query = """
SELECT timestamp, tag_name, value
FROM measurements
WHERE timestamp >= NOW() - INTERVAL '7 days'
"""
df = pd.read_sql(query, engine)
result = tsqc.check(df, assume_tz="UTC")
```

## OSIsoft PI and historian quality codes

For OSIsoft PI systems, use the PI Web API (or CSV export) to fetch values **and** status codes, then pass the status column through:

```python
result = tsqc.check(
    df,
    rules="pi_rules.yaml",
    external_quality_col="pi_quality",
    quality_mode="combined",  # or "exclusive"
    assume_tz="America/Chicago",
)
```

| Mode | Behavior |
|------|----------|
| `exclusive` | External quality only; internal rules skipped |
| `combined` | External + internal, worst-wins |
| `none` | Internal only; ignores the external column |

Unmapped codes become `bad` with reason `source_data_quality: <value>`. Full walkthrough: [OSIsoft PI Export tutorial](tutorials/osisoft-pi-export.md).

Sketch with PI Web API:

```python
from piwebapi.pi_web_api_client import PIWebApiClient

client = PIWebApiClient("https://pisrvr/piwebapi", auth=("user", "pass"))
# Fetch recorded values + status → DataFrame with timestamp, tag_name, value, pi_quality
# Then pass to tsqc.check(...) as above
```

## Timezone handling

Most industrial historians (Aspen IP21, OSIsoft PI, Wonderware, GE Historian) return timestamps as local wall-clock time with no timezone attached. When working with such data:

1. Pass the source timezone via `assume_tz` (e.g., `assume_tz="America/Edmonton"`).
2. The library normalises to UTC internally for consistent rule evaluation.
3. **All output** — `result.df`, `result.plot()`, `issue_summary()`, `check_timestamps()` — displays timestamps in the original source timezone automatically.
4. If your timestamps are already tz-aware (e.g., ISO 8601 with offset), `assume_tz` is optional.

## Detecting outages that show up as missing rows

Many historians do **not** return NaN rows when a tag stops reporting. A sampled/interpolated query simply returns **fewer rows**: the series ends early or skips a stretch. Value rules such as `NullRule` only score rows that exist, so without gap detection such an outage reports **100% good** and alerting never fires.

Example: a 1-minute flow tag is queried for 39 h (Day 1 00:00 → Day 2 15:00), but the tag stopped reporting at Day 2 08:00:

```python
import tsqc
from tsqc import NullRule, FlatlineRule

result = tsqc.check(
    df,                                   # 1,921 rows, last sample Day 2 08:00, no NaN
    rules=[NullRule(), FlatlineRule(window="1h")],
    assume_tz="America/Edmonton",
    window_start="2026-03-01 00:00",      # the window you queried
    window_end="2026-03-02 15:00",
    tail_grace="2h",                      # allow for normal ingestion latency
    expected_interval="infer",            # median step per tag (1 min here)
    expected_tags=["TAG-A", "TAG-B"],     # tags that returned zero rows are flagged too
)

result.summary()[["tag_name", "expected_rows", "n_missing_ts", "pct_missing_ts", "last_ts"]]
#   tag_name  expected_rows  n_missing_ts  pct_missing_ts                    last_ts
#      TAG-A           2221           300           13.51  2026-03-02 08:00:00-07:00

result.issue_summary()
#   TAG-A  2026-03-02T08:01  2026-03-02T13:01  300  bad  5.0  missing timestamp

if not result.issue_summary().empty:
    send_alert(result.issue_summary())    # now fires
```

Tips:

- **Use sampled / interpolated queries** (e.g. PI `interpolated`, IP21 `aggregates`) for gap detection. Raw *exception-based / compressed* data only stores a value when it changes, so long steps are normal there.
- Set `tail_grace` to the latest normal arrival delay of your slowest signals (e.g. `"1h"` for derived hourly tags), so data that simply hasn't landed yet is not flagged.
- Pass `now=` when re-running a historical window, so results are reproducible.
- The boolean `missing_timestamp` column lets you separate inserted placeholder rows from real data: `result.df[~result.df["missing_timestamp"]]`.

## API wrapper

For custom integrations, wrap `timeseries-qc` in an HTTP endpoint:

```python
from flask import Flask, request, jsonify
import pandas as pd
import tsqc

app = Flask(__name__)

@app.route("/qc/check", methods=["POST"])
def qc_check():
    data = request.get_json()
    df = pd.DataFrame(data["measurements"])
    result = tsqc.check(df, assume_tz=data.get("timezone", "UTC"))
    return jsonify(result.summary().to_dict(orient="records"))
```

## Next Steps

- [OSIsoft PI Export tutorial](tutorials/osisoft-pi-export.md) — combined vs exclusive modes
- [Industry Use Cases](industry-use-cases.md) — applications across sectors
- [YAML Configuration](yaml-configuration.md) — configure rules per tag
- [CI Gate tutorial](tutorials/ci-gate-data-quality.md) — fail jobs on `pct_bad`
