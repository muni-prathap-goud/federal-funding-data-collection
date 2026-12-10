"""Flat CSV files for a dashboard (Tableau, Power BI or Excel), written to dashboard_data/.

Values are in billions of dollars. Rebuild after each pipeline run:
    python dashboard_export.py

Files
  actuals.csv          every monthly Treasury series, Mar 2015 onward
  forecasts.csv        live forecasts from the ledger, latest run for each data cut-off
  live_scores.csv      each scored live forecast: miss, inside its ranges, beat the baseline
  forecast_history.csv one-month-ahead forecast vs actual, every series and month from Nov 2023:
                       replay (every version of every model) then live
  replay_by_period.csv total-outlays miss by 6-month replay period (built Dec 10, 2026)
  reconciliation.csv   monthly outlays by agency vs by budget function (must agree within $5M)
  medicaid_check.csv   assistance to governments with old vs old+new award codes
"""
from pathlib import Path

import pandas as pd

ROOT = Path(__file__).resolve().parent
STORE, OUT = ROOT / "store", ROOT / "dashboard_data"
B = 1e9
MODELS = {"seasonal_naive": "Baseline: same month last year", "ensemble": "Ensemble (original)",
          "arima_cal": "Calendar ARIMA (original)", "ets": "ETS (original)", "theta": "Theta (original)",
          "arima": "ARIMA (original)", "ensemble_v6": "Ensemble v6", "arima_v6": "ARIMA v6",
          "ets_v6": "ETS v6", "theta_v6": "Theta v6"}


def series():
    d = pd.read_csv(STORE / "dim_series.csv")
    return d[d.source == "MTS"][["series_id", "level", "name"]].rename(
        columns={"name": "series_name"})


def actuals(dim):
    a = pd.read_csv(STORE / "fact_actual.csv")
    a = a[a.series_id.str.startswith("mts.")]
    a = a.sort_values("vintage").groupby(["series_id", "period_end"], as_index=False).last()
    a["actual_bn"] = a.value / B
    return a.merge(dim, on="series_id")[["series_id", "series_name", "level", "period_end", "actual_bn"]]


def forecasts(dim):
    f = pd.read_csv(STORE / "forecast_ledger.csv", dtype={"code_commit": str})
    f = f[f.series_id.str.startswith("mts.") & f.model.isin(MODELS)]
    last = f.groupby("data_through").as_of.transform("max")
    f = f[f.as_of == last]
    w = f.pivot_table(index=["series_id", "model", "data_through", "target_period", "horizon"],
                      columns="quantity", values="value").div(B).reset_index()
    w.columns.name = None
    w = w.rename(columns={c: f"{c}_bn" for c in w.columns if c.startswith(("mean", "lo_", "hi_"))})
    w["model_name"] = w.model.map(MODELS)
    w["generation"] = w.model.str.endswith("_v6").map({True: "v6", False: "original"})
    return w.merge(dim, on="series_id")


def live_scores(dim):
    s = pd.read_csv(STORE / "forecast_score.csv")
    s = s[s.series_id.str.startswith("mts.") & s.model.isin(MODELS)].copy()
    base = s[s.model == "seasonal_naive"].set_index(["series_id", "target_period", "data_through"]).error
    key = pd.MultiIndex.from_frame(s[["series_id", "target_period", "data_through"]])
    s["baseline_miss_bn"] = base.reindex(key).abs().values / B
    s["forecast_bn"], s["actual_bn"] = s.forecast / B, s.actual / B
    s["miss_bn"] = s.error.abs() / B
    s["miss_pct"] = s.abs_pct_error * 100
    s["beat_baseline"] = s.miss_bn < s.baseline_miss_bn
    s["model_name"] = s.model.map(MODELS)
    cols = ["series_id", "series_name", "level", "model", "model_name", "data_through", "target_period",
            "horizon", "forecast_bn", "actual_bn", "miss_bn", "miss_pct", "baseline_miss_bn",
            "beat_baseline", "inside_50", "inside_80", "inside_95"]
    return s.merge(dim, on="series_id")[cols]


