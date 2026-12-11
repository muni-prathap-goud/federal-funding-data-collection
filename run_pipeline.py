"""Run the forecast pipeline once: fetch, store actuals, score, forecast, export.

    .venv/bin/python run_pipeline.py                 # as of today
    .venv/bin/python run_pipeline.py --as-of 2026-12-10

Every step is safe to rerun: actuals keep a vintage per value change, forecasts are
keyed by (as_of, series, model, target period, quantity) and never rewritten.
"""
import argparse
import sys
import time
import traceback
import warnings
from datetime import date

import numpy as np
import pandas as pd

warnings.filterwarnings("ignore")

from fedflow import ledger
from fedflow.config import INTERVALS, SERIES
from fedflow.models import MODELS, backtest_errors, calendar_arima, point_forecasts
from fedflow.treasury import load_mts
from fedflow.usaspending import all_quarters, quarterly
from fedflow import daily_model
from fedflow.dts import daily_total_ex_debt, fetch_withdrawals

N_JOBS = 4
N_JOBS_V6 = 8
# name: (months/quarters ahead, rolling origins for intervals, season, pandas freq, first period used)
DATASETS = {
    "mts": dict(h=12, windows=24, season=12, freq="ME", train_from="2015-10-31"),
    "usas": dict(h=4, windows=8, season=4, freq="QE-DEC", train_from="2017-12-31"),
}


def step(log, name, fn, *a, **k):
    t = time.time()
    try:
        out = fn(*a, **k)
        log.append(dict(run_id=RUN_ID, step=name, status="ok", seconds=round(time.time() - t, 1),
                        detail=str(out if not hasattr(out, "shape") else out.shape)))
        print(f"[ok] {name} ({time.time() - t:.0f}s)")
        return out
    except Exception as exc:
        log.append(dict(run_id=RUN_ID, step=name, status="failed", seconds=round(time.time() - t, 1),
                        detail=f"{type(exc).__name__}: {exc}"[:300]))
        print(f"[FAILED] {name}: {exc}")
        traceback.print_exc()
        raise


def _store(df, as_of):
    df = df[df["period_end"] <= pd.Timestamp(as_of)]
    meta = (df.sort_values("period_end").groupby("series_id").last()
            .reset_index()[["series_id", "source", "measure", "level", "name", "grain"]])
    ledger.upsert_series(meta)
    ledger.append_actuals(df, vintage=ledger.now_utc())
    return df


def fetch_mts(as_of):
    return _store(load_mts(), as_of)


def live_quarters(as_of):
    """Closed fiscal quarters from FY2025 Q1 whose 45-day publication window has passed."""
    out, fy, q = [], 2025, 1
    while True:
        end = pd.Timestamp(year=fy - 1 if q == 1 else fy, month={1: 12, 2: 3, 3: 6, 4: 9}[q], day=1) + pd.offsets.MonthEnd(0)
        if end + pd.Timedelta(days=50) > pd.Timestamp(as_of):
            return out
        out.append((fy, q))
        fy, q = (fy + 1, 1) if q == 4 else (fy, q + 1)


REFRESH_YEARS = 2   # fiscal years re-pulled each run; older closed quarters do not change


def fetch_usas(as_of):
    """Each call to the Spending Explorer takes ~20 s, so only the last REFRESH_YEARS fiscal
    years are re-pulled; older quarters come from this pipeline's own stored actuals
    (themselves pulled from the API on the first run)."""
    quarters = all_quarters(live_quarters(as_of))
    stored = ledger.latest_actuals()
    stored = stored[stored["series_id"].str.startswith("usas.")] if not stored.empty else stored
    if not stored.empty:
        first_fy = quarters[-1][0] - REFRESH_YEARS + 1
        quarters = [x for x in quarters if x[0] >= first_fy]
    df = pd.concat([quarterly("budget_function", quarters), quarterly("agency", quarters)], ignore_index=True)
    if not stored.empty:
        meta = pd.read_csv(SERIES)
        old = stored.assign(period_end=pd.to_datetime(stored["period_end"]))
        old = old[old["period_end"] < df["period_end"].min()].merge(meta, on="series_id")
        df = pd.concat([old[df.columns.intersection(old.columns)], df], ignore_index=True)
    return _store(df, as_of)


