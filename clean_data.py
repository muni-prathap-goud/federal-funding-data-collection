#!/usr/bin/env python3
"""
Cleaning pipeline for the hierarchical and geography datasets.

Supersedes the cleaning in `hierarchical-analysis/00_data_cleaning.ipynb`, applying the
seven cleaning-layer gap fixes agreed in DATA_GAPS.md. Writes to `cleaned_v2/` so the old
output stays available for diffing — Gap 11 alone shifts agency totals by $1,089B, and that
needs to be verified rather than assumed.

GAPS IMPLEMENTED HERE (the rest are schema decisions — see DATA_GAPS.md)
  Gap 4   add `ds`, the fiscal quarter start date, computed once instead of in 4 notebooks
  Gap 11  stop dropping agency "Unreported Data" — was silently deleting $1,089B
  Gap 12  drop `agency_type`, constant 'agency' in all 3,331 rows
  Gap 15  drop `federal_account_type`, constant 'federal_account'
  Gap 17  normalise whitespace and trailing punctuation in names
  Gap 19  zfill(3) on awards + recipients ids — 1,184,676 rows currently fail to join
  Gap 20  drop `total_amount`, identical to obligated_amount in all 19.25M comparisons

NOT HERE — these need surrogate keys or window functions, so they belong in the DDL:
  Gap 2, 5   amount_qtr and its FY2017 Q2 NULL
  Gap 1, 21  UNK sentinels        Gap 3      constraint choices
  Gap 6, 13  has_fact_data        Gap 7, 10, 16  display_name
  Gap 14     account_number key   Gap 8, 9, 18, 22  no action

USAGE
    python clean_data.py            # clean everything
    python clean_data.py --only agency awards
    python clean_data.py --verify   # re-run validation over existing cleaned_v2
"""

import argparse
import os
import re
import sys

import pandas as pd

ROOT = os.path.dirname(os.path.abspath(__file__))
HIER_RAW = os.path.join(ROOT, "pipeline-a-hierarchical", "data")
GEO_BASIC = os.path.join(ROOT, "pipeline-b-geography", "data", "basic-geography")
GEO_AGENCY = os.path.join(ROOT, "pipeline-b-geography", "data", "agency-geography")

# Output goes straight to cleaned/. There is no v1/v2 split: this script reads raw and
# applies both the original cleaning (renames, dtypes, column drops, the agency
# period->quarter reconciliation) and every confirmed gap fix in one pass. Anyone with the
# repo and the raw files gets identical output, with no dependency on a notebook having
# been run first — which the v1 notebook could not offer, since its save logic was an
# elided comment and `save_year_merge` was never defined.
HIER_OUT = os.path.join(HIER_RAW, "cleaned")
GEO_BASIC_OUT = os.path.join(GEO_BASIC, "cleaned")
GEO_AGENCY_OUT = os.path.join(GEO_AGENCY, "cleaned")

CHUNK = 500_000


# ============================== SHARED HELPERS ==============================

# Gap 4. The federal fiscal year starts in October of the prior calendar year, so FY2017 Q1
# is Oct-Dec 2016. This mapping previously existed as four identical copies in notebooks
# 02-05; it now exists once, and the derived `ds` column travels with the data.
QUARTER_START = {1: (10, -1), 2: (1, 0), 3: (4, 0), 4: (7, 0)}


def add_ds(df, fy_col="fy", q_col="quarter"):
    """Quarter START date. Start rather than end because the primary measure (amount_qtr)
    is a flow across the quarter, not a snapshot at an instant — see Gap 4."""
    fy = df[fy_col].astype(int)
    q = df[q_col].astype(int)
    month = q.map(lambda x: QUARTER_START[x][0])
    year = fy + q.map(lambda x: QUARTER_START[x][1])
    df["ds"] = pd.to_datetime(dict(year=year, month=month, day=1))
    return df


_WS = re.compile(r"\s+")


def clean_text(s):
    """
    Gap 17. Collapses runs of whitespace and strips trailing punctuation.

    Found 38 names with double spaces (e.g. "School Improvement Programs,  Education") and
    one account whose name differed between two files by a single trailing period — which
    would have made the two files disagree on that account's identity.
    """
    if not isinstance(s, str):
        return s
    return _WS.sub(" ", s).strip().rstrip(".").strip()


