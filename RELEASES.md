# Releases

v0 (tag): the original project, kept as it was. Each later version is one commit.
Details and the review behind each change: MODEL_CHANGELOG.md.

Score = typical error across the 50 monthly Treasury series, as a share of the error of "same month last year" (below 1.0 beats it), one-off months removed. Total % = average miss on total federal outlays.

## v3: weekend-only calendar (did not work)
Tested on: May - Oct 2025 (P4)

Built on December 10, 2026 by replaying history: every month was forecast using only data available before it, then compared with what Treasury published. Not a forecast made at the time.

- From the P3 review: Medicare does not move its payment for New Year's Day, so January 1 was dropped from the calendar rule.
- Against v2 in P4: worse for ETS, Theta and ARIMA; only the ensemble improved (1.144 -> 1.104). Kept in the record as a fix that did not help.
- P4 was hit by events no model could know: a -$105B Education accounting entry (Sep 2025), last year's one-offs repeated, and Labor Day on September 1. Total outlays, ensemble 20.9% (v1 27.5%, baseline 11.2%).

## v2: payment-calendar adjustment, weighted ensemble
Tested on: May 2024 - Apr 2025 (P2, P3)

Built on December 10, 2026 by replaying history: every month was forecast using only data available before it, then compared with what Treasury published. Not a forecast made at the time.

- From the P1 and P2 reviews: months gain or lose a benefit payment when the 1st falls on a weekend or holiday (20 CFR 404.1807, 416.502). Every model now fits calendar-adjusted data and adds the effect back; the ensemble weights each member by its recent accuracy.
- Against v1 in P2: better for every model (ETS 0.760 -> 0.711, Theta 0.734 -> 0.711, ARIMA 0.798 -> 0.758, ensemble 0.720 -> 0.682).
- Total outlays, ensemble: P2 3.9% (v1 19.0%), P3 4.4% (v1 12.5%).

## v1: new pipeline, starting models
Tested on: Nov 2023 - Apr 2024 (P1)

Built on December 10, 2026 by replaying history: every month was forecast using only data available before it, then compared with what Treasury published. Not a forecast made at the time.

- Replaces the original project (tag v0) with a pipeline that pulls Treasury and USAspending data from public APIs, checks totals, forecasts, and keeps an append-only record of every forecast.
- Models: same month last year (the baseline), ETS, Theta, ARIMA, and their equal-weight average (the ensemble).
- Result in P1: ensemble score 0.665 (a third below the baseline's error). Total outlays: ensemble 7.9%, baseline 11.4%.
