# Releases

v0 (tag): the original project, kept as it was. Each later version is one commit.
Details and the review behind each change: MODEL_CHANGELOG.md.

Score = typical error across the 50 monthly Treasury series, as a share of the error of "same month last year" (below 1.0 beats it), one-off months removed. Total % = average miss on total federal outlays.

## v1: new pipeline, starting models
Tested on: Nov 2023 - Apr 2024 (P1)

Built on December 10, 2026 by replaying history: every month was forecast using only data available before it, then compared with what Treasury published. Not a forecast made at the time.

- Replaces the original project (tag v0) with a pipeline that pulls Treasury and USAspending data from public APIs, checks totals, forecasts, and keeps an append-only record of every forecast.
- Models: same month last year (the baseline), ETS, Theta, ARIMA, and their equal-weight average (the ensemble).
- Result in P1: ensemble score 0.665 (a third below the baseline's error). Total outlays: ensemble 7.9%, baseline 11.4%.
