"""Baselines and the simple ensemble, fitted per series on flows (not cumulative totals).

The published model is `ensemble`, the equal-weight mean of ETS, Theta and ARIMA.
`seasonal_naive` (same period last year) is the baseline every model must beat.
Intervals are set from each model's own rolling-origin errors at each horizon
(empirical quantiles), so they are calibrated on this data, not assumed normal.
"""
from statsforecast import StatsForecast
from statsforecast.models import AutoARIMA, AutoETS, AutoTheta, SeasonalNaive

MODELS = ["seasonal_naive", "ets", "theta", "arima", "ensemble"]


def _sf(season, freq, n_jobs):
    return StatsForecast(models=[SeasonalNaive(season, alias="seasonal_naive"),
                                 AutoETS(season_length=season, alias="ets"),
                                 AutoTheta(season_length=season, alias="theta"),
                                 AutoARIMA(season_length=season, alias="arima")],
                         freq=freq, n_jobs=n_jobs)


def _add_ensemble(df):
    df = df.reset_index() if "unique_id" not in df.columns else df
    df["ensemble"] = df[["ets", "theta", "arima"]].mean(axis=1)
    return df


def point_forecasts(long, h, season, freq, n_jobs=1):
    return _add_ensemble(_sf(season, freq, n_jobs).forecast(df=long, h=h))


def backtest_errors(long, h, n_windows, season, freq, n_jobs=1):
    cv = _add_ensemble(_sf(season, freq, n_jobs).cross_validation(df=long, h=h, n_windows=n_windows, step_size=1))
    cv["step"] = cv.groupby(["unique_id", "cutoff"]).cumcount() + 1
    return cv


def calendar_arima(long, h, n_windows, season, freq, n_jobs=1):
    """Challenger: AutoARIMA with the payment-calendar shift as a regressor (monthly only).
    Returns (point forecasts, rolling-origin errors) shaped like the other models."""
    import pandas as pd
    from .calendar import shift
    sf = StatsForecast(models=[AutoARIMA(season_length=season, alias="arima_cal")], freq=freq, n_jobs=n_jobs)
    x = long.assign(shift=[shift(d) for d in long["ds"]])
    cv = sf.cross_validation(df=x, h=h, n_windows=n_windows, step_size=1)
    cv = cv.reset_index() if "unique_id" not in cv.columns else cv
    cv["step"] = cv.groupby(["unique_id", "cutoff"]).cumcount() + 1
    last = x.groupby("unique_id")["ds"].max()
    fut = pd.concat([pd.DataFrame({"unique_id": u, "ds": pd.date_range(d, periods=h + 1, freq=freq)[1:]})
                     for u, d in last.items()])
    fut["shift"] = [shift(d) for d in fut["ds"]]
    fc = sf.forecast(df=x, h=h, X_df=fut)
    fc = fc.reset_index() if "unique_id" not in fc.columns else fc
    return fc, cv
