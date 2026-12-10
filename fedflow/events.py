"""Known shocks, from fedflow/events.csv, mapped to the monthly Treasury series they hit.

Two uses:
  one_off_cells()  - (series, month) pairs that are one-offs or accounting entries. They stay
                     in every report, but model selection is scored without them.
  clean_training() - a copy of the history with event months replaced by the median of the
                     same calendar month in up to 3 earlier non-event years, so models learn
                     the normal pattern. Actuals used for scoring are never changed.
"""
import pandas as pd

# event_id -> series ids it hits ("ALL" = every monthly Treasury series)
SERIES = {
    "covid_relief": "ALL",
    "fdic_2023": ["mts.agency.5572", "mts.function.200"],
    "student_loan_reestimate_2024": ["mts.agency.2639", "mts.function.230", "mts.total"],
    "sba_2024_05": ["mts.agency.4455", "mts.function.220"],
    "education_reestimate_2025_09": ["mts.agency.2639", "mts.function.230", "mts.total"],
    "education_reestimate_2017_06": ["mts.agency.2639", "mts.function.230", "mts.total"],
    "education_forgiveness_2022_09": ["mts.agency.2639", "mts.function.230", "mts.total"],
    "education_reestimate_2023_07": ["mts.agency.2639", "mts.function.230", "mts.total"],
    "education_reversal_2023_08": ["mts.agency.2639", "mts.function.230", "mts.total"],
    "education_reestimate_2026_06": ["mts.agency.2639", "mts.function.230", "mts.total"],
    "sba_2026_06": ["mts.agency.4455"],
}
ONE_OFF_KINDS = {"one_off", "accounting"}


def _events():
    from .config import ROOT
    e = pd.read_csv(ROOT / "fedflow" / "events.csv", parse_dates=["start", "end"])
    return e[e["event_id"].isin(SERIES)]


def _cells(kinds=None, series_all=()):
    out = set()
    for _, ev in _events().iterrows():
        if kinds and ev["kind"] not in kinds:
            continue
        ids = series_all if SERIES[ev["event_id"]] == "ALL" else SERIES[ev["event_id"]]
        for m in pd.date_range(ev["start"], ev["end"], freq="ME"):
            out.update((s, m) for s in ids)
    return out


def one_off_cells():
    return _cells(ONE_OFF_KINDS)


def clean_training(long):
    """long: unique_id, ds (month end), y. Returns the same frame with event months replaced.

    COVID months: straight line between the same calendar month in the nearest non-event year
    before (2019) and after (2022); both precede every replay cutoff (Oct 2023 onward).
    One-offs: median of the same calendar month in up to 3 earlier non-event years (no later
    data is used, since a one-off can sit close to the forecast date).
    """
    df = long.copy()
    covid = _cells(series_all=df["unique_id"].unique(), kinds={"policy_shock"})
    other = _cells(series_all=df["unique_id"].unique(), kinds=ONE_OFF_KINDS)
    vals = df.set_index(["unique_id", "ds"])["y"]
    bad = covid | other
    for i in df.index:
        u, d = df.at[i, "unique_id"], df.at[i, "ds"]
        if (u, d) not in bad or (u == "mts.total" and (u, d) not in covid):
            continue
        same = lambda k: d + pd.DateOffset(years=k) + pd.offsets.MonthEnd(0)
        if (u, d) in covid:
            kb = next((k for k in range(1, 4) if (u, same(-k)) in vals.index and (u, same(-k)) not in bad), None)
            ka = next((k for k in range(1, 4) if (u, same(k)) in vals.index and (u, same(k)) not in bad), None)
            if kb and ka:
                yb, ya = vals[(u, same(-kb))], vals[(u, same(ka))]
                df.at[i, "y"] = yb + (ya - yb) * kb / (kb + ka)
                continue
        ok = [vals[(u, same(-k))] for k in range(1, 8)
              if (u, same(-k)) in vals.index and (u, same(-k)) not in bad][:3]
        if ok:
            df.at[i, "y"] = float(pd.Series(ok).median())
    # Total outlays in a one-off month: remove only the agencies' abnormal excess, so the
    # rest of that month (and its growth) stays as it was.
    cleaned = df.set_index(["unique_id", "ds"])["y"]
    for _, ev in _events().iterrows():
        ids = SERIES[ev["event_id"]]
        if ids == "ALL" or "mts.total" not in ids or ev["kind"] not in ONE_OFF_KINDS:
            continue
        for d in pd.date_range(ev["start"], ev["end"], freq="ME"):
            excess = sum(vals[(a, d)] - cleaned[(a, d)] for a in ids
                         if a.startswith("mts.agency.") and (a, d) in vals.index)
            j = df.index[(df["unique_id"] == "mts.total") & (df["ds"] == d)]
            df.loc[j, "y"] = df.loc[j, "y"] - excess
    return df
