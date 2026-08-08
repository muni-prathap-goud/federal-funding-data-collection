#!/usr/bin/env python3
"""
Geography collection from USASpending.gov — rewritten to fix the defects that left
the original pull incomplete.

WHAT WENT WRONG LAST TIME
  1. HTTP errors were never retried. `RETRY_EXC` listed only network exceptions, but a
     non-200 status was raised as RuntimeError, which `except RETRY_EXC` does not catch.
     It escaped on the first attempt, skipping the retry loop entirely. Heavy requests
     (county = 3,239 rows) time out server-side with 504, so they died immediately while
     light ones (state = 56 rows) survived. Result: county 41/68 quarters, district 9/68.
  2. Results were accumulated in memory and saved at the end, so an interrupted run lost
     everything collected up to that point.
  3. The failure log was deleted whenever a retry pass had no *new* failures, erasing the
     record of what was still missing. Nothing ever compared quarters-requested against
     quarters-saved, so the gaps were invisible.

WHAT THIS DOES DIFFERENTLY
  * Retries every exception type, including HTTP status errors.
  * Splits a request by state and retries when the whole-layer call keeps failing, so
     county/district payloads stay small. Adaptive — only pays the cost when needed.
  * Writes each (layer, fy, quarter) to its own file the moment it succeeds. Interrupting
     the run loses at most one request.
  * Resumes automatically. Re-running skips whatever is already on disk.
  * Refuses to report success unless every requested quarter is present, and prints
     exactly what is missing.

USAGE
    python collect_geography.py basic                 # the 4 no-agency layers
    python collect_geography.py agency                # the 8 by-agency files
    python collect_geography.py basic --layers county district
    python collect_geography.py basic --check         # report coverage, fetch nothing
"""

import argparse
import json
import os
import random
import sys
import time
from concurrent.futures import ThreadPoolExecutor, as_completed

import pandas as pd
import requests
from requests.adapters import HTTPAdapter

# ============================== CONFIG ==============================

ROOT = os.path.dirname(os.path.abspath(__file__))
OUT_BASIC = os.path.join(ROOT, "data", "basic-geography", "_parts")
OUT_AGENCY = os.path.join(ROOT, "data", "agency-geography", "_parts")

URL_GEO = "https://api.usaspending.gov/api/v2/search/spending_by_geography/"
URL_TOP = "https://api.usaspending.gov/api/v2/references/toptier_agencies/"

START_FY, END_FY = 2008, 2024
LAYERS = ["country", "state", "county", "district"]
AGENCY_TYPES = ["awarding", "funding"]
SCOPE = "place_of_performance"

# Concurrency, benchmarked on this machine (Apple M2, 8 cores / 8 GB) against the live API
# using the heaviest request type (whole-layer county, ~3,200 rows):
#
#     workers    8     12     16     20     28     36
#     req/s    2.68   4.04   4.26   3.0-5.1  5.80   5.84
#     failures    0      0      0      0      0      0
#
# Throughput plateaus around 28; 36 gains nothing. Zero failures at any level, which
# confirms the original collapse was the retry bug rather than concurrency. 24 is set as
# the default — most of the available throughput, with headroom below the plateau, which
# matters for the multi-hour agency run where sustained pressure risks throttling.
MAX_WORKERS = 24
LAYER_WORKERS = {"country": MAX_WORKERS, "state": MAX_WORKERS,
                 "county": MAX_WORKERS, "district": MAX_WORKERS}

# Sustained runs need a different number than the benchmark suggests. The basic pull is
# 272 requests and finishes in minutes, so it can use the full 24. The agency pull is
# ~60,000 requests over hours, and at 24 workers the API began closing connections —
# 12,585 `RemoteDisconnected` failures in five hours, yielding 107 of 888 units.
#
# The benchmark measured 20-request bursts, which said nothing about how the API behaves
# under hours of continuous pressure. Peak throughput was the wrong thing to optimise;
# connection stability is what actually governs a long run.
#
# Second revision, after pass 2: 8 workers still produced 24,287 `RemoteDisconnected`
# failures and stalled at 82.2% of quarters. The missing quarters were spread evenly
# across all 17 fiscal years, which rules out a data-side cause — it is purely connection
# churn. Throughput is no longer the constraint worth optimising: the remaining work is
# ~10,758 quarters, so holding connections matters far more than requests per second.
AGENCY_WORKERS = 4