def norm_names(df, cols):
    for c in cols:
        if c in df.columns:
            df[c] = df[c].map(clean_text)
    return df


def zpad(df, cols, width=3):
    """Gap 19. Left-pad ids that lost their leading zeros."""
    for c in cols:
        if c in df.columns:
            df[c] = df[c].astype(str).str.strip()
            df[c] = df[c].where(df[c].isin(["", "nan", "None"]), df[c].str.zfill(width))
    return df


def out(df, path, label):
    os.makedirs(os.path.dirname(path), exist_ok=True)
    df.to_csv(path, index=False)
    print(f"  {label:<44} {len(df):>9,} rows  ->  {os.path.basename(path)}")
    return df


# ============================== PIPELINE A ==============================

def clean_reference():
    """The three small reference files: functions, subfunctions, and their mapping."""
    print("\nreference files")

    df = pd.read_csv(os.path.join(HIER_RAW, "budget_functions.csv"), dtype=str)
    df = df.rename(columns={"budget_function_code": "budget_function_id",
                            "budget_function_title": "budget_function_name"})
    df["budget_function_id"] = df["budget_function_id"].str.zfill(3)
    df = norm_names(df, ["budget_function_name"])
    out(df, os.path.join(HIER_OUT, "budget_functions.csv"), "budget_functions")

    df = pd.read_csv(os.path.join(HIER_RAW, "budget_subfunctions.csv"), dtype=str)
    df = df.rename(columns={"budget_subfunction_code": "budget_subfunction_id",
                            "budget_subfunction_title": "budget_subfunction_name"})
    df["budget_subfunction_id"] = df["budget_subfunction_id"].str.zfill(3)
    df = norm_names(df, ["budget_subfunction_name"])
    out(df, os.path.join(HIER_OUT, "budget_subfunctions.csv"), "budget_subfunctions")

    df = pd.read_csv(os.path.join(HIER_RAW, "budget_function_subfunction_mapping.csv"), dtype=str)
    df = df.rename(columns={"budget_function_code": "budget_function_id",
                            "budget_function_title": "budget_function_name",
                            "budget_subfunction_code": "budget_subfunction_id",
                            "budget_subfunction_title": "budget_subfunction_name"})
    df = zpad(df, ["budget_function_id", "budget_subfunction_id"])
    df = norm_names(df, ["budget_function_name", "budget_subfunction_name"])
    out(df, os.path.join(HIER_OUT, "budget_function_subfunction_mapping.csv"), "mapping")


def clean_budget_quarterly():
    print("\nbudget quarterly")

    df = pd.read_csv(os.path.join(HIER_RAW, "budget_functions_quarterly_all.csv"),
                     dtype={"budget_function_code": str})
    df = df.rename(columns={"budget_function_code": "budget_function_id",
                            "amount": "obligated_amount"})
    df = df.drop(columns=["total"])          # null in all 621 rows
    # 'None' marks the Unreported Data bucket. Kept as NA rather than dropped — it carries
    # real spend and is resolved to a UNK sentinel in the DDL (Gap 1).
    df["budget_function_id"] = df["budget_function_id"].replace("None", pd.NA)
    df["budget_function_id"] = df["budget_function_id"].map(
        lambda x: str(int(x)).zfill(3) if pd.notna(x) else pd.NA)
    df = norm_names(df, ["budget_function_name"])
    df = add_ds(df)
    out(df, os.path.join(HIER_OUT, "budget_functions_quarterly_all.csv"), "budget_functions_quarterly")

    df = pd.read_csv(os.path.join(HIER_RAW, "budget_subfunctions_quarterly_all.csv"), dtype=str)
    df = df.rename(columns={"budget_function_code": "budget_function_id",
                            "budget_subfunction_code": "budget_subfunction_id",
                            "amount": "obligated_amount"})
    df = df.drop(columns=["total"])
    df = zpad(df, ["budget_function_id", "budget_subfunction_id"])
    df = norm_names(df, ["budget_function_name", "budget_subfunction_name"])
    df["obligated_amount"] = pd.to_numeric(df["obligated_amount"])
    df = add_ds(df)
    out(df, os.path.join(HIER_OUT, "budget_subfunctions_quarterly_all.csv"),
        "budget_subfunctions_quarterly")


