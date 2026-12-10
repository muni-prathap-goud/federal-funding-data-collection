"""Monthly Treasury Statement loaders (Treasury Fiscal Data API, no key).

Table 5 gives net outlays by agency, table 9 by budget function. Both report the
month's own flow, so no differencing is needed. Series are keyed on Treasury's
line codes because classification ids and names change over time.
"""
import pandas as pd

from .config import FISCAL_DATA
from .http import request_json

_T5 = dict(path="/v1/accounting/mts/mts_table_5",
           filt="data_type_cd:eq:T,sequence_level_nbr:eq:2",
           value="current_month_net_outly_amt", lo=1060, hi=5690, level="agency")
_T9 = dict(path="/v1/accounting/mts/mts_table_9",
           filt="record_type_cd:eq:F",
           value="current_month_rcpt_outly_amt", lo=140, hi=330, level="function")


def _fetch(spec, since):
    rows, page = [], 1
    while True:
        d = request_json("GET", FISCAL_DATA + spec["path"], params={
            "filter": f"{spec['filt']},record_date:gte:{since}",
            "fields": f"record_date,classification_desc,line_code_nbr,src_line_nbr,{spec['value']}",
            "sort": "record_date,src_line_nbr", "page[size]": 10000, "page[number]": page})
        rows += d["data"]
        if page >= d["meta"]["total-pages"]:
            break
        page += 1
    df = pd.DataFrame(rows)
    df["line"] = df["line_code_nbr"].astype(int)
    df = df[(df["line"] >= spec["lo"]) & (df["line"] <= spec["hi"])].copy()
    df["value"] = pd.to_numeric(df[spec["value"]], errors="coerce")   # the API sends the text "null"
    df["period_end"] = pd.to_datetime(df["record_date"])
    df["name"] = df["classification_desc"].str.replace(r"^Total--", "", regex=True)
    df["level"] = spec["level"]
    df["series_id"] = "mts." + spec["level"] + "." + df["line"].astype(str)
    return df[["series_id", "level", "name", "period_end", "value"]].dropna(subset=["value"])


def load_mts(since="2015-03-01"):
    """Monthly net outlays in dollars: agencies, functions and their total."""
    ag, fn = _fetch(_T5, since), _fetch(_T9, since)
    tot_a = ag.groupby("period_end", as_index=False)["value"].sum()
    tot_f = fn.groupby("period_end", as_index=False)["value"].sum()
    # The two tables classify the same outlays two ways, so their totals must agree.
    chk = tot_a.merge(tot_f, on="period_end", suffixes=("_a", "_f"))
    gap = (chk["value_a"] - chk["value_f"]).abs().max()
    if not chk.empty and gap > 5e6:
        raise ValueError(f"MTS agency and function totals differ by up to ${gap:,.0f}")
    tot = tot_a.assign(series_id="mts.total", level="total", name="Total net outlays")
    out = pd.concat([tot, ag, fn], ignore_index=True)
    out["source"], out["measure"], out["grain"] = "MTS", "net_outlays", "month"
    return out