# Deliberate gap between requests on a connection. Sustained request *rate* appears to
# trigger the server-side disconnects more than concurrency does, so this throttles even
# when few workers are active. Only applied to the long agency run; the basic pull is 272
# requests and does not need it.
AGENCY_REQUEST_DELAY = 0.25

TIMEOUT_S = (10, 180)   # (connect, read) — read is generous; heavy queries are slow, not dead
MAX_ATTEMPTS = 4        # attempts before falling back to per-state splitting
PAUSE = 0.08            # polite gap between requests
BACKOFF_BASE = 0.6

# Layers big enough to be worth splitting by state when the whole-layer request fails.
SPLITTABLE = {"county", "district"}

STATE_CODES = [
    "AL", "AK", "AZ", "AR", "CA", "CO", "CT", "DE", "DC", "FL", "GA", "HI", "ID", "IL",
    "IN", "IA", "KS", "KY", "LA", "ME", "MD", "MA", "MI", "MN", "MS", "MO", "MT", "NE",
    "NV", "NH", "NJ", "NM", "NY", "NC", "ND", "OH", "OK", "OR", "PA", "RI", "SC", "SD",
    "TN", "TX", "UT", "VT", "VA", "WA", "WV", "WI", "WY",
    "AS", "GU", "MP", "PR", "VI",
]

# County FIPS -> state. The first two digits of a 5-digit county FIPS are the state FIPS,
# which is what gives the county->state rollup. Taken verbatim from the existing cleaned
# county file so the new output matches the old on this column.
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
    "78": "Virgin Islands",
    # The API emits county 00000 with a null name for spending it cannot attribute to a
    # county — one row per quarter, trivial amounts. Kept rather than dropped, matching the
    # UNK-sentinel treatment used for unattributable money elsewhere in this project.
    "00": "Unknown",
}

SESSION = None


# ============================== SETUP ==============================

def setup_session(pool=24):
    s = requests.Session()
    adapter = HTTPAdapter(pool_connections=pool, pool_maxsize=pool, pool_block=True, max_retries=0)
    s.mount("https://", adapter)
    s.headers.update({"Connection": "keep-alive", "Content-Type": "application/json"})
    return s


def fyq_dates(fy, q):
    """Federal fiscal quarter -> calendar date range. Q1 starts in October of fy-1."""
    if q == 1:
        return f"{fy-1}-10-01", f"{fy-1}-12-31"
    if q == 2:
        return f"{fy}-01-01", f"{fy}-03-31"
    if q == 3:
        return f"{fy}-04-01", f"{fy}-06-30"
    if q == 4:
        return f"{fy}-07-01", f"{fy}-09-30"
    raise ValueError("quarter must be 1..4")


def build_payload(layer, fy, q, agency=None, state=None):
    """
    agency: (type, name) to filter to one agency, or None for all spending.
    state:  two-letter code to restrict place of performance, used when splitting.
    """
    start, end = fyq_dates(fy, q)
    filters = {
        "date_type": "action_date",
        "time_period": [{"start_date": start, "end_date": end}],
    }
    if agency:
        atype, aname = agency
        filters["agencies"] = [{"type": atype, "tier": "toptier", "name": aname}]
    if state:
        filters["place_of_performance_locations"] = [{"country": "USA", "state": state}]

    return {
        "filters": filters,
        "scope": SCOPE,
        "geo_layer": layer,
        "subawards": False,
    }


# ============================== PATHS ==============================

def part_path(base, layer, fy, q, agency_type=None):
    """One file per (layer, fy, quarter) — written as soon as it succeeds."""
    sub = f"{layer}_{agency_type}" if agency_type else layer
    d = os.path.join(base, sub)
    os.makedirs(d, exist_ok=True)
    return os.path.join(d, f"FY{fy}Q{q}.csv")