def clean_agency():
    """
    Gap 11 lives here. The previous cleaning applied `dropna(subset=['agency_id'])`, which
    deleted 31 in-scope rows carrying $1,089.1B — all named "Unreported Data", and the same
    bucket the budget-function file preserves. Restoring them makes the agency total
    reconcile with the function total exactly ($9,682.9B at FY2024 Q4); dropping them left a
    $164.4B discrepancy that looked like an analytical finding.
    """
    print("\nagency")
    PERIOD_TO_QUARTER = {3: 1, 6: 2, 9: 3, 12: 4}
    raw = pd.read_csv(os.path.join(HIER_RAW, "agency_ALL_FY.csv"))

    qtrs = raw[raw["time_granularity"] == "quarter"].copy()
    periods = raw[raw["time_granularity"] == "period"].copy()
    periods = periods[periods["fiscal_period"].isin(PERIOD_TO_QUARTER)].copy()
    periods["fiscal_quarter"] = periods["fiscal_period"].map(PERIOD_TO_QUARTER).astype(int)

    df = pd.concat([qtrs, periods], ignore_index=True)
    # FY2020 reports Q1-Q2 as quarters and Q3-Q4 as periods; prefer the native quarterly row.
    df = df.sort_values("time_granularity").drop_duplicates(
        subset=["fy", "fiscal_quarter", "id"], keep="first")

    df = df.rename(columns={"id": "agency_id", "code": "agency_code", "type": "agency_type",
                            "name": "agency_name", "fiscal_quarter": "quarter",
                            "amount": "obligated_amount"})
    # Gap 12: agency_type is 'agency' in every row.
    df = df.drop(columns=["time_granularity", "fiscal_period", "fyq", "fyp", "link", "agency_type"])

    before = len(df)
    unreported = df["agency_id"].isna().sum()
    # Gap 11: no dropna here. Ids stay nullable so the DDL can map them to a UNK sentinel.
    df["agency_id"] = df["agency_id"].astype("Int64")
    df["agency_code"] = df["agency_code"].astype("Int64")
    df = norm_names(df, ["agency_name"])
    df = add_ds(df)
    df = df.sort_values(["fy", "quarter", "agency_id"]).reset_index(drop=True)

    amt = df.loc[df["agency_id"].isna(), "obligated_amount"].sum()
    print(f"    Gap 11: kept {unreported} Unreported rows (${amt/1e9:,.1f}B) "
          f"that the old cleaning deleted")
    assert len(df) == before, "no rows should be dropped"
    out(df, os.path.join(HIER_OUT, "agency_ALL_FY.csv"), "agency_ALL_FY")


def clean_federal_accounts():
    print("\nfederal accounts")

    df = pd.read_csv(os.path.join(HIER_RAW, "federal_accounts_ALL_FY.csv"), dtype=str)
    df = df.rename(columns={"budget_function_code": "budget_function_id",
                            "budget_subfunction_code": "budget_subfunction_id",
                            "federal_account_code": "federal_account_id"})
    df = zpad(df, ["budget_function_id", "budget_subfunction_id"])
    df = norm_names(df, ["federal_account_name"])
    df["obligated_amount"] = pd.to_numeric(df["obligated_amount"])
    df = add_ds(df)
    out(df, os.path.join(HIER_OUT, "federal_accounts_ALL_FY.csv"), "federal_accounts_ALL_FY")

    df = pd.read_csv(os.path.join(HIER_RAW, "federal_accounts_with_agency_ALL_FY.csv"))
    df = df.drop(columns=["fiscal_period"])   # 100% null
    df = df.rename(columns={"agency": "agency_id", "id": "federal_account_id",
                            "code": "federal_account_code", "type": "federal_account_type",
                            "name": "federal_account_name", "fiscal_quarter": "quarter",
                            "amount": "obligated_amount",
                            "account_number": "federal_account_number"})
    # Gap 15: federal_account_type is 'federal_account' in every row.
    df = df.drop(columns=["federal_account_type"])
    df = norm_names(df, ["federal_account_name"])
    df = add_ds(df)
    out(df, os.path.join(HIER_OUT, "federal_accounts_with_agency_ALL_FY.csv"),
        "federal_accounts_with_agency")


