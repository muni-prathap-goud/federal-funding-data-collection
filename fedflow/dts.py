"""Daily Treasury Statement: cash withdrawals from the Treasury General Account.

Night-one series is the daily total excluding debt redemption, which is robust to
Treasury's 23 waves of category renames. Program-level lines need the crosswalk
(planned). Rules: withdrawals only; sum transaction_today_amt; drop total rows
(transaction_catg is the text "null"), sub-totals, public debt redemptions,
transfers, and rows whose account type is itself a total. Values are $ millions.
"""
import pandas as pd

from .config import FISCAL_DATA
from .http import request_json

PATH = "/v1/accounting/dts/deposits_withdrawals_operating_cash"


def fetch_withdrawals(since="2015-10-01"):
    rows, page = [], 1
    while True:
        d = request_json("GET", FISCAL_DATA + PATH, params={
            "filter": f"record_date:gte:{since},transaction_type:eq:Withdrawals",
            "fields": "record_date,account_type,transaction_catg,transaction_today_amt,src_line_nbr",
            "sort": "record_date,src_line_nbr", "page[size]": 10000, "page[number]": page}, pause=1.2)
        rows += d["data"]
        if page >= d["meta"]["total-pages"]:
            break
        page += 1
    return pd.DataFrame(rows)


def daily_total_ex_debt(raw):
    df = raw.copy()
    cat, acct = df["transaction_catg"].fillna("null"), df["account_type"].fillna("")
    drop = (cat.eq("null") | cat.str.contains("Sub-Total|Subtotal|Total", case=False)
            | cat.str.contains("Public Debt Cash Redemp", case=False)
            | cat.str.contains(r"^Transfers? to", case=False)
            | acct.str.contains("Total|Short-Term Cash", case=False))
    df = df[~drop]
    df["value"] = pd.to_numeric(df["transaction_today_amt"], errors="coerce") * 1e6
    out = df.groupby("record_date", as_index=False)["value"].sum()
    out["period_end"] = pd.to_datetime(out["record_date"])
    # Check against Treasury's own total row minus debt redemption, where both exist.
    tot = raw[raw["account_type"].fillna("").str.contains("Total") & raw["transaction_catg"].fillna("null").eq("null")]
    return out[["period_end", "value"]], tot