def failure_log(base):
    os.makedirs(base, exist_ok=True)
    return os.path.join(base, "failures.csv")


def log_failure(base, layer, fy, q, agency_type, reason):
    """Append-only. Never deleted — this is the audit trail the original run destroyed."""
    path = failure_log(base)
    new = not os.path.exists(path)
    with open(path, "a", encoding="utf-8") as fh:
        if new:
            fh.write("layer,agency_type,fy,quarter,reason\n")
        clean = str(reason).replace('"', "'").replace("\n", " ")[:300]
        fh.write(f'{layer},{agency_type or ""},{fy},{q},"{clean}"\n')


# ============================== FETCH ==============================

def _parse(resp, layer, fy, q):
    """Raise on any non-200 so the retry loop sees it. This is the core fix."""
    if resp.status_code != 200:
        body = resp.text[:200].replace("\n", " ")
        raise RuntimeError(f"HTTP {resp.status_code}: {body}")

    try:
        data = resp.json()
    except ValueError:
        raise RuntimeError(f"non-JSON response: {resp.text[:200]}")

    df = pd.DataFrame(data.get("results", []))
    if df.empty:
        return pd.DataFrame(columns=["code", "name", "amount", "population", "fy", "quarter", "geo_layer"])

    df = df.rename(columns={
        "shape_code": "code",
        "display_name": "name",
        "aggregated_amount": "amount",
    })
    df = df[[c for c in ["code", "name", "amount", "population"] if c in df.columns]]
    df["amount"] = pd.to_numeric(df.get("amount"), errors="coerce")
    df["fy"], df["quarter"], df["geo_layer"] = fy, q, layer

    # Keep geo codes as strings, always. The API returns county FIPS correctly padded
    # ("06073"), but a CSV round-trip without dtype=str reads it back as float64 -> 6073.0,
    # dropping the leading zero. That is precisely how the existing cleaned county file
    # ended up with 12,980 four-digit codes. Enforced here and on every read-back.
    df["code"] = df["code"].astype(str)
    if layer == "county":
        df["code"] = df["code"].str.zfill(5)
    return df


def fetch_once(layer, fy, q, agency=None, state=None, session=None):
    s = session or SESSION
    resp = s.post(URL_GEO, json=build_payload(layer, fy, q, agency, state), timeout=TIMEOUT_S)
    return _parse(resp, layer, fy, q)


def fetch_with_retry(layer, fy, q, agency=None, state=None, attempts=MAX_ATTEMPTS,
                     delay=0.0):
    """
    Retries every exception, and escalates to a FRESH session after the first failure.

    Two lessons are encoded here, both learned the hard way:

    1. The original notebook retried only (RemoteDisconnected, ConnectionError,
       ReadTimeout, ChunkedEncodingError). A 504 from an overloaded query became a
       RuntimeError, which that tuple did not match, so it escaped on attempt 1 and was
       logged as a permanent failure. Hence `except Exception`.

    2. Reusing the pooled session on retry is useless against `RemoteDisconnected`, which
       almost always means a stale keep-alive socket. A five-hour run failed 12,585 times
       with exactly that error because all four attempts reused the same dead connection.
       From attempt 2 onward we build a throwaway session, which is what the original
       notebook's "escalating failover" did before it was simplified away.
    """
    last = None
    for attempt in range(1, attempts + 1):
        session = None
        try:
            if attempt > 1:
                session = setup_session(pool=4)
            return fetch_once(layer, fy, q, agency, state, session)
        except Exception as e:          # noqa: BLE001 — retrying everything is the point
            last = e
            if attempt == attempts:
                break
            time.sleep(BACKOFF_BASE * (2 ** (attempt - 1)) + random.uniform(0, 0.4))
        finally:
            if session is not None:
                session.close()
            # `delay` throttles the sustained request rate, which appears to matter more
            # than concurrency for the server-side disconnects. PAUSE is the small
            # baseline gap; delay is the extra brake used by the long agency run.
            time.sleep(PAUSE + delay)
    raise last


