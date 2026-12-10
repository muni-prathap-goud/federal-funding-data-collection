# Federal spending forecasts, scored in public

Forecasts of US federal spending published before each official release, then scored when Treasury
publishes the real number. Every forecast is kept in an append-only ledger (`store/`); its commit
date proves it was made in advance.

- Monthly net outlays (Monthly Treasury Statement): total, 30 agencies, 19 budget functions
- Quarterly obligations (USAspending): 20 budget functions, 112 agencies
- Daily cash withdrawals (Daily Treasury Statement)

## Versions
The original project is tag `v0`. Each version below is one commit and one tag; the models are
improved after each 6-month review (MODEL_CHANGELOG.md), and every model keeps its own history.

| Version | Change | Tested on |
|---|---|---|
| 1 | new pipeline, starting models | Nov 2023 - Apr 2024 (P1) |
| 2 | payment-calendar adjustment, weighted ensemble | May 2024 - Apr 2025 (P2, P3) |
| 3 | weekend-only calendar (did not work) | May - Oct 2025 (P4) |
| 4 | holiday calendar, training without COVID and one-offs | Nov 2025 - Apr 2026 (P5) |
| 5 | calendar effect scaled to each program's size | May - Oct 2026 (P6) |
| 6 | the live version | live, from November 2026 |

Versions v1-v5 were tested by replaying history on December 10, 2026 (each month forecast with only
the data available before it). Live, timestamped forecasts start in November 2026. See RELEASES.md.

## Run
```
uv sync
.venv/bin/python run_pipeline.py             # fetch, check, score, forecast (daily)
.venv/bin/python lineage.py report --upto P6 # every version of every model, by period
```
How the pipeline works: PIPELINE.md.
