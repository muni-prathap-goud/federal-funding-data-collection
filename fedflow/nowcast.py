"""Month-in-progress estimate from daily Treasury cash (completion-ratio method).

estimate = cash paid so far this month / typical share of the month's cash paid by the
same business day, where the typical share is the median over the same calendar month in
earlier years (excluding FY2020-21). This is the simple comparator the plan says any daily
model must beat; it also gives an early read on the month's Monthly Treasury Statement.
"""
import numpy as np
import pandas as pd


def monthly_from_daily(daily):
    d = daily.copy()
    d["month"] = d["period_end"].dt.to_period("M")
    return d.groupby("month")["value"].sum()


def completion_estimate(daily, as_of, years=8):
    d = daily[daily["period_end"] <= pd.Timestamp(as_of)].copy()
    d["month"] = d["period_end"].dt.to_period("M")
    d["bday"] = d.groupby("month").cumcount() + 1
    cur = d["month"].max()
    k = int(d.loc[d["month"] == cur, "bday"].max())
    so_far = float(d.loc[d["month"] == cur, "value"].sum())
    shares = []
    for y in range(1, years + 1):
        m = cur - 12 * y
        if m.year in (2020, 2021):
            continue
        x = d[d["month"] == m]
        if x.empty:
            continue
        shares.append(x.loc[x["bday"] <= k, "value"].sum() / x["value"].sum())
    share = float(np.median(shares))
    lo, hi = float(np.min(shares)), float(np.max(shares))
    return dict(month=str(cur), business_days_seen=k, paid_so_far=so_far, typical_share=share,
                estimate=so_far / share, estimate_low=so_far / hi, estimate_high=so_far / lo,
                years_used=len(shares))
