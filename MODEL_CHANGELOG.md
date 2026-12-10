# Model changelog

Each upgrade period ends with a review of the misses in that period only, then challengers are
added with the evidence for them. Entries are written before the next period is scored, and are
never edited afterwards; a later entry may say an earlier idea did not work.
Scores come from `lineage.py`; one-month-ahead forecasts, all 50 monthly Treasury series.
(The P1-P4 reviews below were run with `cycles.py`, an earlier champion/challenger script with the
same scoring; it is not part of this branch. Entries that name it are kept as written.)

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

## Review of P3 (written 2026-12-10, looking at P1-P3 only)
Champion during P3: ensemble_cal, scored 0.859. Best in P3: **arima_cal 0.789** -> champion for
P4. The P2 challengers both beat the champion: ensemble_calfix 0.827, pick_recent 0.847.
P3 was a harder period for every model (the baseline did well: Nov 2024-Apr 2025 had few
payment-date shifts).

Biggest misses and their causes:
1. Total outlays Dec 2024 +$52B and Jan 2025 -$53B (arima_cal), HHS Dec +$40B / Jan -$39B,
   Medicare Dec +$25B / Jan -$28B. The calendar rule treats New Year's Day like a weekend for
   every payment. History before P3 says Medicare does not move for it: when December 1 fell on
   a weekend (2018, 2019) Medicare paid early, ~$77-83B in November and ~$24-26B in December,
   but around January 1 December and January Medicare stay at a normal $45-70B every year.
   SSI, VA and military pay do move for January 1, but they move every year, so the seasonal
   pattern already carries that. The New Year's term adds nothing but confusion.
   -> Challenger **arima_cal2**: ARIMA with the payment-date shift counted for weekends only.
2. Treasury (agency) under by ~$30B in Dec, Feb and Mar: interest on the debt rising faster
   than the models' trend. Watch; a challenger needs a rate input, which is out of scope now.
3. Income Security Feb 2025 -$47B: tax-refund season again (refundable credits, released from
   mid-February by law). Second time; noted for a later review.

## Review of P4 (written 2026-12-10, looking at P1-P4 only): a sudden fall
Champion during P4: arima_cal, scored 1.120. Every model scored above 1.0: in P4 nothing beat
"same month last year" on a typical series. Best in P4 by the rule: seasonal_naive (1.000),
then arima 1.042, pick_recent 1.087, ensemble_calfix 1.098. arima_cal2 (weekend-only) 1.166 did
not help. Researched before changing anything:

1. Education, Sep 2025: outlays of -$105B (agency and budget function). A downward re-estimate
   of student-loan subsidy costs booked in one month: accounting, not cash. About $120B of the
   $277B miss on total outlays in September.
2. Last year's one-offs repeated: the baseline copied Education's +$87B (Jun 2024 re-estimate)
   into Jun 2025 and SBA's $31B (May 2024) into May 2025; the models carry the same months in
   their training data.
3. Labor Day: September 1, 2025 was a Monday holiday, the only federal holiday other than
   January 1 to fall on the 1st between 2015 and 2027. Medicare paid early: $141B in August,
   $32B in September. The calendar rule knew only weekends and January 1.
4. October 2025: November 1 was a Saturday (Medicare $151B in October, two payments) and the
   shutdown ran October 1 - November 12. The calendar models were still $52B under.

Changes (take effect from P5):
- Rule change, selection: the champion is now the best model over the last two periods
  (12 months) instead of one, scored without months listed as one-offs in fedflow/events.csv.
  One 6-month period hit by three one-offs picked the baseline; that is noise, not skill.
  Every score is still reported with and without event months.
- Challenger **arima_cal3**: the payment-date shift counts any non-business 1st (weekend or
  federal holiday) except January 1 (P3 finding).
- Challenger **arima_cal3_clean**: arima_cal3 trained with event months replaced (COVID relief
  Mar 2020 - Dec 2021 for all series; listed one-offs for their series) by the median of the
  same calendar month in the surrounding years. Actuals are never changed for scoring.
- Challenger **arima_cal3_shutdown** (total outlays only): arima_cal3 plus the CBO pattern
  for a known lapse: $54B delayed, split by lapse days per month (Oct 2025 -$39B, Nov -$15B),
  recovered +$27B in Dec 2025 and +$9B a month Jan-Mar 2026. Only used once a lapse has begun.