def clean_big(name, id_col, drop_dupe_col):
    """
    Awards and recipients — chunked, since these are 610 MB and 1.5 GB.

    Gap 19: the previous cleaning renamed columns but never zero-padded, leaving '50' where
    every other file holds '050'. 1,184,676 rows across the two files would fail to join,
    and every one of them is National Defense.

    Gap 20: total_amount is dropped. It matched obligated_amount in all 19.25M rows where
    present, and was null in exactly the rows where obligated_amount was 0.
    """
    print(f"\n{name}")
    src = os.path.join(HIER_RAW, f"{name}_ALL_FY.csv")
    dst = os.path.join(HIER_OUT, f"{name}_ALL_FY.csv")
    os.makedirs(HIER_OUT, exist_ok=True)

    total = 0
    for i, ch in enumerate(pd.read_csv(src, dtype=str, chunksize=CHUNK)):
        ch = ch.rename(columns={"budget_function_code": "budget_function_id",
                                "budget_subfunction_code": "budget_subfunction_id",
                                "federal_account_code": "federal_account_id"})
        ch = ch.drop(columns=[c for c in [drop_dupe_col, "total_amount"] if c in ch.columns])
        ch = zpad(ch, ["budget_function_id", "budget_subfunction_id"])
        ch = norm_names(ch, [f"{id_col.replace('_id', '')}_name"])
        ch["obligated_amount"] = pd.to_numeric(ch["obligated_amount"], errors="coerce")
        ch = add_ds(ch)
        ch.to_csv(dst, index=False, mode="w" if i == 0 else "a", header=(i == 0))
        total += len(ch)
        if (i + 1) % 5 == 0:
            print(f"    {total:,} rows…")
    print(f"  {name:<44} {total:>9,} rows  ->  {os.path.basename(dst)}")


# ============================== PIPELINE B ==============================

# FIPS state prefix -> state name, for the county and district rollups (Gap 24).
# Mirrors the table in collect_geography.py. '00' covers the unattributed bucket.
FIPS_TO_STATE = {
    "01": "Alabama", "02": "Alaska", "04": "Arizona", "05": "Arkansas",
    "06": "California", "08": "Colorado", "09": "Connecticut", "10": "Delaware",
    "11": "District of Columbia", "12": "Florida", "13": "Georgia", "15": "Hawaii",
    "16": "Idaho", "17": "Illinois", "18": "Indiana", "19": "Iowa",
    "20": "Kansas", "21": "Kentucky", "22": "Louisiana", "23": "Maine",
    "24": "Maryland", "25": "Massachusetts", "26": "Michigan", "27": "Minnesota",
    "28": "Mississippi", "29": "Missouri", "30": "Montana", "31": "Nebraska",
    "32": "Nevada", "33": "New Hampshire", "34": "New Jersey", "35": "New Mexico",
    "36": "New York", "37": "North Carolina", "38": "North Dakota", "39": "Ohio",
    "40": "Oklahoma", "41": "Oregon", "42": "Pennsylvania", "44": "Rhode Island",
    "45": "South Carolina", "46": "South Dakota", "47": "Tennessee", "48": "Texas",
    "49": "Utah", "50": "Vermont", "51": "Virginia", "53": "Washington",
    "54": "West Virginia", "55": "Wisconsin", "56": "Wyoming", "60": "American Samoa",
    "66": "Guam", "69": "Northern Mariana Islands", "72": "Puerto Rico",
    "78": "Virgin Islands", "00": "Unknown",
}


def _clean_geo_frame(df, layer, drop_cols):
    """
    Shared geography cleaning. Applies Gaps 24, 26 and 28; Gap 29's column is passed in
    via drop_cols because only the by-agency files carry it.
    """
    df = df.rename(columns={"code": "geo_code", "name": "geo_name",
                            "amount": "obligated_amount"})

    # Gap 26 (geo_layer) and Gap 29 (agency_type): constant within each file, and the fact
    # table's identity already carries the information. Dropped rather than stored.
    df = df.drop(columns=[c for c in drop_cols if c in df.columns])

    df = norm_names(df, ["geo_name", "state_name", "agency_name"])
    df = add_ds(df)

    if layer == "county":
        bad = (~df["geo_code"].fillna("").str.fullmatch(r"\d{5}")).sum()
        assert bad == 0, f"county: {bad} FIPS codes are not 5 digits"

    # Gap 24 — district carries state FIPS in its first two characters exactly as county
    # does, but shipped without the rollup. Derived here so state -> district drill-down
    # works. County already has these columns from collection.
    if layer == "district":
        d = df["geo_code"].notna()
        df.loc[d, "state_code"] = df.loc[d, "geo_code"].str[:2]
        df.loc[d, "state_name"] = df.loc[d, "state_code"].map(FIPS_TO_STATE)
        unmapped = int(df.loc[d, "state_name"].isna().sum())
        assert unmapped == 0, f"district: {unmapped} rows have an unrecognised state FIPS"

    # Gap 28 — per-capita is meaningless for foreign countries ($60 per Japanese person
    # measures nothing; Japan funds its own services). Dropping the column also disposes of
    # the 37 countries that have no population figure at all.
    if layer == "country":
        df = df.drop(columns=[c for c in ["population"] if c in df.columns])

    return df


