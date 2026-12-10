"""Payment-calendar regressor for monthly outlays.

Benefits due on the 1st (SSI, VA, military pay) move to the prior business day when the
1st is a weekend or New Year's Day (20 CFR 416.502). So a month loses one payment cycle
when its own 1st is shifted out, and gains one when the next month's 1st is shifted in.
shift = (next month's 1st shifted in) - (this month's 1st shifted out), in {-1, 0, 1}.
"""
import pandas as pd


def _shifted(first_day):
    return first_day.weekday() >= 5 or (first_day.month == 1 and first_day.day == 1)


def shift(period_end):
    p = pd.Timestamp(period_end)
    this_first = p.replace(day=1)
    next_first = (p + pd.offsets.MonthBegin(1))
    return int(_shifted(next_first)) - int(_shifted(this_first))


def _shifted_weekend(first_day):
    return first_day.weekday() >= 5


def shift_weekend(period_end):
    """Weekend-only variant (model arima_cal2): New Year's Day is left out because Medicare,
    the largest payment on the 1st, does not move for it, and the moves that do happen
    recur every year and are carried by the seasonal pattern (MODEL_CHANGELOG.md, P3 review)."""
    p = pd.Timestamp(period_end)
    return int(_shifted_weekend(p + pd.offsets.MonthBegin(1))) - int(_shifted_weekend(p.replace(day=1)))


def _shifted_business(first_day):
    from pandas.tseries.holiday import USFederalHolidayCalendar
    hol = USFederalHolidayCalendar().holidays(first_day, first_day)
    return first_day.weekday() >= 5 or (len(hol) > 0 and not (first_day.month == 1 and first_day.day == 1))


def shift_business(period_end):
    """Variant for arima_cal3: any non-business 1st (weekend or federal holiday) except
    January 1. Added after Labor Day fell on September 1, 2025 (MODEL_CHANGELOG.md, P4 review)."""
    p = pd.Timestamp(period_end)
    return int(_shifted_business(p + pd.offsets.MonthBegin(1))) - int(_shifted_business(p.replace(day=1)))
