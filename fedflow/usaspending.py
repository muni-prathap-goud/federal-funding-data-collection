"""USAspending Spending Explorer: quarterly obligations by budget function and agency.

Values from the API are cumulative within the fiscal year; flows are differenced here.
All history comes from the API (FY2017 Q2 is the first quarter it serves), so the
pipeline needs no files from the older project. The first run pulls every quarter; later
runs re-pull only recent fiscal years (see run_pipeline.fetch_usas). "Unreported Data" (null id) is kept
as its own series so it cannot contaminate totals.
"""
import pandas as pd

from .config import USASPENDING
from .http import request_json

FIRST = (2017, 2)   # earliest fiscal quarter the Spending Explorer returns


def _quarter_end(fy, q):
    m = {1: 12, 2: 3, 3: 6, 4: 9}[q]
    y = fy - 1 if q == 1 else fy
    return pd.Timestamp(year=y, month=m, day=1) + pd.offsets.MonthEnd(0)


def pull(kind, fy, q):
    d = request_json("POST", USASPENDING + "/api/v2/spending/",
                     json={"type": kind, "filters": {"fy": str(fy), "quarter": str(q)}}, pause=1.5)
    rows = [{"code": r.get("code"), "name": r["name"], "cum": r["amount"]} for r in d["results"]]
    df = pd.DataFrame(rows)
    df["fy"], df["quarter"] = fy, q
    return df


def all_quarters(live_quarters):
    """FY2017 Q2 up to the last closed quarter in live_quarters."""
    last = max(live_quarters) if live_quarters else (2024, 4)
    out, fy, q = [], *FIRST
    while (fy, q) <= last:
        out.append((fy, q))
        fy, q = (fy + 1, 1) if q == 4 else (fy, q + 1)
    return out


def quarterly(kind, quarters):
    """Flows for the given (fy, quarter) list; each fiscal year must start at Q1 (or FY2017 Q2)."""
    parts = [pull(kind, fy, q) for fy, q in quarters]
    df = pd.concat(parts, ignore_index=True)
    df["code"] = df["code"].where(df["code"].notna() & (df["code"].astype(str) != "nan"), "unreported")
    if kind == "agency":
        df["code"] = df["code"].astype(str).str.lstrip("0").replace("", "0")
    df = df.groupby(["fy", "quarter", "code"], as_index=False).agg(name=("name", "last"), cum=("cum", "sum"))
    df = df.sort_values(["code", "fy", "quarter"])
    prev = df.groupby(["code", "fy"])["cum"].shift(1)
    df["value"] = df["cum"] - prev.where(df["quarter"] > 1, 0).fillna(0)
    # FY2017 Q2 has no Q1 to difference against: drop it as a flow.
    df = df[~((df["fy"] == 2017) & (df["quarter"] <= 2))]
    level = "function" if kind == "budget_function" else "agency"
    df["series_id"] = "usas." + level + "." + df["code"].astype(str)
    df["level"] = level
    df["period_end"] = [_quarter_end(f, q) for f, q in zip(df["fy"], df["quarter"])]
    df["source"], df["measure"], df["grain"] = "USAspending", "obligations", "quarter"
    return df[["series_id", "level", "name", "period_end", "value", "cum", "source", "measure", "grain"]]
