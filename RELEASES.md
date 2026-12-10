# Releases

v0 (tag): the original project, kept as it was. Each later version is one commit.
Details and the review behind each change: MODEL_CHANGELOG.md.

Score = typical error across the 50 monthly Treasury series, as a share of the error of "same month last year" (below 1.0 beats it), one-off months removed. Total % = average miss on total federal outlays.

## v6.1: bug fix for small series
Live from December 11, 2026

- Bug found by the first live score: v6 forecast Small Business Administration at $476.6B for November 2026; the actual was $0.11B. Two causes together: the calendar effect is sized as a share of a series' 12-month average, and SBA's average sits close to zero, so its share came out far too large; and SBA's June 2026 one-off was registered as July, so June stayed in the training data. Commerce and Housing Credit (-$10.6B against $2.5B) and General Services Administration had the same share problem.
- Fix: months whose 12-month average is under a quarter of the series' typical size no longer count toward the share, and a share outside -1.5 to +1.5 is set to zero (no calendar effect for that series). Six of the 50 series change; Medicare and the total do not.
- Re-forecasting November from October's data: SBA $0.31B instead of $490.9B; the largest miss across the 50 series falls from $490.7B to $27.7B; total outlays unchanged.
- The SBA one-off is corrected to June 2026 ($10.75B), where it is in Treasury's data. It had been registered as July 2026, which was the same bug in v5's replay, read at the time as spending.
- November's recorded scores are not changed: the ledger keeps every forecast as published, including the $476.6B miss.

## v6: the live version
Tested on: live, from November 2026

- From the P6 review: calendar share estimated from the last 5 years only; ensemble = ETS and ARIMA weighted by recent accuracy (Theta, worse at 3 of 4 steps, stays as its own line); Education Jun 2026 and SBA Jul 2026 registered as one-offs.
- Not replay-tested. Published daily as <model>_v6 beside the original models and judged only on months Treasury publishes after each forecast is committed.

## v5: calendar effect scaled to each program's size
Tested on: May - Oct 2026 (P6)

Built on December 10, 2026 by replaying history: every month was forecast using only data available before it, then compared with what Treasury published. Not a forecast made at the time.

- From the P5 review: a moved payment date swings Medicare by about $55-60B, but the effect averaged since 2015 was $33B. It is now estimated as a share of each series' own level.
- Against v4 in P6: better for the ensemble (0.628 -> 0.619) and ETS (0.658 -> 0.656); slightly worse for ARIMA and Theta.
- Total outlays, ensemble 6.6% (v1 12.4%, baseline 21.5%). Best period so far.

## v4: holiday calendar, training without COVID and one-offs
Tested on: Nov 2025 - Apr 2026 (P5)

Built on December 10, 2026 by replaying history: every month was forecast using only data available before it, then compared with what Treasury published. Not a forecast made at the time.

- From the P4 review: the calendar counts any federal holiday on the 1st except January 1; models train on a copy of the history with COVID months and one-off accounting entries replaced (event register: fedflow/events.csv). Actuals used for scoring are never changed.
- Against v3 in P5: better for ETS (0.895 -> 0.855), ARIMA (0.989 -> 0.938) and the ensemble (0.928 -> 0.864); worse for Theta (0.876 -> 0.910).
- Total outlays, ensemble 5.7% (v1 9.5%, baseline 9.8%).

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