def score(as_of):
    """Score every ledger forecast whose target period now has an actual."""
    fc, act = ledger.read_ledger(), ledger.latest_actuals()
    if fc.empty or act.empty:
        ledger.write_scores(pd.DataFrame())
        return 0
    act = act.rename(columns={"period_end": "target_period", "value": "actual"})
    pt = fc[fc["quantity"] == "mean"].merge(act[["series_id", "target_period", "actual"]],
                                            on=["series_id", "target_period"])
    if pt.empty:
        ledger.write_scores(pd.DataFrame())
        return 0
    bands = fc[fc["quantity"] != "mean"].pivot_table(
        index=["as_of", "data_through", "series_id", "model", "target_period"], columns="quantity", values="value").reset_index()
    sc = pt.merge(bands, on=["as_of", "data_through", "series_id", "model", "target_period"], how="left")
    sc["error"] = sc["actual"] - sc["value"]
    sc["abs_pct_error"] = (sc["error"].abs() / sc["actual"].abs()).where(sc["actual"].abs() > 0)
    for lvl, _, _ in INTERVALS:
        lo, hi = f"lo_{lvl}", f"hi_{lvl}"
        if lo in sc:
            sc[f"inside_{lvl}"] = (sc["actual"] >= sc[lo]) & (sc["actual"] <= sc[hi])
    sc["pace_flag"] = np.select([sc.get("lo_95", np.nan) > sc["actual"], sc.get("hi_95", np.nan) < sc["actual"]],
                                ["below_expected", "above_expected"], "on_pace")
    sc["scored_at"] = ledger.now_utc()
    keep = ["as_of", "data_through", "series_id", "model", "horizon", "target_period", "value", "actual", "error",
            "abs_pct_error"] + [c for c in sc.columns if c.startswith("inside_")] + ["pace_flag", "scored_at"]
    ledger.write_scores(sc[keep].rename(columns={"value": "forecast"}))
    return len(sc)


def fetch_dts(as_of):
    daily, _ = daily_total_ex_debt(fetch_withdrawals("2015-10-01"))
    daily = daily.assign(series_id="dts.total_ex_debt", level="total", name="Daily cash withdrawals excluding debt",
                         source="DTS", measure="cash_withdrawals", grain="business_day")
    return _store(daily, as_of)


def forecast_dts(daily, as_of):
    """Next 23 business days of cash withdrawals: calendar regression, intervals from its
    out-of-sample errors; plus the two daily baselines (point only)."""
    s = daily.set_index("period_end")["value"].sort_index()
    last = s.index.max()
    fut = pd.date_range(last + daily_model.BDAY, periods=23, freq=daily_model.BDAY)
    pred, _ = daily_model.fit_predict(s, fut)
    err = daily_model.backtest_errors(s)
    qs = [x for _, a, b in INTERVALS for x in (a, b)]
    q = err.groupby("step")["err"].quantile(qs).unstack()
    rows = []
    for i, d in enumerate(fut, 1):
        base = dict(series_id="dts.total_ex_debt", horizon=i, target_period=d.strftime("%Y-%m-%d"))
        rows.append({**base, "model": "calendar_regression", "quantity": "mean", "value": pred.loc[d]})
        for lvl, a, z in INTERVALS:
            rows.append({**base, "model": "calendar_regression", "quantity": f"lo_{lvl}", "value": pred.loc[d] + q.loc[i, a]})
            rows.append({**base, "model": "calendar_regression", "quantity": f"hi_{lvl}", "value": pred.loc[d] + q.loc[i, z]})
        rows.append({**base, "model": "mean_20d", "quantity": "mean", "value": s.iloc[-20:].mean()})
    out = pd.DataFrame(rows)
    out["as_of"], out["data_through"] = as_of, last.strftime("%Y-%m-%d")
    out["created_at_utc"], out["code_commit"] = ledger.now_utc(), ledger.code_commit()
    out["value"] = out["value"].round(2)
    return ledger.append_forecasts(out[["as_of", "created_at_utc", "data_through", "series_id", "model", "horizon",
                                        "target_period", "quantity", "value", "code_commit"]])


