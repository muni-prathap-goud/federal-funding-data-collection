"""Replay the past: for each of the last N months, forecast it using only data available
before it, then compare with what Treasury published.

    .venv/bin/python replay.py              # 36 months, one month ahead, all monthly series

Months are split in two, and the split is the rule that keeps the improvement loop honest:
  dev   - the older months. Look at errors here, research why, change the models.
  test  - the most recent 12 months. Locked: a model change is never judged or tuned on
          them; they are scored once per model version and reported as they come out.
Output: store/replay_mts.csv (one row per series, month and model) and a printed summary.
"""
import argparse
import warnings

import pandas as pd

warnings.filterwarnings("ignore")

from fedflow import ledger
from fedflow.config import STORE
from fedflow.models import backtest_errors, calendar_arima

MODEL_COLS = ["seasonal_naive", "ets", "theta", "arima", "ensemble", "arima_cal"]
TEST_MONTHS = 12


def run(months, n_jobs):
    a = ledger.latest_actuals()
    a = a[a["series_id"].str.startswith("mts.")].copy()
    a["ds"] = pd.to_datetime(a["period_end"])
    a = a[a["ds"] >= "2015-10-31"]
    long = (a.rename(columns={"series_id": "unique_id", "value": "y"})[["unique_id", "ds", "y"]]
            .sort_values(["unique_id", "ds"]))
    cv = backtest_errors(long, h=1, n_windows=months, season=12, freq="ME", n_jobs=n_jobs)
    _, cc = calendar_arima(long, h=1, n_windows=months, season=12, freq="ME", n_jobs=n_jobs)
    cv = cv.merge(cc[["unique_id", "ds", "arima_cal"]], on=["unique_id", "ds"])
    out = cv.melt(id_vars=["unique_id", "ds", "cutoff", "y"], value_vars=MODEL_COLS,
                  var_name="model", value_name="forecast")
    out = out.rename(columns={"unique_id": "series_id", "ds": "target_period", "y": "actual",
                              "cutoff": "data_through"})
    test_from = sorted(out["target_period"].unique())[-TEST_MONTHS]
    out["period"] = (out["target_period"] >= test_from).map({True: "test", False: "dev"})
    out["error"] = out["forecast"] - out["actual"]
    out["abs_pct_error"] = (out["error"].abs() / out["actual"].abs()).where(out["actual"].abs() > 0)
    out["code_commit"] = ledger.code_commit()
    out.to_csv(STORE / "replay_mts.csv", index=False)
    return out


def summary(out):
    tot = out[out["series_id"] == "mts.total"]
    print("Total outlays, average miss ($B) by period:")
    print(tot.groupby(["period", "model"])["error"].apply(lambda e: round(e.abs().mean() / 1e9, 1))
          .unstack(0).to_string())
    mae = out.assign(ae=out["error"].abs()).groupby(["period", "series_id", "model"])["ae"].mean().unstack()
    beats = mae.drop(columns="seasonal_naive").lt(mae["seasonal_naive"], axis=0).groupby(level=0).mean()
    print("\nShare of the 50 series where each model beat 'same month last year':")
    print((beats * 100).round(0).T.to_string())


if __name__ == "__main__":
    p = argparse.ArgumentParser()
    p.add_argument("--months", type=int, default=36)
    p.add_argument("--jobs", type=int, default=4)
    a = p.parse_args()
    summary(run(a.months, a.jobs))