def replay_by_period():
    import lineage as L
    m, _ = L.long_scores("P6")
    t = m[(m.series_id == "mts.total") & (m.lineage == "ensemble")]
    live = {"P1": "v1", "P2": "v2", "P3": "v2", "P4": "v3", "P5": "v4", "P6": "v5"}
    months = {p: f"{a[:7]} to {b[:7]}" for p, a, b in L.PERIODS}
    mape = lambda d, c: ((d[c] - d.actual).abs() / d.actual.abs()).mean() * 100
    rows = []
    for p in L.ORDER:
        d = t[t.period == p]
        v1, cur = d[d.version == "v1"], d[d.version == live[p]]
        rows += [{"period": p, "months": months[p], "line": "Baseline: same month last year",
                  "version": "", "miss_pct": mape(v1, "baseline")},
                 {"period": p, "months": months[p], "line": "Ensemble never updated",
                  "version": "v1", "miss_pct": mape(v1, "forecast")},
                 {"period": p, "months": months[p], "line": "Ensemble updated each period",
                  "version": live[p], "miss_pct": mape(cur, "forecast")}]
    out = pd.DataFrame(rows)
    out["note"] = "Replay built Dec 10, 2026 with hindsight; a design check, not a track record"
    return out.round({"miss_pct": 1})


def forecast_history(dim, scores):
    """One-month-ahead forecasts for every monthly series, every month from Nov 2023:
    the replay (each version of each model, built Dec 10, 2026) followed by live scores."""
    import lineage as L
    m, _ = L.long_scores("P6")
    live = {"P1": "v1", "P2": "v2", "P3": "v2", "P4": "v3", "P5": "v4", "P6": "v5"}
    m["in_force"] = m.version == m.period.map(live)
    names = {"ets": "ETS", "theta": "Theta", "arima": "ARIMA", "ensemble": "Ensemble"}
    rep = m.assign(model_name=m.lineage.map(names) + " " + m.version, source="replay")
    base = (m[m.version == "v1"].drop_duplicates(["series_id", "target_period"])
            .assign(forecast=lambda d: d.baseline, lineage="seasonal_naive", version="",
                    model_name=MODELS["seasonal_naive"], in_force=True, source="replay"))
    rep = pd.concat([rep, base], ignore_index=True)
    rep = rep.rename(columns={"lineage": "model"})
    rep["forecast_bn"], rep["actual_bn"] = rep.forecast / B, rep.actual / B
    rep["target_period"] = rep.target_period.dt.strftime("%Y-%m-%d")
    lv = scores[scores.horizon == 1].assign(
        source="live", period="Live", one_off=False,
        version=lambda d: d.model.str.endswith("_v6").map({True: "v6", False: "original"}),
        in_force=lambda d: d.model.isin(["ensemble_v6", "arima_v6", "ets_v6", "theta_v6", "seasonal_naive"]))
    cols = ["source", "period", "series_id", "target_period", "model", "version", "model_name",
            "in_force", "one_off", "forecast_bn", "actual_bn"]
    out = pd.concat([rep[cols], lv[cols]], ignore_index=True).merge(dim, on="series_id")
    out["miss_bn"] = (out.forecast_bn - out.actual_bn).abs()
    out["miss_pct"] = out.miss_bn / out.actual_bn.abs() * 100
    return out.round({"forecast_bn": 3, "actual_bn": 3, "miss_bn": 3, "miss_pct": 2})


def reconciliation(act):
    ag = act[act.level == "agency"].groupby("period_end").actual_bn.sum()
    fn = act[act.level == "function"].groupby("period_end").actual_bn.sum()
    r = pd.DataFrame({"by_agency_bn": ag, "by_function_bn": fn}).dropna().reset_index()
    r["gap_mn"] = (r.by_agency_bn - r.by_function_bn) * 1000
    r["within_5mn"] = r.gap_mn.abs() <= 5
    return r


def medicaid_check():
    return pd.DataFrame([
        {"fiscal_year": "FY2025", "codes": "Old codes only", "assistance_bn": 902.6},
        {"fiscal_year": "FY2025", "codes": "Old and new codes", "assistance_bn": 902.7},
        {"fiscal_year": "FY2026", "codes": "Old codes only", "assistance_bn": 272.2},
        {"fiscal_year": "FY2026", "codes": "Old and new codes", "assistance_bn": 922.2}]).assign(
        scope="Assistance to state and local governments, first three quarters (USAspending)")


if __name__ == "__main__":
    OUT.mkdir(exist_ok=True)
    dim = series()
    act = actuals(dim)
    ls = live_scores(dim)
    files = {"actuals": act, "forecasts": forecasts(dim), "live_scores": ls,
             "forecast_history": forecast_history(dim, ls),
             "replay_by_period": replay_by_period(), "reconciliation": reconciliation(act),
             "medicaid_check": medicaid_check()}
    for name, df in files.items():
        df.to_csv(OUT / f"{name}.csv", index=False)
        print(f"{name}.csv  {len(df):,} rows")