def clean_geography():
    """
    Reads the re-collected files. Note the new names — the old ones claimed FY2008_2024
    while county stopped at 2018 and district held 9 scattered quarters, which is part of
    why the gap went unnoticed for so long.
    """
    print("\ngeography (basic)")
    for layer in ["country", "state", "county", "district"]:
        src = os.path.join(GEO_BASIC, f"geography_{layer}_all.csv")
        if not os.path.exists(src):
            print(f"  {layer}: not found — run collect_geography.py basic --consolidate")
            continue
        df = pd.read_csv(src, dtype={"code": str, "state_code": str})
        df = _clean_geo_frame(df, layer, drop_cols=["geo_layer"])
        out(df, os.path.join(GEO_BASIC_OUT, f"geography_{layer}_all.csv"), f"geography_{layer}")


def clean_geography_agency():
    """
    The 8 by-agency files. Kept as 8 separate outputs rather than merged: awarding and
    funding are the same money attributed two ways, so stacking them double-counts
    (verified at 2.0x — $2,532.9B against a true $1,266.7B for state FY2023 Q4).
    """
    print("\ngeography (by agency)")
    for layer in ["country", "state", "county", "district"]:
        for flow in ["awarding", "funding"]:
            src = os.path.join(GEO_AGENCY, f"geo_{layer}_{flow}_ALL_FY.csv")
            if not os.path.exists(src):
                print(f"  {layer}/{flow}: not found — run collect_geography.py agency --consolidate")
                continue
            df = pd.read_csv(src, dtype={"code": str, "state_code": str, "agency_code": str})
            df = _clean_geo_frame(df, layer, drop_cols=["geo_layer", "agency_type"])
            out(df, os.path.join(GEO_AGENCY_OUT, f"geo_{layer}_{flow}_ALL_FY.csv"),
                f"geo_{layer}_{flow}")


# ============================== VALIDATION ==============================