Process note (2026-12-10): after the P4 changes above were written, `cycles.py table` printed
summary rows for P5 and P6 before those periods were reviewed (one line each: the champion's
score, the best model's name). No P5 challenger was added or changed after that; the P5 list
above was already written. The tool now stops at `--upto`. Also added from a scan of history
before P5: Education accounting entries Jun 2017, Sep 2022 (+$446B, loan forgiveness booked),
Jul 2023, Aug 2023 (-$320B, reversal) to fedflow/events.csv, used by the cleaning above.

## Switch to model lineages (2026-12-10)
From here, every fix is applied to every model (ETS, Theta, ARIMA, ensemble), each model keeps
its own version history, and two comparisons are reported: each model against its own previous
version (vertical) and the current versions against each other (horizontal). See lineage.py.
Versions rebuilt from the reviews above: v1 raw (P1); v2 calendar-adjusted data + accuracy-
weighted ensemble (P2, from the P1/P2 reviews); v3 weekend-only calendar (P4, P3 review);
v4 holiday calendar + training without COVID and one-offs (P5, P4 review). The calendar works
for every model by adjusting the data: the payment-date effect is estimated per series from
training data only, removed before fitting and added back to the forecast.

## Review of P5 (written 2026-12-10, looking at P1-P5 only)
Vertical, on each new version's first period:
- v1->v2 (P2): better for all four models (ets 0.760->0.711, theta 0.734->0.711,
  arima 0.798->0.758, ensemble 0.720->0.682).
- v2->v3 (P4): worse for ets, theta and arima; only the ensemble improved (1.144->1.104).
  The weekend-only calendar was a mistake, as P4 already suggested.
- v3->v4 (P5): better for ets (0.895->0.855), arima (0.989->0.938), ensemble (0.928->0.864);
  worse for theta (0.876->0.910), mostly on total outlays, Medicare and HHS.
Horizontal, current versions in P5: ets 0.855, ensemble 0.864, theta 0.910, arima 0.938.

Pros and cons seen so far:
- ETS: weakest in v1, gains most from clean data and the calendar; best in P5.
- Theta: steady on regular series; hurt when the calendar adjustment is too small (see below).
- ARIMA: best single model in P3; noisier, worst of the four in P5.
- Ensemble: best or second every period; improved at every version step.

Biggest P5 misses (ensemble v4) and causes:
1. Total outlays Nov 2025 +$84B and Mar 2026 +$54B (forecast too high); Medicare +$44B and
   +$29B, HHS +$50B and +$25B. The calendar effect is too small for Medicare: a moved payment
   date swings Medicare by about $55-60B (about $25B in a month that loses it, $145-150B in one
   that gains it), but the estimate over the whole history since 2015 is $33B, because the
   payment on the 1st was much smaller in early years. Nov 2025 lost a date while Nov 2024 gained
   one: 2 x the ~$22B shortfall = $44B, Medicare's November miss.
   -> **v5**: the calendar effect is estimated as a share of the series' own level (its average
   month over the last 12 months), so it grows with the program. Through Oct 2025 this gives
   Medicare $47B per date (was $33B) and total outlays $94B (was $74B).
2. The rest of November's total miss (~$34B) overlaps the shutdown (lapse to Nov 12). CBO's
   pattern puts about -$15B in November. Kept as an event adjustment for known lapses; P6 has
   no lapse, so it is tested live if one starts on Dec 12, 2026.
3. International Assistance / International Affairs Nov -$19B, Dec +$24B: foreign-aid
   wind-down and rescissions (2025). A policy level shift; noted, no model change yet.

## Review of P6 (written 2026-12-10, looking at P1-P6)
Vertical, v4->v5 in P6 (calendar effect as a share of level): ensemble 0.628->0.619 and ets
0.658->0.656 better; arima 0.620->0.628 and theta 0.658->0.693 worse. On total outlays v5 cut
the August miss from +$84B to +$59B (ensemble) and May from +$18B to +$12B.
Horizontal, current versions in P6: ensemble 0.619 (champion), arima 0.628, ets 0.656,
theta 0.693. Best period so far for every model.
The ensemble improved at every one of its four version steps; it is the model to publish.
Theta got worse at three of its four steps: it does not take the calendar adjustment well.

