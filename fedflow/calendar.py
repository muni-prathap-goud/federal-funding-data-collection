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