def fetch_task(layer, fy, q, agency=None):
    """
    Whole-layer request first. If it keeps failing and the layer is big enough to be the
    likely cause, fall back to 56 per-state requests and stitch them together.

    A county request returns ~3,239 rows; per state it is ~60. That difference is what
    separated the layers that survived from the ones that did not.
    """
    try:
        return fetch_with_retry(layer, fy, q, agency), "whole"
    except Exception as whole_err:      # noqa: BLE001
        if layer not in SPLITTABLE:
            raise

        parts, failed = [], []
        for st in STATE_CODES:
            try:
                parts.append(fetch_with_retry(layer, fy, q, agency, state=st, attempts=3))
            except Exception as e:      # noqa: BLE001
                failed.append(f"{st}:{type(e).__name__}")

        if not parts:
            raise RuntimeError(f"whole-layer failed ({whole_err}); all state splits failed too")
        if failed:
            raise RuntimeError(f"split incomplete, {len(failed)} states failed: {','.join(failed[:6])}")

        df = pd.concat(parts, ignore_index=True)
        # A geography can appear under several states only if the API is inconsistent;
        # collapse defensively so a split result matches a whole-layer one.
        if not df.empty:
            df = df.groupby(["code", "name", "fy", "quarter", "geo_layer"], as_index=False, dropna=False).agg(
                amount=("amount", "sum"),
                population=("population", "first"),
            )
        return df, f"split/{len(parts)}"


# ============================== RUN ==============================

def pending_tasks(base, layers, agency_type=None):
    """Everything not already on disk. This is what makes the run resumable."""
    todo = []
    for layer in layers:
        for fy in range(START_FY, END_FY + 1):
            for q in (1, 2, 3, 4):
                if not os.path.exists(part_path(base, layer, fy, q, agency_type)):
                    todo.append((layer, fy, q))
    return todo


def run_layer(base, layer, tasks, agency=None, agency_type=None):
    workers = LAYER_WORKERS.get(layer, 4)
    ok = fail = 0
    print(f"\n{layer}{'/' + agency_type if agency_type else ''}: {len(tasks)} quarters to fetch "
          f"({workers} workers)")

    with ThreadPoolExecutor(max_workers=workers) as ex:
        futures = {ex.submit(fetch_task, layer, fy, q, agency): (fy, q) for (_, fy, q) in tasks}
        for fut in as_completed(futures):
            fy, q = futures[fut]
            try:
                df, how = fut.result()
                # Save immediately. An interrupted run now loses one request, not everything.
                df.to_csv(part_path(base, layer, fy, q, agency_type), index=False)
                ok += 1
                note = "" if how == "whole" else f"  [{how}]"
                print(f"  ok  FY{fy}Q{q}  {len(df):>6} rows{note}")
            except Exception as e:      # noqa: BLE001
                fail += 1
                log_failure(base, layer, fy, q, agency_type, e)
                print(f"  FAIL FY{fy}Q{q}: {str(e)[:120]}")
    return ok, fail


def verify(base, layers, agency_type=None, quiet=False):
    """
    Compare quarters saved against quarters requested. The absence of this check is why
    the original gaps went unnoticed for months.
    """
    expected = [(fy, q) for fy in range(START_FY, END_FY + 1) for q in (1, 2, 3, 4)]
    complete = True
    if not quiet:
        print("\n" + "=" * 58)
        print("COVERAGE" + (f" — {agency_type}" if agency_type else ""))
        print("=" * 58)

    for layer in layers:
        have = [(fy, q) for (fy, q) in expected
                if os.path.exists(part_path(base, layer, fy, q, agency_type))]
        missing = [t for t in expected if t not in set(have)]
        flag = "OK " if not missing else "GAP"
        if not quiet:
            print(f"  {flag} {layer:<9} {len(have):>3}/{len(expected)} quarters")
            if missing:
                shown = ", ".join(f"FY{f}Q{q}" for f, q in missing[:10])
                more = f" … +{len(missing) - 10} more" if len(missing) > 10 else ""
                print(f"      missing: {shown}{more}")
        if missing:
            complete = False
    return complete


