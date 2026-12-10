# Model changelog

Each upgrade period ends with a review of the misses in that period only, then challengers are
added with the evidence for them. Entries are written before the next period is scored, and are
never edited afterwards; a later entry may say an earlier idea did not work.
Scores come from `cycles.py`; one-month-ahead forecasts, all 50 monthly Treasury series.

## v1, starting point (period P1: Nov 2023 - Apr 2024)
Models: seasonal_naive (baseline), ets, theta, arima, ensemble (mean of ets, theta, arima).
Champion during P1: seasonal_naive (nothing else had been tested yet).

## Review of P1 (written 2026-12-10, looking at P1 only)
Result: ensemble best, median relative error 0.665 (beats last year's number on a typical
series by a third); theta 0.699, arima 0.718, ets 0.769. Champion for P2: **ensemble**.

Biggest misses and their causes:
1. Total outlays, Nov 2023 -$100B and Dec 2023 -$54B. October 2023 lost a payment day
   (October 1 was a Sunday, so benefits went out on September 29) and December 2023 gained one
   (January 1 is a holiday, so January benefits went out on December 29). The models saw a low
   October and carried it forward, and had no way to know December had an extra payment.
   -> Challenger **arima_cal**: ARIMA with the count of payment dates moved in or out of each
   month as an input (rules: 20 CFR 404.1807, 416.502; federal holidays).
   -> Challenger **ensemble_cal**: mean of ets, theta and arima_cal, to keep the averaging that
   won P1 while adding the calendar.
2. ETS was the worst of the three in P1 (0.769) and the furthest off on total outlays in four
   of six months, yet the ensemble gives it a third of the weight.
   -> Challenger **ensemble_w**: mean of ets, theta and arima weighted per series by the inverse
   of each model's average miss over the months already scored (up to 12, at least 3; equal
   weights before that). Uses only past months.
3. Commerce and Housing Credit (-$39B) and Independent Agencies (-$35B), Nov 2023: one-off
   deposit-insurance payments (FDIC, after the 2023 bank failures). No model can forecast these
   from history. No change; such months will be flagged as one-offs in reporting.
4. Income Security, Feb 2024 -$23B and Apr 2024 +$39B: tax-refund season timing (refundable
   credits paid through the IRS). Not addressed yet; watch in P2.

## Review of P2 (written 2026-12-10, looking at P1-P2 only)
Champion during P2: ensemble, scored 0.720. Best in P2: **ensemble_cal 0.712** -> champion for P3.
ensemble_w 0.718 (weighting by past accuracy barely helped); arima_cal 0.758 overall but by far
the best on total outlays (P2 misses -40, +2, +25, -85, +84, +5 $B against the ensemble's
-131, +123, -48, -157, +133, -67).

Biggest misses and their causes:
1. Total outlays May/Jun 2024 (-$102B/+$112B) and Aug/Sep 2024 (-$143B/+$120B) for
   ensemble_cal. June 1 and September 1, 2024 fell on a weekend, so those months' payments went
   out in May and August. Medicare (-$63B May, +$48B Jun, -$44B Aug, +$44B Sep) and HHS carry
   most of it: Medicare Advantage and Part D plans are paid on the 1st. In ensemble_cal only
   arima_cal knows the calendar; ETS and Theta still miss the full shift, and their average
   dilutes the fix to a third.
   -> Challenger **ensemble_calfix**: mean of ets, theta and arima_cal, where ets and theta
   each get a calendar correction = (their own past misses regressed on the payment-date shift
   of the month, per series, months already scored only; at least 6 months, else none).
2. The calendar helps series paid on the 1st (total, Medicare, HHS, SSA, VA, Defense pay) and
   does nothing for others, so one model for all 50 series is a compromise.
   -> Challenger **pick_recent**: per series, use whichever of ets, theta, arima, arima_cal,
   ensemble_cal had the smallest average miss over the last 6 scored months (ensemble_cal until
   6 months exist).
3. Education Jun 2024 +$75B (both the agency and its budget function): a one-off accounting
   re-estimate of student loan costs, not a payment. No change; flag as one-off.
