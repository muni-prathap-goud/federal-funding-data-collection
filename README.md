# Federal spending forecasts, scored in public

Forecasts of US federal spending are published here before each official release, then scored when
Treasury publishes the real number. Every forecast goes into an append-only ledger (`store/`); its
commit date proves it was made in advance.

**Dashboards:** [Federal spending forecast on Tableau Public](https://public.tableau.com/app/profile/muniprathap.murari/viz/Federalspendingforecast/1Forecastvsactual).
It has three pages: forecast vs actual for any of the 50 series, the data checks, and the model scorecard.

## First live result: November 2026

The forecast was committed on December 10, 2026 at 10:27 AM PT, using data through October. Treasury
published November's Monthly Treasury Statement about 40 minutes later.

| Model | November total outlays | Miss | Inside 80% range |
|---|---|---|---|
| Actual (Treasury) | $539.7B | | |
| **Ensemble, v6** (headline) | **$551.8B** | **2.2% over** | yes, and inside 50% |
| ARIMA, v6 | $543.8B | 0.8% over | yes |
| Baseline: same month last year | $509.3B | 5.6% under | yes |
| Calendar-aware ARIMA, original | $579.4B | 7.4% over | yes |
| Ensemble, original (no calendar) | $645.4B | 19.6% over | yes |

November 1, 2026 fell on a Sunday, so some benefit payments moved into October. Models that ignore
the payment calendar missed by about $100B. Across all 50 monthly series, the v6 ensemble beat the
baseline on 54% (the original ensemble on 38%), and its 80% range held for 78% of them.

One month is a first result, not a track record. Every later release is scored the same way.

## How the models got there

History from November 2023 to October 2026 was replayed in six 6-month periods: each month was
forecast using only the data available before it, then compared with what Treasury published. After
each period the largest misses were researched (COVID, shutdowns, accounting one-offs, payment dates)
and one change became the next version.

Average miss on monthly total outlays, one month ahead:

| | P1 | P2 | P3 | P4 | P5 | P6 | All |
|---|---|---|---|---|---|---|---|
| Baseline: same month last year | 11.4% | 30.4% | 9.2% | 11.2% | 9.8% | 21.5% | 15.6% |
| Ensemble, never updated (v1) | 7.9% | 19.0% | 12.5% | 27.5% | 9.5% | 12.4% | 14.8% |
| **Ensemble, updated each period** | 7.9% | 3.9% | 4.4% | 20.9% | 5.7% | 6.6% | **8.2%** |

P4 is the one period the baseline won: a -$105B Education accounting entry and Labor Day on
September 1, 2025. The replay was built on December 10, 2026, so it is a test on history, not
forecasts made at the time.

## Versions

The original project is tag `v0`. Each later version is one commit and one tag; v1 removes the
original notebooks and files. What changed and why: [MODEL_CHANGELOG.md](MODEL_CHANGELOG.md) and
[RELEASES.md](RELEASES.md).

| Version | Change | Tested on |
|---|---|---|
| v1 | New pipeline; ETS, Theta, ARIMA and their average | Nov 2023 - Apr 2024 (P1) |
| v2 | Payment-calendar adjustment; ensemble weighted by recent accuracy | May 2024 - Apr 2025 (P2, P3) |
| v3 | Weekend-only calendar (did not work; kept in the record) | May - Oct 2025 (P4) |
| v4 | Holiday calendar; training without COVID months and one-offs | Nov 2025 - Apr 2026 (P5) |
| v5 | Calendar effect scaled to each program's size | May - Oct 2026 (P6) |
| v6 | Calendar share from the last 5 years; ensemble of ETS and ARIMA | Live, from November 2026 |
| v6.1 | Bug fix: calendar share guarded for series near zero; SBA one-off moved to June 2026 | Live, from December 2026 |

The next version, v7, comes from the first live review after April 2027.

## What is forecast

| Data | Source | Series | Published |
|---|---|---|---|
| Monthly net outlays: total, 30 agencies, 19 budget functions | Monthly Treasury Statement, tables 5 and 9 | 50 | 8th business day of the next month |
| Quarterly obligations: 20 budget functions, 112 agencies | USAspending | 132 | about 45 days after quarter end |
| Daily cash withdrawals, excluding debt repayment | Daily Treasury Statement | 1 | next business day |

All sources are public and need no API key. Before anything is forecast, each load is checked
against an independent total: monthly outlays by agency must equal outlays by budget function, within
$5 million, in every month since 2015, or the run stops.

## Run

```
uv sync
.venv/bin/python run_pipeline.py              # fetch, check, score, forecast
.venv/bin/python lineage.py report --upto P6  # every version of every model, by period
.venv/bin/python -m fedflow.mysql_mirror      # optional: copy the tables to MySQL (settings in .env)
```

A GitHub Actions job runs the pipeline every weekday and commits the results. How the pipeline works:
[PIPELINE.md](PIPELINE.md).