def consolidate(base, layers, agency_type=None):
    """Stitch the per-quarter parts into one CSV per layer, matching the original layout."""
    print("\nconsolidating…")
    for layer in layers:
        parts = []
        for fy in range(START_FY, END_FY + 1):
            for q in (1, 2, 3, 4):
                p = part_path(base, layer, fy, q, agency_type)
                if os.path.exists(p):
                    # dtype=str on code — see the note in _parse(). Reading without it
                    # silently converts county FIPS to float and drops the leading zero.
                    d = pd.read_csv(p, dtype={"code": str})
                    if not d.empty:
                        parts.append(d)
        if not parts:
            print(f"  {layer}: nothing to consolidate")
            continue
        df = pd.concat(parts, ignore_index=True)

        if layer == "county":
            bad = (~df["code"].astype(str).str.fullmatch(r"\d{5}")).sum()
            if bad:
                raise RuntimeError(f"{layer}: {bad} FIPS codes are not 5 digits — refusing to write")
            # The county->state rollup lives in the first two FIPS digits. Derived here
            # rather than at fetch time so it can be regenerated without re-collecting.
            df["state_code"] = df["code"].str[:2]
            df["state_name"] = df["state_code"].map(FIPS_TO_STATE)
            # county 00000 arrives with a null name; label it rather than leaving a blank
            # that reads as missing data downstream
            df.loc[df["code"] == "00000", "name"] = df.loc[df["code"] == "00000", "name"].fillna(
                "Unattributed County")

        unmapped = df["state_name"].isna().sum() if layer == "county" else 0
        if unmapped:
            raise RuntimeError(f"{layer}: {unmapped} rows have an unrecognised state FIPS prefix")
        name = f"geo_{layer}_{agency_type}_ALL_FY.csv" if agency_type else f"geography_{layer}_all.csv"
        out = os.path.join(os.path.dirname(base), name)
        df.to_csv(out, index=False)
        print(f"  {layer}: {len(df):,} rows -> {out}")


def get_agencies():
    """
    Toptier agency roster, cached to disk. The original run collected only 81 of 110
    agencies; caching the roster makes 'how many were there supposed to be' answerable
    after the fact instead of a guess.
    """
    cache = os.path.join(OUT_AGENCY, "toptier_roster.csv")
    if os.path.exists(cache):
        d = pd.read_csv(cache, dtype=str)
        return list(zip(d["name"], d["code"]))

    r = SESSION.get(URL_TOP, timeout=TIMEOUT_S)
    if r.status_code != 200:
        raise RuntimeError(f"toptier agency list failed: HTTP {r.status_code}")
    rows = [(a["agency_name"], a.get("toptier_code")) for a in r.json().get("results", [])]
    os.makedirs(OUT_AGENCY, exist_ok=True)
    pd.DataFrame(rows, columns=["name", "code"]).to_csv(cache, index=False)
    return rows


# ========================= AGENCY COLLECTION =========================
#
# Checkpoint granularity is one file per (agency_type, layer, agency) holding all 68
# quarters — 2 x 4 x 110 = 880 files. Per-quarter files would mean ~60,000 of them;
# per-layer files would mean losing hours of work on an interrupt. This sits between.

def agency_path(base, agency_type, layer, code):
    d = os.path.join(base, agency_type, layer)
    os.makedirs(d, exist_ok=True)
    return os.path.join(d, f"agency_{code}.csv")


def agency_partial_path(base, agency_type, layer, code):
    return agency_path(base, agency_type, layer, code).replace(".csv", ".partial.csv")


def agency_progress_path(base, agency_type, layer, code):
    return agency_path(base, agency_type, layer, code).replace(".csv", ".progress.json")


def load_progress(base, agency_type, layer, code):
    """
    Quarters already fetched for this unit, plus whatever data they produced.

    A quarter that legitimately returns no rows leaves no trace in the data, so the set of
    completed quarters is tracked separately rather than inferred from the rows.
    """
    pp = agency_progress_path(base, agency_type, layer, code)
    if not os.path.exists(pp):
        return set(), None
    with open(pp, encoding="utf-8") as fh:
        done = {(int(fy), int(q)) for fy, q in json.load(fh)}
    part = agency_partial_path(base, agency_type, layer, code)
    df = pd.read_csv(part, dtype={"code": str}) if os.path.exists(part) else None
    return done, df