def forecast(data, as_of, name):
    p = DATASETS[name]
    long = (data.rename(columns={"series_id": "unique_id", "period_end": "ds", "value": "y"})
            [["unique_id", "ds", "y"]])
    long = long[long["ds"] >= p["train_from"]]
    # Series too short for a seasonal fit plus backtest are left out (listed in the run log).
    n = long.groupby("unique_id")["ds"].transform("size")
    long = long[n >= 2 * p["season"] + p["h"] + p["windows"]]
    last = long["ds"].max()
    H = p["h"]
    # Rolling-origin errors at each horizon size the intervals (empirical, not assumed normal).
    cv = backtest_errors(long, h=H, n_windows=p["windows"], season=p["season"], freq=p["freq"], n_jobs=N_JOBS)
    fc = point_forecasts(long, h=H, season=p["season"], freq=p["freq"], n_jobs=N_JOBS)
    models = list(MODELS)
    if p["freq"] == "ME":
        fc_c, cv_c = calendar_arima(long, h=H, n_windows=p["windows"], season=p["season"], freq=p["freq"], n_jobs=N_JOBS)
        k = ["unique_id", "ds"]
        fc = fc.merge(fc_c[k + ["arima_cal"]], on=k, how="left")
        cv = cv.merge(cv_c[k + ["cutoff", "arima_cal"]], on=k + ["cutoff"], how="left")
        models.append("arima_cal")
    fc["horizon"] = fc.groupby("unique_id").cumcount() + 1
    qs = [x for _, a, b in INTERVALS for x in (a, b)]
    rows = []
    created, commit = ledger.now_utc(), ledger.code_commit()
    for m in models:
        q = cv.assign(err=cv["y"] - cv[m]).groupby(["unique_id", "step"])["err"].quantile(qs).unstack()
        base = fc[["unique_id", "ds", "horizon", m]].rename(columns={m: "value"})
        part = [base.assign(quantity="mean")]
        b = base.merge(q.reset_index().rename(columns={"step": "horizon"}), on=["unique_id", "horizon"], how="left")
        for lvl, a, z in INTERVALS:
            part.append(b.assign(quantity=f"lo_{lvl}", value=b["value"] + b[a])[base.columns.tolist() + ["quantity"]])
            part.append(b.assign(quantity=f"hi_{lvl}", value=b["value"] + b[z])[base.columns.tolist() + ["quantity"]])
        for x in part:
            rows.append(x.assign(model=m))
    out = pd.concat(rows, ignore_index=True).rename(columns={"unique_id": "series_id", "ds": "target_period"})
    out["target_period"] = pd.to_datetime(out["target_period"]).dt.strftime("%Y-%m-%d")
    out["as_of"] = as_of
    out["data_through"] = last.strftime("%Y-%m-%d")
    out["created_at_utc"] = created
    out["code_commit"] = commit
    out["value"] = out["value"].round(2)
    cols = ["as_of", "created_at_utc", "data_through", "series_id", "model", "horizon", "target_period",
            "quantity", "value", "code_commit"]
    # Backtest summary kept alongside, so every published model has a visible track record.
    bt = cv.melt(id_vars=["unique_id", "ds", "cutoff", "y", "step"], value_vars=models, var_name="model",
                 value_name="forecast")
    bt["abs_error"] = (bt["y"] - bt["forecast"]).abs()
    summ = bt.groupby(["unique_id", "model", "step"], as_index=False).agg(mae=("abs_error", "mean"))
    sn = summ[summ.model == "seasonal_naive"][["unique_id", "step", "mae"]].rename(columns={"mae": "mae_sn"})
    summ = summ.merge(sn, on=["unique_id", "step"])
    summ["relative_mae"] = (summ["mae"] / summ["mae_sn"]).where(summ["mae_sn"] > 0)   # undefined when the baseline is perfect
    summ["as_of"] = as_of
    summ = summ.rename(columns={"unique_id": "series_id", "step": "horizon"})
    path = ledger.STORE / "backtest_summary.csv"
    if path.exists():
        old = pd.read_csv(path)
        summ = pd.concat([old[~old["series_id"].isin(summ["series_id"])], summ])
    summ.to_csv(path, index=False)
    return ledger.append_forecasts(out[cols])


