# fedflow: forecast federal spending before the numbers come out

This pipeline states what US federal spending should be **before** each official release,
then scores every forecast in public when the real number arrives. The forecast ledger in
`store/` is append-only, and each forecast's timestamp is its commit in this repository, so
nothing can be quietly revised after the fact.

## What it forecasts

| Series | Source | Grain | Ahead | Count |
|---|---|---|---|---|
| Net outlays, total + 30 agencies + 19 budget functions | Monthly Treasury Statement, tables 5 and 9 | month | 1–12 months | 50 |
| Obligations by budget function and by agency | USAspending Spending Explorer | quarter | 1–4 quarters | ~140 |

Planned next: daily cash withdrawals (Daily Treasury Statement), award obligations by state and
by recipient type (USAspending), CBO baseline comparison.

## How it forecasts

- **Targets are flows**, not running year-to-date totals. USAspending's cumulative values are
  differenced within each fiscal year; negative quarters (deobligations) are kept.
- **Baseline:** seasonal naive ("same period last year"). Every model is judged against it.
- **Published model:** `ensemble`, the equal-weight average of AutoETS, AutoTheta and AutoARIMA
  (statsforecast). Each component is also stored so the choice can be audited.
- **Ranges:** 50%, 80% and 95%, taken from each model's own rolling-origin errors at each
  horizon (24 monthly or 8 quarterly origins). They are empirical, not assumed normal.
- **Scoring:** when an actual arrives, `store/forecast_score.csv` records the error, whether it
  fell inside each range, and a pace flag: `below_expected` / `above_expected` when it falls
  outside the published 95% range.

## Run it

```bash
uv sync                                     # Python 3.12, native arm64 on Apple Silicon
.venv/bin/python run_pipeline.py            # as of today; --as-of YYYY-MM-DD to replay
.venv/bin/python -m fedflow.mysql_mirror    # optional: copy store/ into MySQL (login in .env)
```

## Tables in `store/`

| File | Holds | Key |
|---|---|---|
| `dim_series.csv` | One row per series: source, measure, level, name, grain | `series_id` |
| `fact_actual.csv` | Every actual value, with the vintage (UTC time) it was first seen; a revision adds a row | series, period, vintage |
| `forecast_ledger.csv` | Every forecast ever issued: mean and range bounds per model and horizon. Never edited | as_of, data_through, series, model, target period, quantity (a same-day rerun after new data adds a new set) |
| `forecast_score.csv` | Scores for every forecast whose actual has arrived (recomputed each run) | — |
| `backtest_summary.csv` | Rolling-origin error per series, model and horizon, and relative to seasonal naive | — |
| `pipeline_run_log.csv` | One row per step per run: status, seconds, detail | run_id, step |

## Data rules worth knowing

- Treasury series are keyed on line codes, not names, because names change.
- USAspending "Unreported Data" is its own series (`usas.*.unreported`), never folded into agencies.
- History FY2017 Q2 – FY2024 Q4 comes from this repo's cleaned files, which match the live API to
  the cent; FY2025 onward is pulled live. FY2017 Q2 is dropped as a flow (no Q1 to difference).
- Defense obligations are unreliable month to month; they are only forecast at certified quarter-ends.
