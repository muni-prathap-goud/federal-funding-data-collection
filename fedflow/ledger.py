"""The append-only record: actuals with vintages, forecasts, scores, run log.

Rules: forecast rows are never edited or deleted; a rerun for the same as-of date, data
through-date and model writes nothing new (natural-key dedupe), but a same-day rerun after
new data arrives adds a new set; actuals keep every vintage seen.
"""
import hashlib
import subprocess
from datetime import datetime, timezone

import pandas as pd

from .config import ACTUALS, LEDGER, RUN_LOG, SCORES, SERIES, STORE

LEDGER_KEY = ["as_of", "data_through", "series_id", "model", "target_period", "quantity"]
ACTUAL_KEY = ["series_id", "period_end", "vintage"]


def now_utc():
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def code_commit():
    try:
        return subprocess.check_output(["git", "rev-parse", "--short", "HEAD"], text=True).strip()
    except Exception:
        return "unknown"


def _read(path, dates=()):
    if not path.exists():
        return pd.DataFrame()
    return pd.read_csv(path, parse_dates=list(dates), dtype={"quantity": str})


def _append(path, new, key):
    old = _read(path)
    if not old.empty:
        for c in key:
            if c in old.columns and "period" in c or c in ("as_of", "vintage"):
                old[c] = old[c].astype(str)
        probe = new.copy()
        for c in key:
            probe[c] = probe[c].astype(str)
            old[c] = old[c].astype(str)
        seen = set(map(tuple, old[key].values))
        new = new[[tuple(r) not in seen for r in probe[key].values]]
    if new.empty:
        return 0
    new.to_csv(path, mode="a", header=not path.exists(), index=False)
    return len(new)


def upsert_series(meta):
    old = _read(SERIES)
    allm = pd.concat([old, meta]).drop_duplicates("series_id", keep="last").sort_values("series_id")
    allm.to_csv(SERIES, index=False)


def append_actuals(df, vintage):
    """Store a value only when it is new or differs from the latest stored vintage."""
    df = df[["series_id", "period_end", "value"]].copy()
    df["period_end"] = pd.to_datetime(df["period_end"]).dt.strftime("%Y-%m-%d")
    old = _read(ACTUALS)
    if not old.empty:
        latest = (old.sort_values("vintage").groupby(["series_id", "period_end"], as_index=False).last())
        m = df.merge(latest[["series_id", "period_end", "value"]], on=["series_id", "period_end"],
                     how="left", suffixes=("", "_old"))
        changed = m["value_old"].isna() | ((m["value"] - m["value_old"]).abs() > 0.5)
        df = m.loc[changed, ["series_id", "period_end", "value"]]
    df["vintage"] = vintage
    return _append(ACTUALS, df, ACTUAL_KEY)


def latest_actuals():
    a = _read(ACTUALS)
    if a.empty:
        return a
    return a.sort_values("vintage").groupby(["series_id", "period_end"], as_index=False).last()


def append_forecasts(df):
    return _append(LEDGER, df, LEDGER_KEY)


def read_ledger():
    return _read(LEDGER)


def write_scores(df):
    df.to_csv(SCORES, index=False)   # scores are derived, so they are recomputed in full


def log_run(rows):
    pd.DataFrame(rows).to_csv(RUN_LOG, mode="a", header=not RUN_LOG.exists(), index=False)


def checksum(df):
    return hashlib.sha256(pd.util.hash_pandas_object(df, index=False).values.tobytes()).hexdigest()[:12]
