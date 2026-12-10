"""Paths and constants shared by every step."""
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
STORE = ROOT / "store"            # small result tables; the system of record
STORE.mkdir(exist_ok=True)

FISCAL_DATA = "https://api.fiscaldata.treasury.gov/services/api/fiscal_service"
USASPENDING = "https://api.usaspending.gov"

ACTUALS = STORE / "fact_actual.csv"
SERIES = STORE / "dim_series.csv"
LEDGER = STORE / "forecast_ledger.csv"
SCORES = STORE / "forecast_score.csv"
RUN_LOG = STORE / "pipeline_run_log.csv"

# Prediction-interval levels written to the ledger, as (name, lower q, upper q).
INTERVALS = [("50", 0.25, 0.75), ("80", 0.10, 0.90), ("95", 0.025, 0.975)]

# USAspending award search: assistance type codes. HHS and others moved to F001-F010 from
# October 2025 (GSDM v1.2); a filter on the legacy codes alone drops Medicaid and ~$650B a
# year of grants. Every award-search query must take its assistance codes from here.
ASSISTANCE_LEGACY = ["02", "03", "04", "05", "06", "07", "08", "09", "10", "11", "-1"]
ASSISTANCE_NEW = [f"F{i:03d}" for i in range(1, 11)]
ASSISTANCE_CODES = ASSISTANCE_LEGACY + ASSISTANCE_NEW
