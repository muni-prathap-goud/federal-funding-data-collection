"""Model lineages: every model improves version by version, and the models are also compared.

Each fix found in a review is applied to every model (ETS, Theta, ARIMA, and the ensemble
built from them), so each model has its own history: v1, v2, v3 ... The baseline ("same
month last year") never changes; it is the bar.

  vertical   - each model against its own previous version, on the period the new version
               was made for (did the fix help this model?)
  horizontal - the current versions against each other, per period and per year (champion)

Calendar fixes work for every model through the data: the payment-date effect is estimated
per series from training data only (year-on-year change regressed on year-on-year change in
the shift count), removed before fitting, and added back to the forecast.

    .venv/bin/python lineage.py run      # forecasts for every version (about 40 minutes)
    .venv/bin/python lineage.py report --upto P5
"""
import argparse
import warnings

import numpy as np
import pandas as pd

warnings.filterwarnings("ignore")

from statsforecast import StatsForecast
from statsforecast.models import AutoARIMA, AutoETS, AutoTheta

from fedflow import ledger
from fedflow.calendar import shift, shift_business, shift_weekend
from fedflow.config import STORE

MEMBERS = ["ets", "theta", "arima"]
LINEAGES = MEMBERS + ["ensemble"]
# data setup per version, and the period it starts in (written from MODEL_CHANGELOG.md reviews)
VERSIONS = {
    "v1": dict(start="P1", cal=None, clean=False, weighted=False),
    "v2": dict(start="P2", cal="all", clean=False, weighted=True),
    "v3": dict(start="P4", cal="weekend", clean=False, weighted=True),
    "v4": dict(start="P5", cal="business", clean=True, weighted=True),
    "v5": dict(start="P6", cal="business", clean=True, weighted=True, share=True),
}
CAL = {"all": shift, "weekend": shift_weekend, "business": shift_business}
OUT = STORE / "lineage_mts.csv"
# Upgrade periods: 6 months each. Each version is first judged on the period it starts in.
PERIODS = [
    ("P1", "2023-11-30", "2024-04-30"),
    ("P2", "2024-05-31", "2024-10-31"),
    ("P3", "2024-11-30", "2025-04-30"),
    ("P4", "2025-05-31", "2025-10-31"),
    ("P5", "2025-11-30", "2026-04-30"),
    ("P6", "2026-05-31", "2026-10-31"),
]
ORDER = [p for p, _, _ in PERIODS]
BASELINE = "seasonal_naive"


def history():
    a = ledger.latest_actuals()
    a = a[a["series_id"].str.startswith("mts.")].copy()
    a["ds"] = pd.to_datetime(a["period_end"])
    a = a[a["ds"] >= "2015-10-31"]
    return (a.rename(columns={"series_id": "unique_id", "value": "y"})[["unique_id", "ds", "y"]]
            .sort_values(["unique_id", "ds"]).reset_index(drop=True))


def cal_beta(train, fn):
    """Per series: dollars per shifted payment date, from year-on-year changes (training only)."""
    t = train.copy()
    t["s"] = [fn(d) for d in t["ds"]]
    g = t.groupby("unique_id")
    dy, ds = t["y"] - g["y"].shift(12), t["s"] - g["s"].shift(12)
    ok = dy.notna() & (ds != 0)
    num = (dy * ds).where(ok, 0).groupby(t["unique_id"]).sum()
    den = (ds ** 2).where(ok, 0).groupby(t["unique_id"]).sum()
    return (num / den.replace(0, np.nan)).fillna(0.0)


def cal_share(train, fn):
    """v5: per series, the calendar effect as a share of the series' average month over the
    previous 12 months (training only). Returns (share, level now) per series."""
    t = train.copy()
    t["s"] = [fn(d) for d in t["ds"]]
    g = t.groupby("unique_id")
    lvl = g["y"].transform(lambda y: y.rolling(12).mean().shift(1))
    dy, ds = (t["y"] - g["y"].shift(12)) / lvl, t["s"] - g["s"].shift(12)
    ok = dy.notna() & (ds != 0) & (lvl.abs() > 0)
    num = (dy * ds).where(ok, 0).groupby(t["unique_id"]).sum()
    den = (ds ** 2).where(ok, 0).groupby(t["unique_id"]).sum()
    return (num / den.replace(0, np.nan)).fillna(0.0), lvl