def forecast_mts_v6(data, as_of):
    """Lineage v6 (fedflow/v6.py), published beside the original models as <model>_v6."""
    from fedflow import v6
    long = (data.rename(columns={"series_id": "unique_id", "period_end": "ds", "value": "y"})
            [["unique_id", "ds", "y"]])
    long = long[long["ds"] >= DATASETS["mts"]["train_from"]].copy()
    long["ds"] = pd.to_datetime(long["ds"])
    fc, bt, wts = v6.forecast(long, n_jobs=N_JOBS_V6)
    out = v6.ledger_rows(fc, bt)
    out["target_period"] = pd.to_datetime(out["target_period"]).dt.strftime("%Y-%m-%d")
    out["as_of"], out["data_through"] = as_of, long["ds"].max().strftime("%Y-%m-%d")
    out["created_at_utc"], out["code_commit"] = ledger.now_utc(), ledger.code_commit()
    out["value"] = out["value"].round(2)
    wts.rename_axis("series_id").reset_index().assign(data_through=out["data_through"].iloc[0]).to_csv(
        ledger.STORE / "v6_ensemble_weights.csv", index=False)
    return ledger.append_forecasts(out[["as_of", "created_at_utc", "data_through", "series_id", "model", "horizon",
                                        "target_period", "quantity", "value", "code_commit"]])


def already_forecast(data, prefix, v6):
    """True if the ledger already holds forecasts made from this data's latest period.
    Monthly and quarterly data change once a month or quarter, so the models are refit only
    when a new period has arrived; other daily runs fetch, score and stop there."""
    led = ledger.read_ledger()
    if led.empty:
        return False
    last = pd.to_datetime(data["period_end"]).max().strftime("%Y-%m-%d")
    m = led["series_id"].str.startswith(prefix) & (led["data_through"] == last)
    m &= led["model"].str.endswith("_v6") if v6 else ~led["model"].str.endswith("_v6")
    return bool(m.any())


def skip(log, name):
    print(f"[skip] {name}: no new data since the last forecast", flush=True)
    log.append(dict(run_id=RUN_ID, step=name, status="skipped", seconds=0, detail="no new data"))


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--as-of", default=date.today().isoformat())
    ap.add_argument("--only", choices=["mts", "usas", "dts"], help="run one source only (fetch, score, forecast)")
    a = ap.parse_args()
    log = []
    ok = True
    try:
        run = lambda k: a.only in (None, k)
        if run("mts"):
            mts = step(log, "fetch_mts", fetch_mts, a.as_of)
        if run("usas"):
            usas = step(log, "fetch_usaspending", fetch_usas, a.as_of)
        if run("dts"):
            dts = step(log, "fetch_dts", fetch_dts, a.as_of)
        step(log, "score", score, a.as_of)
        if run("mts"):
            if already_forecast(mts, "mts.", v6=False):
                skip(log, "forecast_mts")
            else:
                step(log, "forecast_mts", forecast, mts, a.as_of, "mts")
            if already_forecast(mts, "mts.", v6=True):
                skip(log, "forecast_mts_v6")
            else:
                step(log, "forecast_mts_v6", forecast_mts_v6, mts, a.as_of)
        if run("usas"):
            if already_forecast(usas, "usas.", v6=False):
                skip(log, "forecast_usaspending")
            else:
                step(log, "forecast_usaspending", forecast, usas, a.as_of, "usas")
        if run("dts"):
            step(log, "forecast_dts", forecast_dts, dts, a.as_of)
    except Exception:
        ok = False
    for r in log:
        r.update(as_of=a.as_of, started_utc=STARTED)
    ledger.log_run(log)
    sys.exit(0 if ok else 1)


RUN_ID = ledger.now_utc().replace(":", "").replace("-", "")
STARTED = ledger.now_utc()

if __name__ == "__main__":
    main()
