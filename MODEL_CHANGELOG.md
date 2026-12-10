# Model changelog

Each upgrade period ends with a review of the misses in that period only, then challengers are
added with the evidence for them. Entries are written before the next period is scored, and are
never edited afterwards; a later entry may say an earlier idea did not work.
Scores come from `cycles.py`; one-month-ahead forecasts, all 50 monthly Treasury series.

## v1, starting point (period P1: Nov 2023 - Apr 2024)
Models: seasonal_naive (baseline), ets, theta, arima, ensemble (mean of ets, theta, arima).
Champion during P1: seasonal_naive (nothing else had been tested yet).