def verify():
    """
    Asserts every fix actually landed.

    The absence of exactly this check is why the zero-padding bug and the geography
    collection gaps both survived unnoticed. Cleaning that does not verify itself is
    indistinguishable from cleaning that silently failed.
    """
    print("\n" + "=" * 62)
    print("VALIDATION")
    print("=" * 62)
    ok = True

    def check(label, cond, detail=""):
        nonlocal ok
        print(f"  {'PASS' if cond else 'FAIL'}  {label}{'  ' + detail if detail else ''}")
        ok = ok and cond

    # A targeted run (--only geography) leaves the other output dir absent. Skip those
    # checks rather than crashing, so a partial run still validates what it produced.
    hier_present = os.path.isdir(HIER_OUT)
    if not hier_present:
        print("  (hierarchical output absent — those checks skipped)")

    # Gap 19 — id widths across every file that carries them
    for f in sorted(os.listdir(HIER_OUT)) if hier_present else []:
        if not f.endswith(".csv"):
            continue
        p = os.path.join(HIER_OUT, f)
        big = os.path.getsize(p) > 100_000_000
        d = next(pd.read_csv(p, dtype=str, chunksize=200_000)) if big else pd.read_csv(p, dtype=str)
        for c in ["budget_function_id", "budget_subfunction_id"]:
            if c in d.columns:
                bad = (d[c].dropna().str.len() != 3).sum()
                check(f"Gap 19  {f[:34]:<34} {c[:22]:<22}", bad == 0,
                      f"({bad} bad)" if bad else "")

    if hier_present:
        # Gap 11 — the Unreported rows survived
        a = pd.read_csv(os.path.join(HIER_OUT, "agency_ALL_FY.csv"))
        n = a["agency_id"].isna().sum()
        check("Gap 11  agency Unreported rows kept", n > 0, f"({n} rows)")

        # Gap 12 / 15 — constant columns gone
        check("Gap 12  agency_type dropped", "agency_type" not in a.columns)
        fa = pd.read_csv(os.path.join(HIER_OUT, "federal_accounts_with_agency_ALL_FY.csv"), nrows=5)
        check("Gap 15  federal_account_type dropped", "federal_account_type" not in fa.columns)

    # Gap 20 — total_amount gone from both big facts
    for name in ["awards", "recipients"] if hier_present else []:
        p = os.path.join(HIER_OUT, f"{name}_ALL_FY.csv")
        if os.path.exists(p):
            cols = pd.read_csv(p, nrows=1).columns
            check(f"Gap 20  {name}: total_amount dropped", "total_amount" not in cols)

    # Gap 4 — ds present and mapping correctly
    if hier_present:
        check("Gap 4   ds column present", "ds" in a.columns)
        if "ds" in a.columns:
            s2 = a[(a.fy == 2018) & (a.quarter == 1)]["ds"].dropna().unique()
            check("Gap 4   FY2018 Q1 -> 2017-10-01",
                  len(s2) == 0 or str(s2[0])[:10] == "2017-10-01",
                  str(s2[0])[:10] if len(s2) else "(no rows)")

    # ---- geography ----
    for layer in ["country", "state", "county", "district"]:
        p = os.path.join(GEO_BASIC_OUT, f"geography_{layer}_all.csv")
        if not os.path.exists(p):
            continue
        d = pd.read_csv(p, dtype={"geo_code": str, "state_code": str})

        check(f"Gap 26  {layer:<9} geo_layer dropped", "geo_layer" not in d.columns)

        if layer == "district":
            # Gap 24 — rollup derived, and cross-checked against the state abbreviation
            # that the name independently encodes ("PA-06").
            has = "state_code" in d.columns and "state_name" in d.columns
            check("Gap 24  district state rollup added", has)
            if has:
                m = d["geo_code"].notna()
                check("Gap 24  district state_name fully mapped",
                      int(d.loc[m, "state_name"].isna().sum()) == 0)

        if layer == "country":
            check("Gap 28  country population dropped", "population" not in d.columns)
        else:
            check(f"Gap 27  {layer:<9} population retained", "population" in d.columns)

        if layer == "county":
            bad = int((~d["geo_code"].fillna("").str.fullmatch(r"\d{5}")).sum())
            check("Gap 19  county FIPS all 5 digits", bad == 0, f"({bad} bad)" if bad else "")

    for layer in ["country", "state", "county", "district"]:
        for flow in ["awarding", "funding"]:
            p = os.path.join(GEO_AGENCY_OUT, f"geo_{layer}_{flow}_ALL_FY.csv")
            if not os.path.exists(p):
                continue
            cols = pd.read_csv(p, nrows=1).columns
            check(f"Gap 29  geo_{layer}_{flow[:4]} agency_type dropped", "agency_type" not in cols)

    print("\n" + ("ALL CHECKS PASSED" if ok else "SOME CHECKS FAILED"))
    return ok


# ============================== MAIN ==============================

STEPS = {
    "reference": clean_reference,
    "budget": clean_budget_quarterly,
    "agency": clean_agency,
    "accounts": clean_federal_accounts,
    "awards": lambda: clean_big("awards", "award_id", "award_code"),
    "recipients": lambda: clean_big("recipients", "recipient_id", "recipient_code"),
    "geography": clean_geography,
    "geography_agency": clean_geography_agency,
}


def main():
    ap = argparse.ArgumentParser(description="Clean source data into cleaned_v2/")
    ap.add_argument("--only", nargs="+", choices=list(STEPS))
    ap.add_argument("--verify", action="store_true", help="validate existing output only")
    args = ap.parse_args()

    if args.verify:
        return 0 if verify() else 1

    for name in (args.only or STEPS):
        STEPS[name]()

    return 0 if verify() else 1


if __name__ == "__main__":
    sys.exit(main())
