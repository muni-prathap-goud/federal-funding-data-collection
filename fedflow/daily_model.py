"""Daily cash withdrawals (excluding debt): a payment-calendar regression.

Features follow the payment rules: SSA pays on the 3rd and on the 2nd-4th Wednesdays
(20 CFR 404.1807); SSI, VA and military pay due on the 1st move to the prior business
day (20 CFR 416.502); Treasury coupons fall on the 15th and month-end and move to the
next business day (31 CFR 356.30); payroll is biweekly. Fitted by least squares on the
last `train_days` business days; baselines are the same business day last month and a
20-day mean. Settlement follows the Federal Reserve holiday calendar.
"""
import numpy as np
import pandas as pd
from pandas.tseries.holiday import USFederalHolidayCalendar
from pandas.tseries.offsets import CustomBusinessDay

BDAY = CustomBusinessDay(calendar=USFederalHolidayCalendar())


def _paid_day(d):
    """Business day on or before d (rule for benefits due on a non-business day)."""
    d = pd.Timestamp(d)
    return d if d == d + 0 * BDAY and BDAY.is_on_offset(d) else BDAY.rollback(d)


def _next_paid_day(d):
    d = pd.Timestamp(d)
    return d if BDAY.is_on_offset(d) else BDAY.rollforward(d)


def features(dates):
    dates = pd.DatetimeIndex(dates)
    f = pd.DataFrame(index=dates)
    months = pd.period_range(dates.min().to_period("M") - 1, dates.max().to_period("M") + 1, freq="M")
    first_pay = {_paid_day(m.to_timestamp()) for m in months}
    ssa3 = {_paid_day(m.to_timestamp() + pd.Timedelta(days=2)) for m in months}
    weds = set()
    for m in months:
        w = pd.date_range(m.to_timestamp(), m.to_timestamp(how="end"), freq="W-WED")
        weds |= {_paid_day(x) for x in w[1:4]}
    coupon = {_next_paid_day(m.to_timestamp() + pd.Timedelta(days=14)) for m in months} | \
             {_next_paid_day(m.to_timestamp(how="end").normalize()) for m in months}
    f["first_of_month_pay"] = [int(d in first_pay) for d in dates]
    f["ssa_3rd"] = [int(d in ssa3) for d in dates]
    f["ssa_wednesday"] = [int(d in weds) for d in dates]
    f["coupon_day"] = [int(d in coupon) for d in dates]
    per = dates.to_period("M")
    s = pd.Series(1, index=dates).groupby(per)
    f["bday_of_month"] = s.cumsum().values
    f["bdays_left"] = (s.transform("size") - s.cumsum()).values
    for k in range(1, 4):
        f[f"first_{k}"] = (f["bday_of_month"] == k).astype(int)
        f[f"last_{k}"] = (f["bdays_left"] == k - 1).astype(int)
    for wd in range(4):
        f[f"dow_{wd}"] = (dates.dayofweek == wd).astype(int)
    f["after_holiday"] = [int((d - BDAY) != d - pd.Timedelta(days=1 if d.dayofweek else 3)) for d in dates]
    f["const"] = 1
    return f


def fit_predict(train, future_dates, train_days=500):
    """train: Series of daily values indexed by date. Returns predictions and residual sd."""
    tr = train.iloc[-train_days:]
    X = features(tr.index).values.astype(float)
    beta, *_ = np.linalg.lstsq(X, tr.values, rcond=None)
    resid = tr.values - X @ beta
    Xf = features(pd.DatetimeIndex(future_dates)).values.astype(float)
    return pd.Series(Xf @ beta, index=future_dates), resid


def backtest_errors(series, origins=24, h=23):
    """Out-of-sample errors (actual - forecast) of the calendar regression by business-day step."""
    rows = []
    dates = series.index
    for m in sorted({d.to_period("M") for d in dates})[-origins - 1:-1]:
        mdays = dates[dates.to_period("M") == m]
        origin = mdays[0] - BDAY
        fut = mdays[:h]
        pred, _ = fit_predict(series[series.index <= origin], fut)
        for i, d in enumerate(fut, 1):
            rows.append(dict(step=i, err=float(series.loc[d] - pred.loc[d])))
    return pd.DataFrame(rows)


def backtest(series, origins=24, h=21):
    """Monthly origins; forecast the next h business days. Returns MAE by model and the
    error of the month-total estimate (actual so far + forecast of the rest)."""
    out = []
    dates = series.index
    month_starts = sorted({d.to_period("M") for d in dates})[-origins - 1:-1]
    for m in month_starts:
        mdays = dates[dates.to_period("M") == m]
        origin = mdays[0] - BDAY            # forecast made the business day before the month
        train = series[series.index <= origin]
        fut = mdays[:h]
        pred, _ = fit_predict(train, fut)
        prev = series[series.index.to_period("M") == m - 1]
        sbd = pd.Series(prev.values[:len(fut)], index=fut[:len(prev)])
        mean20 = pd.Series(train.iloc[-20:].mean(), index=fut)
        act = series.loc[fut]
        for name, p in (("calendar_regression", pred), ("same_bday_last_month", sbd), ("mean_20d", mean20)):
            p = p.reindex(fut)
            out.append(dict(month=str(m), model=name, mae=float((act - p).abs().mean()),
                            month_total_actual=float(series.loc[mdays].sum()),
                            month_total_forecast=float(p.sum() + series.loc[mdays[len(fut):]].sum() * 0)
                            if len(mdays) <= h else np.nan))
    return pd.DataFrame(out)