def run_version(name, raw, cutoffs, n_jobs=8):
    cfg = VERSIONS[name]
    data = raw
    if cfg["clean"]:
        from fedflow.events import clean_training
        data = clean_training(raw)
    fn = CAL.get(cfg["cal"])
    sf = StatsForecast(models=[AutoETS(season_length=12, alias="ets"), AutoTheta(season_length=12, alias="theta"),
                               AutoARIMA(season_length=12, alias="arima")], freq="ME", n_jobs=n_jobs)
    rows = []
    for c in cutoffs:
        train = data[data["ds"] <= c].copy()
        target = c + pd.offsets.MonthEnd(1)
        if fn and cfg.get("share"):
            k, lvl = cal_share(train, fn)
            kk = train["unique_id"].map(k)
            train["y"] = train["y"] - (kk * lvl.fillna(0)).values * [fn(d) for d in train["ds"]]
            beta = k * train.groupby("unique_id")["y"].apply(lambda y: y.tail(12).mean())
        elif fn:
            beta = cal_beta(train, fn)
            train["y"] = train["y"] - train["unique_id"].map(beta) * [fn(d) for d in train["ds"]]
        fc = sf.forecast(df=train[["unique_id", "ds", "y"]], h=1)
        fc = fc.reset_index() if "unique_id" not in fc.columns else fc
        if fn:
            add = fc["unique_id"].map(beta) * fn(target)
            for m in MEMBERS:
                fc[m] = fc[m] + add
        fc["cutoff"], fc["version"] = c, name
        rows.append(fc)
        print(f"{name} {target.date()}", flush=True)
    return pd.concat(rows, ignore_index=True)


def run(months=36):
    """v1 is taken from the plain replay (replay.py); later versions are forecast only from
    their own start period, which is all the comparisons need."""
    start = {p: pd.Timestamp(a) for p, a, _ in PERIODS}
    raw = history()
    last = raw["ds"].max()
    cutoffs = [last - pd.offsets.MonthEnd(k) for k in range(months, 0, -1)]
    rep = pd.read_csv(STORE / "replay_mts.csv", parse_dates=["target_period", "data_through"])
    v1 = (rep[rep["model"].isin(MEMBERS)]
          .pivot_table(index=["series_id", "target_period", "data_through"], columns="model", values="forecast")
          .reset_index().rename(columns={"series_id": "unique_id", "target_period": "ds", "data_through": "cutoff"}))
    v1["version"] = "v1"
    parts = [v1]
    for v, cfg in VERSIONS.items():
        if v == "v1":
            continue
        cs = [c for c in cutoffs if c + pd.offsets.MonthEnd(1) >= start[cfg["start"]]]
        parts.append(run_version(v, raw, cs))
        pd.concat(parts, ignore_index=True).to_csv(OUT.with_suffix(".partial.csv"), index=False)
    out = pd.concat(parts, ignore_index=True)
    out = out.merge(raw.rename(columns={"y": "actual"}), on=["unique_id", "ds"])
    out.rename(columns={"unique_id": "series_id", "ds": "target_period"}).to_csv(OUT, index=False)


def with_ensembles(df):
    """Ensemble per version: equal weights (v1) or weights from each member's past misses
    (up to 12 scored months, at least 3; only months before the one being forecast)."""
    df = df.sort_values(["version", "series_id", "target_period"]).copy()
    eq = df[MEMBERS].mean(axis=1)
    inv = {}
    for m in MEMBERS:
        past = (df[m] - df["actual"]).abs().groupby([df["version"], df["series_id"]]).transform(
            lambda e: e.shift(1).rolling(12, min_periods=3).mean())
        inv[m] = (1 / past)
    tot = sum(inv.values())
    w = sum(df[m] * inv[m] for m in MEMBERS) / tot
    weighted = df["version"].map(lambda v: VERSIONS[v]["weighted"])
    df["ensemble"] = np.where(weighted & w.notna(), w, eq)
    return df