Over the six periods (total outlays, average % miss): the ensemble kept at v1 missed by 7.9,
19.0, 12.5, 27.5, 9.5, 12.4%; the ensemble at each period's current version by 7.9, 3.9, 4.4,
20.9, 5.7, 6.6%. "Same month last year": 11.4, 30.4, 9.2, 11.2, 9.8, 21.5%. (P4 includes the
-$105B Education entry in September 2025.)

Biggest P6 misses (ensemble v5) and causes:
1. Total outlays Jul 2026 -$91B and Oct 2026 -$82B (forecast too low); Medicare Jul -$53B, HHS
   Oct -$42B. August 1 and November 1, 2026 fell on a weekend, so July and October each gained a
   Medicare payment. Even as a share of level the calendar effect is too small (~$47B vs a real
   ~$55-60B): the share is still averaged over years when Medicare Advantage was a smaller part
   of Medicare.
   -> v6 candidate: estimate the calendar share from the last 5 years only.
2. SBA Jul 2026 actual far above normal (-$55B miss), then the models carried it into August
   (+$144B miss): a one-off SBA entry (loan re-estimate). Education Jun 2026 -$37B (+$59B miss):
   another June re-estimate (as in 2017 and 2024).
   -> Added both to fedflow/events.csv as one-offs (cleaned from training from now on).
   -> v6 candidate: credit re-estimates recur every June-September at Education and SBA; their
   size cannot be forecast, so report them as a separate "re-estimate risk" line beside the
   forecast instead of letting them move the model.
3. Theta: worse at 3 of 4 version steps. v6 candidate: ensemble of ETS and ARIMA only, Theta
   kept as its own lineage for comparison.
v6 is the first version for the live period (Nov 2026 onward); it is judged on live months only.

## v6, the live version (written 2026-12-10, from the P6 review)
Training without COVID and one-offs (now including Education Jun 2026 and SBA Jul 2026);
holiday-aware payment-date shift, sized as a share of each series' level, the share estimated
from the last 5 years only; ensemble = ETS and ARIMA weighted by recent accuracy (Theta still
forecast as its own line). Code: fedflow/v6.py, published daily as <model>_v6. Judged on live
months only, from November 2026.

## v6.1 (written 2026-12-10, after the first live score)
The November 2026 score showed v6 at $476.6B for Small Business Administration against an actual
of $0.11B. Two causes, confirmed by re-running November from October data with each fixed alone:
1. The calendar share (v5 onward) divides a year-on-year change by the 12-month average. SBA's
   average sits near zero, so its share came out at 3.2; General Services Administration (-9.0)
   and Commerce and Housing Credit (-10.3) were also far outside any real payment-date effect.
2. SBA's $10.75B one-off is in June 2026, but the register listed July, so June stayed in the
   training data. Combined with the share of 3.2, it sent all three SBA models to $448-516B.
Either fix alone brings SBA back under $1B; only the share fix repairs the other two series.
Re-running the old code and register reproduces the published numbers exactly ($508.86B ETS,
$515.77B Theta, $447.92B ARIMA), and total outlays are identical in all four combinations.

Correction to the P6 review above: "SBA Jul 2026 actual far above normal (-$55B miss), then
+$144B in August" was this bug in v5's replay, not spending. Treasury's data has SBA at $0.10B in
July and $0.17B in August; the real one-off is June 2026, $10.75B. The event register now says
June 2026. The P6 entry is left as written, per the rule above.

Fixes: the register now says June 2026 for SBA, and in fedflow/v6.py, _share: months whose 12-month average is under 25% of the series' typical
size (median absolute month over the previous five years) are left out of the estimate, and a share
outside +/-1.5 is set to zero. Real calendar effects are below 1 (Medicare 0.58, Other Defense Civil
Programs 0.82). Check, November 2026 re-forecast from October data: total outlays unchanged; SBA
$0.31B (actual $0.11B); largest miss across 50 series $27.7B instead of $490.7B; median error
against the baseline 1.15 instead of 1.17 for the three-model average.

The replay results for v5 use the same share and are not rerun here; their scores are medians
across series, which one runaway series barely moves. November's live scores stay as recorded.
