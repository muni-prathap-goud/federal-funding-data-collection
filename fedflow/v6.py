"""Model lineage v6: the version published for the live period (November 2026 onward).

From the P6 review (MODEL_CHANGELOG.md):
  - training data without COVID months and listed one-offs (fedflow/events.py)
  - payment-date effect: any non-business 1st except January 1, sized as a share of the
    series' level, the share estimated from the last 5 years only (Medicare's payment on
    the 1st grew; older years understate it)
  - members ETS, Theta, ARIMA, each fitted on calendar-adjusted data, effect added back
  - ensemble_v6 = ETS and ARIMA weighted by the inverse of each one's average one-month-ahead
    miss over the last 12 backtest months (Theta left out: worse at 3 of 4 version steps;
    it is still forecast as its own line for comparison)
Ranges: empirical quantiles of each model's own errors per series and horizon, from a
rolling-origin backtest of v6 itself (24 origins, up to 12 months ahead).
"""
import numpy as np
import pandas as pd
from statsforecast import StatsForecast
from statsforecast.models import AutoARIMA, AutoETS, AutoTheta

from .calendar import shift_business as SHIFT
from .config import INTERVALS
from .events import clean_training

MEMBERS = ["ets", "theta", "arima"]
SHARE_YEARS = 5
MIN_LEVEL, K_MAX = 0.25, 1.5   # v6.1 guards, see _share
H, ORIGINS = 12, 24


def _share(train):
    """Per series: calendar effect as a share of the average month over the previous 12,
    estimated from year-on-year changes in the last SHARE_YEARS years of training data."""
    t = train.copy()
    t["s"] = [SHIFT(d) for d in t["ds"]]
    g = t.groupby("unique_id")
    lvl = g["y"].transform(lambda y: y.rolling(12).mean().shift(1))
    dy, ds = (t["y"] - g["y"].shift(12)) / lvl, t["s"] - g["s"].shift(12)
    recent = t["ds"] > t["ds"].max() - pd.DateOffset(years=SHARE_YEARS)
    # v6.1: a share is only meaningful where the 12-month average is clearly away from zero.
    # Months whose average is under a quarter of the series' typical size are skipped, and a
    # share outside +/-K_MAX is treated as noise (k = 0, no calendar effect for that series).
    typical = g["y"].transform(lambda y: y.abs().rolling(60, min_periods=12).median().shift(1))
    ok = recent & dy.notna() & (ds != 0) & (lvl.abs() > MIN_LEVEL * typical)
    k = ((dy * ds).where(ok, 0).groupby(t["unique_id"]).sum()
         / (ds ** 2).where(ok, 0).groupby(t["unique_id"]).sum().replace(0, np.nan)).fillna(0.0)
    k = k.where(k.abs() <= K_MAX, 0.0)
    return k, lvl


def _fit(train, h, n_jobs):
    """Forecast h months from the end of train with the calendar adjustment."""
    train = train.copy()
    k, lvl = _share(train)
    train["y"] = train["y"] - (train["unique_id"].map(k) * lvl.fillna(0)).values * [SHIFT(d) for d in train["ds"]]
    level_now = train.groupby("unique_id")["y"].apply(lambda y: y.tail(12).mean())
    sf = StatsForecast(models=[AutoETS(season_length=12, alias="ets"), AutoTheta(season_length=12, alias="theta"),
                               AutoARIMA(season_length=12, alias="arima")], freq="ME", n_jobs=n_jobs)
    fc = sf.forecast(df=train[["unique_id", "ds", "y"]], h=h)
    fc = fc.reset_index() if "unique_id" not in fc.columns else fc
    add = fc["unique_id"].map(k * level_now) * [SHIFT(d) for d in fc["ds"]]
    for m in MEMBERS:
        fc[m] = fc[m] + add
    fc["step"] = fc.groupby("unique_id").cumcount() + 1
    return fc


def forecast(long, n_jobs=8):
    """long: unique_id, ds, y (raw actuals). Returns (forecast rows, backtest errors)."""
    clean = clean_training(long)
    last = long["ds"].max()
    errs = []
    for k in range(ORIGINS, 0, -1):
        c = last - pd.offsets.MonthEnd(k)
        fc = _fit(clean[clean["ds"] <= c], H, n_jobs)
        fc = fc.merge(long.rename(columns={"y": "actual"}), on=["unique_id", "ds"])   # real actuals
        errs.append(fc.assign(cutoff=c))
    bt = pd.concat(errs, ignore_index=True)
    for m in MEMBERS:
        bt[f"err_{m}"] = bt["actual"] - bt[m]
    # ensemble weights from the last 12 one-month-ahead misses
    one = bt[(bt["step"] == 1) & (bt["ds"] > last - pd.DateOffset(months=12))]
    w = {m: 1 / one.groupby("unique_id")[f"err_{m}"].apply(lambda e: e.abs().mean()) for m in ["ets", "arima"]}
    tot = w["ets"] + w["arima"]
    wts = pd.DataFrame({m: w[m] / tot for m in w}).fillna(0.5)
    ens = lambda df: (df["ets"] * df["unique_id"].map(wts["ets"]) + df["arima"] * df["unique_id"].map(wts["arima"]))
    bt["ensemble"] = ens(bt)
    bt["err_ensemble"] = bt["actual"] - bt["ensemble"]
    fc = _fit(clean, H, n_jobs)
    fc["ensemble"] = ens(fc)
    return fc, bt, wts


def ledger_rows(fc, bt):
    """Mean and empirical ranges per series, model and horizon, named <model>_v6."""
    qs = sorted({q for _, a, b in INTERVALS for q in (a, b)})
    rows = []
    for m in MEMBERS + ["ensemble"]:
        q = bt.groupby(["unique_id", "step"])[f"err_{m}"].quantile(qs).unstack()
        f = fc[["unique_id", "ds", "step", m]].rename(columns={m: "value"})
        rows.append(f.assign(model=f"{m}_v6", quantity="mean"))
        for lvl, a, b in INTERVALS:
            qq = q.reindex(pd.MultiIndex.from_frame(f[["unique_id", "step"]]))
            rows.append(f.assign(model=f"{m}_v6", quantity=f"lo_{lvl}", value=f["value"].values + qq[a].values))
            rows.append(f.assign(model=f"{m}_v6", quantity=f"hi_{lvl}", value=f["value"].values + qq[b].values))
    out = pd.concat(rows, ignore_index=True)
    return out.rename(columns={"unique_id": "series_id", "ds": "target_period", "step": "horizon"})