def save_progress(base, agency_type, layer, code, done, df):
    if df is not None and not df.empty:
        df.to_csv(agency_partial_path(base, agency_type, layer, code), index=False)
    with open(agency_progress_path(base, agency_type, layer, code), "w", encoding="utf-8") as fh:
        json.dump(sorted(done), fh)


def clear_progress(base, agency_type, layer, code):
    for p in (agency_partial_path(base, agency_type, layer, code),
              agency_progress_path(base, agency_type, layer, code)):
        if os.path.exists(p):
            os.remove(p)


def fetch_agency_all_quarters(base, agency_type, agency_name, agency_code, layer, workers):
    """
    All 68 quarters for one agency x layer, resuming from whatever was already fetched.

    Previously a single failed quarter discarded the whole unit, so 67 successful requests
    were thrown away to punish one bad one. Over a five-hour run that burned 244 units to
    produce 107. Now each attempt only fetches the quarters still outstanding, and progress
    survives between runs.
    """
    done, prior = load_progress(base, agency_type, layer, agency_code)
    all_q = [(fy, q) for fy in range(START_FY, END_FY + 1) for q in (1, 2, 3, 4)]
    todo = [t for t in all_q if t not in done]

    parts = [prior] if prior is not None and not prior.empty else []
    failed = []

    if todo:
        with ThreadPoolExecutor(max_workers=workers) as ex:
            futs = {ex.submit(fetch_with_retry, layer, fy, q, (agency_type, agency_name),
                              None, MAX_ATTEMPTS, AGENCY_REQUEST_DELAY): (fy, q)
                    for fy, q in todo}
            for fut in as_completed(futs):
                fy, q = futs[fut]
                try:
                    df = fut.result()
                    done.add((fy, q))          # completed, even if it returned no rows
                    if not df.empty:
                        df["agency_type"] = agency_type
                        df["agency_code"] = agency_code
                        df["agency_name"] = agency_name
                        parts.append(df)
                except Exception as e:          # noqa: BLE001
                    failed.append((fy, q, e))

    out = pd.concat(parts, ignore_index=True) if parts else pd.DataFrame(
        columns=["code", "name", "amount", "population", "fy", "quarter", "geo_layer",
                 "agency_type", "agency_code", "agency_name"])

    if failed:
        # Keep what succeeded so the next run resumes instead of restarting.
        save_progress(base, agency_type, layer, agency_code, done, out)
    return out, failed, len(todo)


def run_agency(base, layers, agency_types):
    agencies = get_agencies()
    print(f"roster: {len(agencies)} toptier agencies")

    total_units = len(agencies) * len(layers) * len(agency_types)
    print(f"units to collect: {total_units}  ({total_units * 68:,} requests)")
    print(f"workers: {AGENCY_WORKERS}  (reduced from 24 — see AGENCY_WORKERS note)")
    print("resumable: completed units are skipped, partial units refetch only "
          "their missing quarters\n")

    done = skipped = incomplete = 0
    started = time.time()

    for atype in agency_types:
        for layer in layers:
            for i, (name, code) in enumerate(agencies, 1):
                path = agency_path(base, atype, layer, code)
                if os.path.exists(path):
                    skipped += 1
                    continue

                df, failed, attempted = fetch_agency_all_quarters(
                    base, atype, name, code, layer, AGENCY_WORKERS)

                if failed:
                    # The final .csv still means "complete" — partial work lives in
                    # .partial.csv + .progress.json so the next run resumes rather than
                    # restarting. Only the outstanding quarters get refetched.
                    incomplete += 1
                    for fy, q, e in failed:
                        log_failure(base, layer, fy, q, atype, f"{name}: {e}")
                    print(f"  PARTIAL {atype}/{layer} {name[:34]:<34} "
                          f"{attempted - len(failed)}/{attempted} ok, {len(failed)} to retry")
                    continue

                df.to_csv(path, index=False)
                clear_progress(base, atype, layer, code)
                done += 1
                el = time.time() - started
                rate = done / el * 3600 if el > 0 else 0
                print(f"  ok {atype}/{layer} [{i}/{len(agencies)}] {name[:34]:<34} "
                      f"{len(df):>6} rows   ({rate:.0f} agencies/hr)")

    print(f"\ncollected {done}, skipped {skipped} already present, {incomplete} incomplete")
    return incomplete == 0