def _one_offs():
    try:
        from fedflow.events import one_off_cells
    except ImportError:   # the event register starts in v4
        return set()
    return one_off_cells()


def long_scores(upto):
    df = with_ensembles(pd.read_csv(OUT, parse_dates=["target_period", "cutoff"]))
    df["period"] = None
    for p, a, b in PERIODS:
        df.loc[df["target_period"].between(a, b), "period"] = p
    keep = ORDER[:ORDER.index(upto) + 1]
    df = df[df["period"].isin(keep)]
    base = pd.read_csv(STORE / "replay_mts.csv", parse_dates=["target_period"])
    base = base[base["model"] == BASELINE].set_index(["series_id", "target_period"])["forecast"]
    df["baseline"] = base.reindex(pd.MultiIndex.from_frame(df[["series_id", "target_period"]])).values
    cells = _one_offs()
    df["one_off"] = [(s, d) in cells for s, d in zip(df["series_id"], df["target_period"])]
    m = df.melt(id_vars=["version", "series_id", "target_period", "period", "actual", "baseline", "one_off"],
                value_vars=LINEAGES, var_name="lineage", value_name="forecast")
    return m, keep


def score(m):
    """Median relative error across series (model miss / baseline miss), one-off months removed."""
    m = m[~m["one_off"]]
    g = m.assign(ae=(m["forecast"] - m["actual"]).abs(), be=(m["baseline"] - m["actual"]).abs())
    s = g.groupby(["lineage", "version", "period", "series_id"])[["ae", "be"]].mean()
    return (s["ae"] / s["be"]).groupby(level=[0, 1, 2]).median()


def report(upto):
    m, keep = long_scores(upto)
    sc = score(m).unstack("period")[keep].round(3)
    print("Every version of every model, by period (one-off months removed; < 1 beats last year's number):")
    print(sc.to_string())
    print("\nVertical: each model's new version against its previous version, on the new version's first period")
    vs = list(VERSIONS)
    for lin in LINEAGES:
        for a, b in zip(vs, vs[1:]):
            p = VERSIONS[b]["start"]
            if p in keep:
                old, new = sc.loc[(lin, a), p], sc.loc[(lin, b), p]
                print(f"  {lin:9s} {a}->{b} in {p}: {old:.3f} -> {new:.3f}  ({'better' if new < old else 'worse'})")
    print("\nHorizontal: the current version of each model, per period; best = champion")
    cur = {p: max((v for v in vs if ORDER.index(VERSIONS[v]['start']) <= ORDER.index(p)), key=vs.index) for p in keep}
    rows = []
    for p in keep:
        row = {lin: sc.loc[(lin, cur[p]), p] for lin in LINEAGES}
        rows.append(dict(period=p, version=cur[p], **row, champion=min(row, key=row.get)))
    print(pd.DataFrame(rows).to_string(index=False))


def add_version(name, months=36):
    """Forecast one new version from its start period and merge it into lineage_mts.csv."""
    start = {p: pd.Timestamp(a) for p, a, _ in PERIODS}[VERSIONS[name]["start"]]
    raw = history()
    last = raw["ds"].max()
    cutoffs = [c for c in (last - pd.offsets.MonthEnd(k) for k in range(months, 0, -1))
               if c + pd.offsets.MonthEnd(1) >= start]
    new = run_version(name, raw, cutoffs).merge(raw.rename(columns={"y": "actual"}), on=["unique_id", "ds"])
    new = new.rename(columns={"unique_id": "series_id", "ds": "target_period"})
    old = pd.read_csv(OUT, parse_dates=["target_period", "cutoff"])
    pd.concat([old[old["version"] != name], new[old.columns]], ignore_index=True).to_csv(OUT, index=False)


if __name__ == "__main__":
    p = argparse.ArgumentParser()
    p.add_argument("cmd", choices=["run", "report", "add"])
    p.add_argument("--version")
    p.add_argument("--upto", default="P4")
    a = p.parse_args()
    if a.cmd == "run":
        run()
    elif a.cmd == "add":
        add_version(a.version)
    else:
        report(a.upto)