def verify_agency(base, layers, agency_types):
    agencies = get_agencies()
    print("\n" + "=" * 58)
    print("AGENCY COVERAGE")
    print("=" * 58)
    complete = True
    for atype in agency_types:
        for layer in layers:
            have = [c for _, c in agencies if os.path.exists(agency_path(base, atype, layer, c))]
            missing = [n for n, c in agencies if c not in set(have)]
            flag = "OK " if not missing else "GAP"
            print(f"  {flag} {atype}/{layer:<9} {len(have):>3}/{len(agencies)} agencies")
            if missing:
                print(f"      missing: {', '.join(m[:28] for m in missing[:5])}"
                      f"{' …' if len(missing) > 5 else ''}")
                complete = False
    return complete


def consolidate_agency(base, layers, agency_types):
    print("\nconsolidating…")
    for atype in agency_types:
        for layer in layers:
            d = os.path.join(base, atype, layer)
            if not os.path.isdir(d):
                continue
            parts = []
            for f in sorted(os.listdir(d)):
                if not f.endswith(".csv"):
                    continue
                x = pd.read_csv(os.path.join(d, f), dtype={"code": str})
                if not x.empty:
                    parts.append(x)
            if not parts:
                continue
            df = pd.concat(parts, ignore_index=True)
            if layer == "county":
                bad = (~df["code"].astype(str).str.fullmatch(r"\d{5}")).sum()
                if bad:
                    raise RuntimeError(f"{atype}/{layer}: {bad} FIPS codes not 5 digits")
            out = os.path.join(os.path.dirname(base), f"geo_{layer}_{atype}_ALL_FY.csv")
            df.to_csv(out, index=False)
            print(f"  {atype}/{layer}: {len(df):,} rows, "
                  f"{df.agency_code.nunique()} agencies -> {out}")


# ============================== MAIN ==============================

def main():
    global SESSION

    ap = argparse.ArgumentParser(description="Re-collect USASpending geography data")
    ap.add_argument("mode", choices=["basic", "agency"])
    ap.add_argument("--layers", nargs="+", default=LAYERS, choices=LAYERS)
    ap.add_argument("--types", nargs="+", default=AGENCY_TYPES, choices=AGENCY_TYPES,
                    help="agency mode only: awarding, funding, or both")
    ap.add_argument("--check", action="store_true", help="report coverage only, fetch nothing")
    ap.add_argument("--consolidate", action="store_true", help="stitch parts and exit")
    args = ap.parse_args()

    base = OUT_BASIC if args.mode == "basic" else OUT_AGENCY
    os.makedirs(base, exist_ok=True)
    SESSION = setup_session()

    if args.check:
        if args.mode == "basic":
            verify(base, args.layers)
        else:
            verify_agency(base, args.layers, args.types)
        return 0

    if args.consolidate:
        if args.mode == "basic":
            consolidate(base, args.layers)
        else:
            consolidate_agency(base, args.layers, args.types)
        return 0

    if args.mode == "basic":
        total_ok = total_fail = 0
        for layer in args.layers:
            tasks = pending_tasks(base, [layer])
            if not tasks:
                print(f"\n{layer}: already complete, skipping")
                continue
            ok, fail = run_layer(base, layer, tasks)
            total_ok += ok
            total_fail += fail
        print(f"\nfetched {total_ok}, failed {total_fail}")
        complete = verify(base, args.layers)
    else:
        run_agency(base, args.layers, args.types)
        complete = verify_agency(base, args.layers, args.types)

    if complete:
        print("\nAll requested quarters present.")
        print("Run with --consolidate to build the combined CSVs.")
        return 0

    print("\nIncomplete. Re-run the same command — finished quarters are skipped.")
    print(f"Failures logged to {failure_log(base)}")
    return 1


if __name__ == "__main__":
    sys.exit(main())
