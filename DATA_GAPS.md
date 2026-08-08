# Data Gaps & Confirmed Fixes

Working log for the data-quality gaps found while preparing the cleaned CSVs for load into
MySQL (and onward into Power BI).

**How this file is used**

- We walk the cleaned files one at a time and audit each for SQL readiness.
- A gap is written down here **only after the fix has been explicitly confirmed**.
  Gaps still under discussion are deliberately absent.
- Nothing is implemented until every file has been reviewed. This is a record of
  decisions, not a changelog.

**Status legend** — `CONFIRMED` = fix agreed, not yet implemented · `APPLIED` = implemented and verified

---

## Hierarchy and model shape · `CONFIRMED`

The target drill path is:

```
budget function -> budget subfunction -> agency -> federal account -> awards / recipients
```

**This is a drill path, not a containment tree.** Budget function and agency are two independent
ways of classifying the same money — *what it is for* versus *who spends it*. Verified
cardinalities:

| Relationship | Type | Evidence |
|---|---|---|
| function → subfunction | strict 1:many | 0 subfunctions with multiple parents |
| subfunction → federal account | **many-to-many** | 254 accounts span multiple subfunctions; 204 span multiple *functions* |
| subfunction ↔ agency | **many-to-many** | one subfunction spans up to 16 agencies; one agency up to 30 subfunctions |
| agency → federal account | 1:many, clean | every one of 2,236 accounts maps to exactly 1 agency |

Treasury alone spans 30 subfunctions; "Other advancement of commerce" is pursued by 16 agencies,
including the FCC, SEC, Commerce, Treasury and the SBA. Neither classification contains the other.

**The chain is nonetheless buildable, because every level reconciles exactly.** FY2024 Q4:

```
budget_subfunctions              $9,518.5B
federal_accounts (by subfn)      $9,518.5B
federal_accounts (with agency)   $9,518.5B
agency                           $9,518.5B
```

68 of 68 subfunctions match the sum of their accounts within $1; 108 of 108 agencies likewise.

**How it is modelled.** One fact at the finest grain, carrying every key:

```sql
fact_federal_account_quarterly
  date_key, function_key, subfunction_key, agency_key, account_key,
  amount_qtr, amount_ytd
  PRIMARY KEY (date_key, subfunction_key, account_key)   -- NOT account alone
```

Every level is then a `GROUP BY`, and no amount duplicates: an agency appearing under 30
subfunctions contributes its portion to each, summing to its true total. Because the fact sits
at the finest grain, branching partitions rows rather than joining tables.

Consequences:

- `dim_federal_account` **cannot** carry a `subfunction_key` — an account may have several.
- `dim_federal_account` **can** carry `agency_key` — that relationship is genuinely 1:1.
- Power BI gets two independent slicers rather than one nested hierarchy. Users will see the
  same agency under many branches; that is correct, not a defect.
- The ordering agency-below-subfunction is a **choice**. `agency → subfunction → account` is
  equally valid from the same fact.
- Awards and recipients carry no agency column, but agency is derivable through the account
  (1:1), so the chain reaches level 5 — once the zero-padding bug is fixed.

**Note:** the project README states "Budget Functions → Agencies → Federal Accounts", which the
data does not support — `agency_ALL_FY.csv` has no `budget_function_id` at all. Correct it when
the README is rewritten after retraining.

---

## Which layer implements which gap · `CONFIRMED`

**The principle: cleaning changes what the data *says*; SQL decides how it is *structured*.**

The practical test — **could this fix be made in a CSV file?** A CSV has no keys, no
constraints and no dimension tables. If a fix needs any of those, it cannot live in cleaning.

| Layer | Gaps | Nature of the change |
|---|---|---|
| **Cleaning notebook** | 4, 11, 12, 15, 17, 19, 20 | corrections to the data itself — wrong values, missing columns, deleted rows |
| **MySQL DDL** | 1, 2, 3, 5, 6–10, 13, 14, 16, 18, 21, 22 | keys, constraints, derived measures, dimension attributes, load decisions |
| **Power Query** | none of the 22 | formatting, slicer filters, report-specific groupings only |

**Gaps 2 and 5 were initially assigned to cleaning and moved here on review.** Gap 5's
confirmed fix is written as
`LAG(amount_ytd, 1, 0) OVER (PARTITION BY entity_key, fy ORDER BY quarter)` — it partitions by
`entity_key`, a surrogate key that does not exist until the dimensions are built, and it needs
a window function pandas can only emulate awkwardly at 12.5M rows. Gap 2 (`amount_qtr = NULL`
for FY2017 Q2) operates on the column Gap 5 creates, so it follows. Both fail the CSV test:
neither can be expressed without keys.

### Why cleaning belongs at the source rather than in Power Query

Four consumers read the cleaned data — notebooks 01–06, MySQL, the deployed Streamlit
dashboard, and Power BI. Power Query reaches only the fourth.

Gap 11 makes the cost concrete: agency totals are $1,089B too low. Fixed only in Power Query,
MySQL would return an agency total disagreeing with the budget-function total by $164.4B, with
nothing in the database indicating why.

This project has already demonstrated the failure mode. Gap 4 found the fiscal-calendar rule
copied into four notebooks precisely because the transformation lived at the consumer. Adding
Power Query would make a fifth copy, in a different language, inside a binary `.pbix` that
cannot be diffed, reviewed, or asserted against in git.

There is also a structural limit: Gap 5's `amount_qtr` needs
`LAG(...) OVER (PARTITION BY entity, fy ORDER BY quarter)`. Power Query has no window
functions, so the workaround is row-by-row `Table.Group` plus list operations — against 12.5M
recipient rows, in a VM sharing 8 GB with macOS, re-reading 3.8 GB of CSVs on every refresh.

### The boundary cases, and why they split the way they do

| Pair | Cleaning side | SQL side |
|---|---|---|
| 11 vs 21 | rows are being **deleted** — restore them | rows exist but need a **key** (`award_key = -1`) |
| 2 vs 1 | `amount_qtr` would hold a **wrong value** — write NULL | which dimension row NULL **maps to** |
| 19 vs 14 | `'50'` should be `'050'` — **factually wrong** | `account_code` is legitimately non-unique — **choose another key** |
| 17 vs 16 | double spaces and a stray trailing period — **damage** | two accounts genuinely share a name — **add an attribute** |

Correct an error → cleaning. Assign identity or add an attribute → SQL.

### The "no action" gaps

Gaps 3, 8, 9 and 18 change no data. They sit under SQL because the decision is about what the
schema must **permit**: no `CHECK (amount >= 0)` (it would reject 25 legitimate deobligations),
keep zeros, do not fill missing rows, and document that single-child drill-downs are expected.

### Acknowledged as a judgement call

`display_name` (Gaps 7, 10, 16) is placed in SQL, though Power Query is defensible since it is
presentational. The reasoning: `"Transportation (unspecified)"` is a fact about the OMB
taxonomy, and a SQL user querying directly deserves it too. The alternative — keeping the
database strictly source-faithful and doing all labelling in the report — is coherent, and the
cost of the chosen approach is that SQL users see `Transportation` at two levels with no
built-in way to tell parent from child.

---

## `budget_functions_quarterly_all.csv` + `budget_subfunctions_quarterly_all.csv`

### Gap 1 — NULL `budget_function_id` blocks the primary key · `CONFIRMED`

**Problem**

32 of 621 rows in the function file carry a NULL `budget_function_id`. All are the
"Unreported Data" bucket — obligations USASpending cannot attribute to a budget function.
SQL will not accept NULL in a primary key column.

Dropping them is not acceptable: they hold real spend and their removal would break
reconciliation against the published USASpending totals.

**Evidence gathered**

The Unreported bucket is persistent and behaves like every other row — present in all
8 fiscal years, cumulative within the year (FY2024: 35B → 66B → 82B → 164B).

| FY | Reported | Unreported | Share |
|---|---|---|---|
| 2017 | 13.45T | 1.56T | 10.40% |
| 2018 | 15.55T | 95.5B | 0.61% |
| 2019 | 16.53T | 103.7B | 0.62% |
| 2020 | 21.02T | −226.8B | −1.09% |
| 2021 | 24.50T | 237.6B | 0.96% |
| 2022 | 21.74T | 214.2B | 0.98% |
| 2023 | 22.74T | 203.6B | 0.89% |
| 2024 | 23.23T | 347.5B | 1.47% |

FY2017's outlier share is driven almost entirely by FY2017 Q1 — see the FY2017 Q1
coverage gap, still under discussion.

The bucket exists **only** in the function file. The subfunction file, federal accounts,
and awards all have zero NULL `budget_function_id` and the same 19 real function codes.

Critically, the subfunction file rolls up to the function file **exactly**:

| Check | Result |
|---|---|
| Cells compared (8 FY × 4 Q × 19 functions) | 589 |
| Function present, subfunction missing | 0 |
| Match within $1 | 589 of 589 |
| Max absolute difference | $0.000244 (float noise; disappears in `DECIMAL`) |

So the function file carries no information the subfunction file lacks — apart from the
32 Unreported rows, which have no subfunction breakdown.

Loading both files as separate tables would give Power BI users two different answers to
"what was spent in FY2024 Q4" — $9,682.9B from the function table, $9,518.5B from the
subfunction table — with nothing in the model indicating which is correct.

**Confirmed fix**

Store a single fact at **subfunction grain** and derive the function level by `GROUP BY`.
Because the rollup is exact, no information is lost, and the two levels become incapable
of disagreeing — there is only one number.

To stop the Unreported bucket falling out of that single table, it gets a sentinel member
at both levels:

```
dim_budget_function
  (-1, 'UNK', 'Unreported Data')                            <- sentinel parent

dim_budget_subfunction
  (-1, 'UNK', 'Unreported Data', parent_function_key = -1)  <- sentinel child

fact_budget_subfunction_quarterly
  2,092 real rows + 32 Unreported rows = 2,124
```

The 32 rows are copied across **one-to-one, amounts untouched**. The amount is *not*
allocated or apportioned across real subfunctions — the shares are unknowable and any
split would be fabricated. The row simply gains a `budget_subfunction_id` of `UNK`,
which states the unknown explicitly rather than leaving a NULL.

```
BEFORE  (function file)
  fy    quarter  function_id  function_name     amount
  2024  4        NULL         Unreported Data   164.4B

AFTER   (appended to subfunction fact)
  fy    quarter  function_id  function_name     subfunction_id  subfunction_name  amount
  2024  4        UNK          Unreported Data   UNK             Unreported Data   164.4B
```

Provenance is recorded so derived rows stay auditable:

```sql
source_grain ENUM('subfunction','function_unattributed') NOT NULL
```

**Consequences**

- `fact_budget_function_quarterly` is **not created** — it is 100% derivable.
  The SQL model will therefore not mirror the source CSVs one-for-one.
- `GROUP BY function_key` reproduces all 621 rows of the original function file exactly,
  Unreported included.
- Totals tie back to USASpending at both levels.
- Power BI drill-down never dead-ends: Unreported Data drills into a single same-named
  child and stops.
- Rejected alternative: leaving the hierarchy ragged and relying on Power BI's
  *Hide Blank Members* setting. It works, but buries the problem in report configuration
  where it is invisible and easy to get wrong on the next report.

### Gap 2 — FY2017 Q1 has no attribution, breaking FY2017 Q2 per-quarter values · `CONFIRMED`

**Problem**

FY2017 Q1 contains exactly one row — the Unreported Data bucket. No function rows exist, and
the subfunction, agency, and federal account files have **zero** rows for that quarter.

The money itself is correct. FY2017 Q1 totals $1,447.7B, which is 23.9% of that fiscal year —
squarely in line with every other year (18.2%–25.3%). Nothing is missing; only the
attribution is.

The reason is visible in the Unreported series itself:

```
Unreported Data, FY2017 (cumulative)
  Q1   +1,447.7B     <- nothing classified yet
  Q2      -50.8B     <- reclassified into real functions
  Q3      +66.6B
  Q4      +97.9B
```

USASpending had attributed nothing in Q1; by Q2 it had pushed all of it into real functions.

**Consequence**

Amounts are cumulative YTD, so the per-quarter figure is `Qn − Qn−1`. With no FY2017 Q1 to
subtract from, a naive computation uses a zero baseline and produces a **six-month** value in
a column labelled one quarter:

```
NATIONAL DEFENSE, per-quarter spending ($B)
           Q1     Q2              Q3     Q4
FY2017     ---    494  <- WRONG   197    240      (494 = Oct-Mar, ~2.4x too big)
FY2018     299    205  <- right   240    252
```

The value is not fabricated, but it measures a different span than the column claims, and it
looks entirely plausible in a chart.

**Alternative tested and rejected: ratio-based imputation**

Estimating FY2017 Q1 per function from the median Q1/Q2 ratio over FY2018–2024, then
validating the sum against the known $1,447.7B total:

```
Estimated sum : 1,485.5 B
Actual        : 1,447.7 B
Error         :   +37.8 B   (+2.6%)
```

The aggregate result is good, but per-function reliability is far too uneven to publish.
Coefficient of variation of the Q1/Q2 ratio across the 7 observed years:

| Function | Ratio range | CV |
|---|---|---|
| Veterans Benefits | 0.493 – 0.516 | 0.017 |
| Social Security | 0.471 – 0.498 | 0.018 |
| Health | 0.421 – 0.481 | 0.041 |
| Medicare | 0.441 – 0.500 | 0.049 |
| National Defense | 0.471 – 0.683 | 0.117 |
| Income Security | 0.235 – 0.507 | 0.212 |
| Agriculture | 0.247 – 0.659 | 0.329 |
| Transportation | 0.325 – 0.797 | 0.356 |
| Education/Training | 0.157 – 0.817 | 0.367 |
| Commerce & Housing Credit | 0.061 – 0.887 | 0.662 |

Entitlement programs pay on a fixed schedule and estimate well; discretionary ones do not.
The +2.6% aggregate accuracy is partly luck — the eight largest functions are 90% of the
total, and small-function errors happened to cancel.

Rejected because: it changes no downstream decision (FY2017 Q2 sits in the *training* set of
a model already at 3.8% MAPE); a second amount column imposes permanent explanation overhead
on every DAX measure and query; and a column mixing near-exact rows with noise, with no way
to tell them apart in a chart, is worse than no column. A refinement exists if it is ever
needed — estimate shares rather than levels and scale them to the known total, making the
total exact by construction — but it should only be added against a concrete request, and
always in a separate flagged column.

**Confirmed fix**

Store `amount_qtr = NULL` for FY2017 Q2. NULL states the truth: the quarterly figure is
unknowable. Charts skip it and `SUM` ignores it, whereas any stored number asserts a
certainty that does not exist.

- **68 rows affected** — 67 subfunction rows at FY2017 Q2, plus the `UNK` sentinel row.
- The sentinel's naive delta would be −50.8B − 1,447.7B = **−1,498.5B**, an artefact of
  reclassification rather than real deobligation. It must be NULL for the same reason.
- `amount_ytd` stays populated and correct throughout — $494B genuinely is National Defense's
  year-to-date figure at Q2. Only the derived quarterly value is unknowable.
- Every other quarter across all 8 years computes cleanly.

**Related: coverage windows differ by subject area**

| Dataset | Coverage | Quarters |
|---|---|---|
| Budget functions | 2017Q1 → 2024Q4 | 32 (31 with attribution) |
| Budget subfunctions | 2017Q2 → 2024Q4 | 31 |
| Agency | 2017Q2 → 2024Q4 | 31 |
| Federal accounts | 2017Q2 → 2024Q4 | 31 |
| Geography | 2008Q1 → 2024Q4 | 68 |

Geography spans 17 years, everything else spans 8. Once they share one `dim_date` in Power BI,
any hierarchical visual sliced to FY2008–2016 returns blank, and users read blank as "broken"
rather than "not collected." A coverage table makes the distinction explicit:

```sql
dim_subject_coverage (
  subject               VARCHAR(40) PRIMARY KEY,   -- 'budget_function', 'agency', 'geography'
  first_date_key        INT,   -- first period with any data
  first_detail_date_key INT,   -- first period with attributed detail
  last_date_key         INT,
  note                  VARCHAR(255)
)
```

### Gap 3 — Cumulative amounts decrease (deobligations) · `CONFIRMED`

**Problem**

A cumulative YTD total should only rise within a fiscal year. In 25 of 1,552 comparisons
(1.6%) at subfunction grain, it falls. At function grain only 3 appear, because opposing
movements cancel when aggregated — the finer grain is the honest view.

These are **not** errors. The government does not only obligate money, it also cancels
commitments and takes funds back (deobligation). When deobligations exceed new obligations
in a quarter, the running total drops.

Worked example — Unemployment Compensation (subfunction 603), $B:

```
Running total for the year
  FY2021:  Q1=148.3   Q2=360.2   Q3=543.9   Q4=624.1     <- climbs all year (COVID)
  FY2022:  Q1= 57.9   Q2= 66.9   Q3= 23.4   Q4= 44.7     <- Q3 falls

Per-quarter (this quarter minus last)
  FY2022:  Q1=+57.9   Q2= +8.9   Q3=-43.4   Q4=+21.2     <- a negative quarter
```

FY2022 Q3 is precisely when pandemic unemployment programs ended and states returned unused
funds. The $-43.4B is real money moving the other way.

**Evidence these are genuine**

Violations occur **only in Q3 or Q4, never Q2** — deobligations happen late in the year as
programs close out:

| FY | Q3 | Q4 |
|---|---|---|
| 2017 | 11 | 1 |
| 2020 | 2 | 0 |
| 2021 | 1 | 2 |
| 2022 | 1 | 3 |
| 2023 | 1 | 1 |
| 2024 | 1 | 1 |

The repeat offenders are exactly the volatile grant programs where money gets returned:

| Subfunction | Years affected | Worst drop |
|---|---|---|
| Farm income stabilization | 4 | −19.0B |
| Area and regional development | 3 | −32.1B |
| Unemployment compensation | 2 | −43.4B |
| Housing assistance | 2 | −15.2B |

FY2017 Q3 carries 11 of the 25, consistent with the attribution restatements established in
Gap 2.

Separately, **Deposit insurance (373) has genuinely negative cumulative amounts** in 4 rows,
down to −3.58B — premiums collected exceed payouts. Legitimate government accounting.

**Confirmed fix**

Change nothing in the data. The gap is that the *schema* must permit these values and
validation must not treat them as failure.

- **No `CHECK (amount_qtr >= 0)`** — would reject 25 legitimate rows.
- **No `CHECK (amount_ytd >= 0)`** — would reject Deposit insurance.
- `DECIMAL(18,2)` stays **signed** on both amount columns.
- **Never clamp or force monotonicity.** Doing so would erase real deobligations and inflate
  totals.
- The monotonicity check in the validation suite is a **monitored report with known
  exceptions**, not a blocking assertion. As a hard rule it would fail every future load on
  data that is correct.

No `is_deobligation` flag column: it is exactly `amount_qtr < 0`, derivable in DAX, and a
stored copy would only be another thing to keep in sync.

Remaining risk is human — a downward bar in a Power BI quarterly chart reads as a bug.
Addressed with a note in the Power BI model description stating that negative quarters are
deobligations.

### Gap 4 — No date column; fiscal-calendar logic duplicated in 4 notebooks · `CONFIRMED`

**Problem**

Time is stored as two separate integers, `fy` and `quarter`. There is no date anywhere.

Sorting by `quarter` interleaves years — FY2017 Q2 lands beside FY2018 Q2, a full year apart.
And Power BI requires a marked Date table before any time intelligence works at all: no
year-over-year, no same-quarter-last-year, no running totals.

The federal fiscal year starts in **October of the previous calendar year**:

```
FY2017 Q1  =  Oct, Nov, Dec 2016    <- calendar 2016, not 2017
FY2017 Q2  =  Jan, Feb, Mar 2017
FY2017 Q3  =  Apr, May, Jun 2017
FY2017 Q4  =  Jul, Aug, Sep 2017
```

Anyone querying `year = 2017` without knowing this silently gets the wrong quarter. The rule
currently sits copy-pasted in **four notebooks** (02, 03, 04, 05), as does the COVID flag:

```python
quarter_to_month = {1: (10, -1), 2: (1, 0), 3: (4, 0), 4: (7, 0)}
df['covid'] = df['fy'].isin([2020, 2021]).astype(int)
```

Adding the SQL load and the Power BI model would make it six copies of one rule.

**Decision: quarter START date**

Each quarter spans three months, so one day must represent it:

```
FY2017 Q2  covers  Jan 1 ─────────── Mar 31
                    ^                  ^
                  start              end
```

The decision to model per-quarter amounts (Gap 5) settles this. Quarterly spending is a
**flow** — money moving across the whole three months, not measured on a single day. Flows are
conventionally dated by period start. An end date would only suit a snapshot ("balance as of
31 March"), which describes `amount_ytd` — and that is no longer a modelling target.

Two practical reinforcements:

- **The tooling assumes it.** `pd.Period('2024Q1').to_timestamp()` returns 1 January, and
  Prophet's `make_future_dataframe()` emits period starts. End dates would require converting
  at every boundary, each a chance to be off by one quarter.
- **It extends cleanly.** Month-start is always the 1st; month-end is 28/29/30/31.

**Confirmed fix**

Compute the date **once, during cleaning**, and write it into the cleaned CSVs:

```
fy    quarter   ds            obligated_amount
2017  2         2017-01-01    389,396,448,520
2018  1         2017-10-01    202,135,000,000
```

Build `dim_date` in MySQL — one row per day from **2007-10-01** (geography's FY2008 Q1) through
**2024-09-30**, ~6,200 rows:

```sql
dim_date (
  date_key          INT PRIMARY KEY,   -- 20161001
  full_date         DATE,              -- 2016-10-01   <- facts join here
  fiscal_year       SMALLINT,          -- 2017
  fiscal_quarter    TINYINT,           -- 1
  fyq               VARCHAR(10),       -- 'FY2017Q1'
  period_start_date DATE,              -- 2016-10-01
  period_end_date   DATE,              -- 2016-12-31   <- still available if needed
  is_covid          TINYINT(1)
)
```

Both dates live on the dimension, so nothing is lost, but facts join on one key only and there
is never ambiguity about which date a row uses. Mark it as the Date Table in Power BI. The
COVID flag moves here too, defined once instead of four times.

---

### Gap 5 — `amount_qtr` not stored; models trained on the wrong series · `CONFIRMED`

**Problem**

Only the cumulative value is stored. The per-quarter delta is recomputed ad hoc inside the
forecasting notebooks, so every consumer derives its own version.

Cumulative data is **not additive**. Summing it across quarters double-counts, because each
quarter restates the running total. A default `SUM` in Power BI over `amount_ytd` looks
entirely reasonable in a visual and is silently wrong.

**The larger finding: the 3.8% MAPE headline was an illusion**

Test — guess "FY2024 will be the same as FY2023." No model, no fitting:

```
On CUMULATIVE numbers                    On QUARTERLY numbers
  qtr  guess  actual  error                qtr  guess  actual  error
   Q1   2.15   2.33    7.7%                 Q1   2.15   2.33    7.7%
   Q2   4.59   4.53    1.3%                 Q2   2.44   2.20   10.8%
   Q3   6.87   7.04    2.4%                 Q3   2.28   2.51    9.0%
   Q4   9.33   9.68    3.6%                 Q4   2.46   2.65    7.0%
             AVERAGE:  3.8%                           AVERAGE:  8.6%
```

**SARIMA on cumulative also scored 3.8%** — identical to guessing. The model added nothing.
XGBoost's 8.3% on cumulative was *worse* than guessing.

Cumulative series barely move year to year (FY2023 Q4 = 9.33T → FY2024 Q4 = 9.68T, a 3.6%
change), so almost anything predicts them well and MAPE is divided by large denominators. The
headline number described the *data's shape*, not the *model's skill*. Over the full FY2023–24
test window the seasonal-naive baseline scores 4.37% cumulative versus 7.84% quarterly — the
same conclusion.

**Confirmed fix**

Store both columns. `amount_qtr` is the primary additive measure and the sole modelling target;
`amount_ytd` is retained for reconciliation only.

```sql
amount_qtr DECIMAL(18,2) NULL,   -- primary; additive; modelling target
                                 -- NULL where underivable (Gap 2)
amount_ytd DECIMAL(18,2)         -- reporting only; ties to published USASpending figures
```

Derived once during the transform step:

```sql
amount_ytd - LAG(amount_ytd, 1, 0) OVER (PARTITION BY entity_key, fy ORDER BY quarter)
```

Four decisions follow:

1. **Train every model on `amount_qtr` only.** Cumulative cannot distinguish a good model from
   a bad one — guessing ties SARIMA on it.
2. **Derive the cumulative forecast by cumulating the quarterly forecast.** Never model both
   independently: `cumsum(quarterly) != cumulative`, so two separate models would give two
   different answers for the same year with no principled tiebreak.
3. **Add seasonal naive as a permanent fourth model** beside Prophet, SARIMA, and XGBoost.
   Nothing in notebook 06 currently answers "is this better than doing nothing?", which
   outranks "which of my three models won."
4. **Never forecast `amount_ytd`.** It is a reporting column.

In Power BI, `amount_qtr` drives the default measures; `amount_ytd` is exposed only through an
explicitly named measure so it cannot be casually summed. A `meta_table_semantics` table
records `is_cumulative` per fact so the convention is discoverable rather than tribal knowledge.

**Expected consequences**

Headline MAPE will get **worse**, and that is the point — the bar rises from 3.8% to 8.6%.
A model landing at 5% would then represent a genuine ~40% improvement over doing nothing,
a far stronger claim than 3.8%-versus-3.8%.

The model ranking will likely **flip**. Notebook 06's own evidence: SARIMA collapses on
per-quarter data (58.3% MAPE on geography) while Prophet handles it (13.7%). SARIMA's edge came
entirely from seasonal differencing cancelling the accumulation pattern; without accumulation
that advantage disappears.

The README, the dashboard's model-comparison page, and the "data structure determines model
choice" finding all need rewriting afterward. The finding gets *stronger* — both structures
will have been tested across all four layers rather than inferred from geography alone — and
gains a better headline:

> Forecasting cumulative YTD data gave 3.8% MAPE, but a seasonal naive baseline gave the same
> 3.8%. The models were merely matching a rule of thumb. Switching to per-quarter data raised
> the naive baseline to 8.6% and revealed which models genuinely add signal.

### Gap 6 — Dimension members with no fact data · `CONFIRMED`

**Problem**

The reference files list the official OMB taxonomy; the data uses less of it.

```
budget_subfunctions.csv (reference)    72 subfunctions
the data actually uses                 68
                                        4 never appear

budget_functions.csv (reference)       20 functions
the data actually uses                 19
                                        1 never appears
```

Loaded as dimensions, Power BI slicers show all 72. A user clicking "Postal service" gets blank
visuals, which reads as a broken report rather than "this category has no spending."

**Evidence — the five are structurally inapplicable, not merely absent**

Checked across the entire dataset: federal accounts, awards (8.3M rows), and recipients
(12.5M rows). **Zero occurrences of any of the five, anywhere.**

| Code | Purpose | Why empty |
|---|---|---|
| 990 / 999 Multiple functions | bucket for spending spanning several functions | USASpending's quarterly breakdown always assigns to a specific function |
| 050 National Defense *(subfunction)* | catch-all child of function 050 | Defense is always split into 051 DoD-Military, 053 Atomic energy defense, 054 Defense-related |
| 372 Postal service | Postal Service spending | off-budget since 1971 — self-funded, reports no federal obligations |
| 809 Deductions for offsetting receipts | negative-receipts category | belongs to budget *authority* reporting, not *obligations* data |

These are not "no data yet." Postal service will never carry obligations regardless of how many
additional years are collected.

**Confirmed fix**

Build dimensions from the reference files — all 72 subfunctions and 20 functions — and add a
flag:

```sql
dim_budget_subfunction (
  subfunction_key   SMALLINT PRIMARY KEY,
  subfunction_code  CHAR(3),
  subfunction_name  VARCHAR(100),
  function_key      SMALLINT,     -- parent
  has_fact_data     TINYINT(1)    -- 0 = in the official taxonomy, not applicable to obligations
)
```

Power BI slicers filter on `has_fact_data = 1`, so the dead ends disappear while the full
taxonomy stays in the database.

Chosen over building dimensions from the fact data (`SELECT DISTINCT`, 68 rows) because the
flag carries real information: it lets "why isn't Postal Service in this report?" be answered
with a documented fact rather than silence. An authoritative reference file for a dimension is
uncommon — most projects reverse-engineer dimensions from transaction data — and discarding it
to save a filter clause trades a permanent asset for a small convenience. Cost is four extra
rows in a 72-row table.

Name consistency between the reference files and the fact data was verified at zero mismatches,
so the usual risk of reference-vs-actual drift does not apply here.

### Gap 7 — The same code means two different things · `CONFIRMED`

**Problem**

Three codes are used as **both** a function and a subfunction:

| Code | As function | As subfunction |
|---|---|---|
| 000 | Governmental Receipts | Governmental Receipts |
| 050 | National Defense | National Defense |
| 400 | Transportation | Transportation |

These are **catch-all children** — a slot for spending that belongs to the function but fits no
specific subfunction. The government reuses the parent's code for it.

The collision in real data, FY2023 Q4:

```
  function_id  function_name    subfunction_id  subfunction_name          amount
  400          Transportation   400             Transportation             0.06B   <- same code
  400          Transportation   401             Ground transportation    100.41B
  400          Transportation   402             Air transportation        45.37B
  400          Transportation   403             Water transportation      14.16B
  400          Transportation   407             Other transportation       1.87B
```

Code `400` is simultaneously the parent worth $161.9B and one of its own children worth $0.06B —
identical code, identical name, amounts differing by a factor of 2,700.

**Two distinct failures**

1. *Ambiguous joins.* `JOIN dim ON fact.code = dim.code` cannot say which `400` it means. Worse,
   `SELECT DISTINCT code, name` returns `400, Transportation` **once**, silently collapsing two
   different things into one row.
2. *Confusing drill-down.* Because the child shares the parent's name, Power BI renders a
   category apparently nested inside itself — reads as a bug even though the data is correct.

**Confirmed fix — part 1: surrogate keys, so codes stop being links**

Two separate dimension tables, each with its own invented key sequence:

```
dim_budget_function                    dim_budget_subfunction
 key  code  name                        key  code  name              parent
  9   400   Transportation               31  400   Transportation       9
                                         32  401   Ground transport     9
                                         33  402   Air transport        9
```

As a function, Transportation is key **9**. As a subfunction, key **31**. Different numbers, so
the collision disappears. Facts store keys only — the ambiguous code never appears in a
joinable column:

```
fact_budget_subfunction_quarterly
 date_key   function_key  subfunction_key   amount
 20230701        9              31           0.06B
 20230701        9              32         100.41B
```

```sql
JOIN dim_budget_function    f ON fact.function_key    = f.function_key      -- 9
JOIN dim_budget_subfunction s ON fact.subfunction_key = s.subfunction_key   -- 31
```

The wrong join becomes unwritable. Codes remain in the database as **labels** for display and
for tracing back to USASpending; they simply stop being **links**. If a natural key is ever
needed it must be `(level, code)` — never `code` alone.

**Confirmed fix — part 2: a display name for the catch-all children**

Surrogate keys fix the database but not what a user sees. Add a display-only column:

```sql
subfunction_name  VARCHAR(100),   -- 'Transportation'                official OMB name
display_name      VARCHAR(120)    -- 'Transportation (unspecified)'  shown in Power BI
```

```
BEFORE                                  AFTER
v Transportation        $161.9B         v Transportation                 $161.9B
    Transportation      $  0.06B            Transportation (unspecified) $  0.06B
    Ground transport    $100.41B            Ground transportation        $100.41B
```

Chosen over renaming outright, which would break the tie back to the official taxonomy — the
same reasoning as keeping `amount_ytd` alongside `amount_qtr`.

### Gap 8 — Zero-amount rows, and what zero means · `CONFIRMED`

**Problem**

43 of 2,092 rows are exactly zero, split across two different situations:

**Governmental Receipts (000)** — present in all 31 quarters, **zero in every one**. Never had a
value.

**Transportation (400)** — the catch-all child from Gap 7:

```
2017Q2 ... 2021Q1     row does not exist at all      (16 quarters)
2021Q2 ... 2023Q1     row exists, value = 0          ( 4 quarters)
2023Q2 ... 2023Q4     row exists, value = $62M       ( 3 quarters)  <- its only data, ever
2024Q1 ... 2024Q4     row exists, value = 0          ( 4 quarters)
```

**The distinction that matters**

The data contains both "no row" and "a row saying zero", and they are different claims:

```
no row       = the category was not reported at all
row with 0   = the category was reported, and the amount was zero
```

Transportation 400 exhibits both — absent until 2021Q2, then reported-as-zero, then briefly
funded. The source genuinely distinguishes them, so zero carries information and must not be
flattened into missing (or vice versa). Filling the 16 absent quarters with zeros would assert
"reported as zero" when the truth is "not reported."

The panel is otherwise complete: 67 of 68 subfunctions appear in all 31 quarters. Transportation
400 is the only member with gaps, so there is no widespread sparsity problem.

**Confirmed fix**

1. **Keep the zeros; change nothing in the data.** They are reported facts.
2. **Do not fill missing rows.** Absent stays absent, so charts show a gap rather than a false
   zero.
3. **Fold Governmental Receipts into Gap 6's flag** rather than inventing a second mechanism.

Governmental Receipts is a *receipts* category inside an *obligations* dataset — structurally
the same situation as Gap 6's Postal service and Deductions for offsetting receipts. It differs
only in being reported as zero rather than omitted. So Gap 6's flag widens slightly:

```sql
has_fact_data TINYINT(1)
  -- 0 = never carries actual spending in this dataset
  --     (either no rows at all, or rows that are always zero)
```

| Member | Rows | Flag | Reason |
|---|---|---|---|
| Postal service (372) | none | 0 | off-budget since 1971 |
| Deductions for offsetting receipts (809) | none | 0 | receipts category |
| Multiple functions (990 / 999) | none | 0 | never assigned |
| National Defense (050 subfunction) | none | 0 | catch-all, unused |
| **Governmental Receipts (000)** | **31, all zero** | **0** | **receipts category** |
| Transportation (400 subfunction) | 15, mostly zero | 1 | had $62M in FY2023 — real |

One filter, `has_fact_data = 1`, cleans every Power BI slicer, and Gaps 6 and 8 are handled by a
single mechanism. Transportation 400 stays flagged `1` because it genuinely had spending once —
rare data is still data.

Net effect: no data changes, no columns beyond Gap 6's flag, and the zero-versus-missing
distinction is preserved rather than destroyed.

### Gap 9 — Single-child functions make drill-down uninformative · `CONFIRMED`

**Problem**

Three functions have exactly one subfunction, so expanding the hierarchy reveals nothing new:

```
  570 Medicare              $1,582.7B
    +- 571 Medicare         $1,582.7B    <- identical

  650 Social Security       $1,541.0B
    +- 651 Social security  $1,541.0B    <- identical

  000 Governmental Receipts      $0.0B
    +- 000 Governmental Receipts $0.0B   <- identical
```

Medicare and Social Security are the **#1 and #2 largest functions** in the dataset, so this
affects the biggest numbers on any report. Children per function range from 1 (Medicare, Social
Security) to 7 (General Government), meaning drill-down depth is uneven across the hierarchy.

**Confirmed fix**

Document it; change nothing. This is a characteristic of the OMB taxonomy, not a defect, and
Gap 1's decision already handles it structurally — storing only the subfunction grain and
deriving the function level by `GROUP BY` means a single-child function rolls up correctly with
no special casing. The only residual cost is a user drilling into Medicare and seeing the same
figure twice.

Recorded here so the behaviour is understood rather than re-investigated later.

---

### Gap 10 — Name casing is inconsistent · `CONFIRMED`

**Problem**

```
  function name    : 'Social Security'    <- Title Case
  subfunction name : 'Social security'    <- Sentence case
```

The same label, capitalised two ways. Across the subfunction file:

| Style | Count | Example |
|---|---|---|
| Sentence case | 63 of 68 | "Agricultural research and services" |
| Title Case | 3 | "Governmental Receipts", "Medicare", "Transportation" |
| Other | 2 | |

Function names are Title Case; subfunction names are overwhelmingly Sentence case. The three
Title Case subfunctions are exactly those duplicating their parent's name — they inherited the
parent's styling. `Social security` is the single-child that did not.

This is not a join risk, since Gap 7 moved joins onto surrogate keys. It is a display
inconsistency that surfaces in every Power BI slicer and chart legend.

**Confirmed fix**

Reuse Gap 7's `display_name` column rather than adding another. It is already being introduced
for the catch-all children; extend it to carry normalised casing:

```
key  code  name (official)      display_name
40   651   Social security      Social Security
31   400   Transportation       Transportation (unspecified)
32   401   Ground transporta…   Ground Transportation
```

Official names stay untouched for tracing back to OMB; `display_name` is what reports render.
Same pattern as Gaps 6 and 8 sharing one flag — one mechanism absorbing several related
problems rather than a new column for each.

Chosen over leaving casing as-is (defensible on faithful-to-source grounds) because
`display_name` already exists for Gap 7, so normalising costs nothing extra.

---

## `agency_ALL_FY.csv` — Level 3

### Gap 11 — Cleaning silently drops $1,089B of "Unreported Data" · `CONFIRMED`

**Problem**

The raw file holds 63 rows with a null agency id, every one named **"Unreported Data"**. The
cleaning applies `dropna(subset=['agency_id'])` and deletes them. Of those, **31 fall inside the
kept subset and carry $1,089.1B**.

This is the *same bucket* handled in Gap 1 for budget functions — verified by comparing values:

```
Agency "Unreported Data" by quarter ($B)
        Q1      Q2      Q3      Q4
2017    ---   -50.8    66.6    97.9
2018    9.7     9.7    32.4    43.8
2020   -1.8  -175.3  -119.6    70.0
2024   35.3    65.6    82.2   164.4
```

FY2024 reads 35.3 / 65.6 / 82.2 / 164.4 — identical to the budget function figures in Gap 1.
FY2017 Q2 is −50.8 in both. Same money, reported in both datasets, preserved in one and deleted
in the other.

**Impact — it breaks cross-level reconciliation**

```
budget FUNCTION total (incl Unreported)  :  $9,682.9B
agency total (Unreported dropped)        :  $9,518.5B
agency Unreported that was deleted       :  $  164.4B
                                            ----------
agency total if restored                 :  $9,682.9B   <- exact match
```

The current cleaning manufactures a $164.4B discrepancy between the function and agency levels
purely as an artefact of inconsistent row handling.

**Confirmed fix**

Apply Gap 1's sentinel pattern — no new mechanism:

```
dim_agency: (-1, 'UNK', 'Unreported Data')
```

Stop dropping the rows; map them to `agency_key = -1`. Money preserved, levels reconcile, and
the treatment matches budget functions.

---

### Gap 12 — `agency_type` is a constant column · `CONFIRMED`

**Problem**

Every one of 3,331 rows carries `agency_type = 'agency'`. The column holds zero information.

**Confirmed fix**

Drop it during cleaning. Consistent with the existing treatment of `geo_layer` in the geography
files, which is dropped for exactly this reason, and with `total` in the budget quarterly files.

---

### Gap 13 — Panel is incomplete; agencies appear and disappear · `CONFIRMED`

**Problem**

Agency counts move every quarter:

```
        Q1    Q2    Q3    Q4
2017   ---    93    98   101
2018   102   100   104   105
2021   111   109   113   113
2024   108   109   109   108
```

Only **83 of 116** agencies are present in all 31 periods; some appear in as few as 3. There are
also **91 zero-amount rows**.

Unlike the budget taxonomy, this is partly genuine — agencies are created, merged, and abolished
over an 8-year window — and partly a reporting gap. Both look identical in the data.

**Confirmed fix**

Same treatment as Gap 8, reusing the same mechanism rather than adding another:

1. **Keep the zeros.** They are reported facts.
2. **Do not fill missing periods.** Absent stays absent, so a chart shows a gap rather than a
   false zero. Filling would assert "reported as zero" where the truth is "not reported".
3. **Use `has_fact_data` on `dim_agency`**, flagging any agency that never carries non-zero
   spending.

The distinction between "no row" and "a row saying zero" carries information here and must be
preserved rather than flattened.

---

### Carry-overs confirmed for this file

| Gap | Agency impact |
|---|---|
| 2 | 93 rows at FY2017 Q2 need `amount_qtr = NULL` — same missing-Q1-baseline problem |
| 3 | 47 deobligations (1.9%), 10 negative rows — signed decimals, no CHECK constraints |
| 4 | `ds` column added during cleaning; joins to shared `dim_date` |
| 5 | `amount_qtr` primary, `amount_ytd` retained — agency data is cumulative YTD |
| 7 | surrogate `agency_key`; codes never used as join keys |

Gaps 9 and 10 do not apply — no single-child hierarchy, and agency names are internally
consistent.

### Verified clean — `agency_ALL_FY.csv`

- `agency_id` ↔ `agency_code` ↔ `agency_name` are **perfectly 1:1:1** across all 116 agencies.
- Zero duplicates on `(fy, quarter, agency_id)`; zero exact duplicate rows.
- Zero nulls in every column of the cleaned file.
- Amounts exact to 2 decimal places, max 13 integer digits → `DECIMAL(18,2)` confirmed.
- **The period→quarter reconciliation logic is correct.** Verified FY2020's mixed granularity —
  quarter rows cover Q1–Q2, period rows P9→Q3 and P12→Q4, with no overlap conflict — and the row
  arithmetic ties out (1,353 quarter + 2,009 period at P3/6/9/12 = 3,362, less 31 dropped
  Unreported rows = 3,331). This was the most likely place for a subtle bug and it is sound;
  the only defect is Gap 11's row deletion.

---

## `federal_accounts_ALL_FY.csv` + `federal_accounts_with_agency_ALL_FY.csv` — Level 4

### Gap 14 — `federal_account_code` is not a valid key · `CONFIRMED`

**Problem**

2,236 accounts share only **1,617 distinct codes**. 320 codes are reused across accounts.
Code `100` alone covers **25 different accounts**:

```
  account_id   code    number      agency   name
  5922         100     093-0100    1125     Salaries and Expenses, Federal Mediation…
  5965         100     097-0100    1173     Operation and Maintenance, Defense-Wide…
  3995         100     015-0100    252      Salaries and Expenses, Foreign Claims…
  4568         100     024-0100    503      Salaries and Expenses, Office of Personnel…
  4593         100     027-0100    538      Salaries and Expenses, Federal Communications…
```

The cause: **the code is only half of the account number.**

```
093-0100  =  agency prefix 093  +  account code 0100
097-0100  =  agency prefix 097  +  account code 0100
             |---- differs ---|    |--- identical ---|
```

Every agency numbers its accounts from the same series — `0100` is typically "Salaries and
Expenses", and every agency has one. The code repeats across agencies by design. It is an
apartment number, not an address.

**The three identifiers**

| Field | Example | What it is | Unique? |
|---|---|---|---|
| `federal_account_id` | `5922` | USASpending's internal row ID | yes — 2,236 distinct |
| `federal_account_code` | `100` | account portion only, no agency | **no** — 320 collisions |
| `federal_account_number` | `093-0100` | official Treasury account symbol | yes — 2,236 distinct |

Both `id` and `number` are unique, but `id` is arbitrary — meaningful only inside USASpending's
database and liable to change if they rebuild it. `number` is the official, publicly documented,
stable identifier a budget analyst would recognise.

`federal_account_name` is also **not** unique — 2,221 names for 2,236 accounts (see Gap 16).

**Note:** `federal_account_code` has lost its leading zero — the number reads `093-0100` while
the code reads `100`. Third instance of the zero-padding defect, after the awards `'50'` vs
`'050'` bug and the county FIPS truncation.

**Confirmed fix**

```sql
dim_federal_account (
  account_key      MEDIUMINT PRIMARY KEY,   -- surrogate; what facts join on
  account_number   VARCHAR(20) UNIQUE,      -- '093-0100'  <- the business key
  account_id       INT,                     -- USASpending ID, kept for traceability
  account_code     VARCHAR(10),             -- display only; NOT unique, never a key
  account_name     VARCHAR(200),
  agency_key       SMALLINT                 -- safe: account -> agency is 1:1
)
```

1. **Never join on `account_code`** — it would match up to 25 accounts at once and silently
   multiply amounts.
2. **`account_number` is the validation target** — duplicate account numbers after a load mean
   something is wrong.
3. Facts join on `account_key`, so the ambiguity cannot reach a query. Same principle as Gap 7,
   with 320 collisions instead of 3.

---

### Gap 15 — `federal_account_type` is a constant column · `CONFIRMED`

Every row carries `federal_account_type = 'federal_account'`. Zero information. Drop it during
cleaning — identical to Gap 12's `agency_type`.

---

### Gap 16 — 15 account names are duplicated · `CONFIRMED`

**Problem**

```
"Alabama Highway Bypass Demonstration Project, Federal Highway Administration"
    -> 069-0571
    -> 069-8375      same name, same agency, different accounts
```

15 names are shared by more than one account. Power BI slicers would show identical entries with
no way to tell them apart.

**Confirmed fix**

Use Gap 10's `display_name` column, appending the account number where names collide:
`"Alabama Highway Bypass Demonstration Project (069-0571)"`. Source name stays intact.

---

### Gap 17 — Text quality in account names · `CONFIRMED`

| Issue | Count |
|---|---|
| Double spaces | 38 — e.g. `"School Improvement Programs,  Education"` |
| Trailing period, **inconsistent between the two files** | 1 — account 5177 reads `"…Homeland Security."` in one file and `"…Homeland Security"` in the other |
| Max length | 189 chars → `VARCHAR(200)` |
| Contains commas | 2,185 of 2,221 → `LOAD DATA INFILE` needs quote handling |

**Confirmed fix**

Normalise whitespace and trailing punctuation into `display_name`, keeping the source name
intact — same mechanism as Gap 10. The cross-file trailing period matters most: it means the two
files disagree on one account's name, so whichever is loaded second would otherwise overwrite the
other.

---

### Gap 18 — A quarter of all rows are zero · `CONFIRMED`

**15,048 of 59,084 rows (25.5%)** are exactly zero — an order of magnitude more than any level
above.

This is expected for cumulative data: an account with no spending yet reports zero in Q1 and
gains value later. The zeros are meaningful, not padding.

**Confirmed fix**

Keep them, as in Gap 8. Recorded because the volume matters for Power BI — a quarter of the
largest hierarchical fact contributes nothing to visuals, which is worth knowing before tuning
model size or performance.

---

### Carry-overs confirmed for level 4

| Gap | Impact |
|---|---|
| 2 | 1,833 rows at FY2017 Q2 need `amount_qtr = NULL` |
| 3 | 1,030 deobligations (2.4%), 92 negative rows |
| 4, 5, 7 | apply as-is |
| Hierarchy | the 254 many-to-many `(fy, quarter, account)` keys are covered in the model-shape section |

Panel: **1,488 of 2,236** accounts appear in all 31 periods; the rest come and go — same
treatment as Gap 13.

### Verified clean — level 4

- **The two files agree perfectly on amount.** All 58,830 `(fy, quarter, account)` keys match to
  **$0.00**, maximum difference zero. Joining them to build the chain is safe.
- **No rows lost** in either file's cleaning, and **no Unreported bucket** — Gap 11's defect does
  not recur here.
- Both files cover the identical 2,236 accounts; zero accounts in one but not the other.
- `federal_account_number` is perfectly 1:1 with `federal_account_id` — no collisions either way.
- Amounts exact to 2 decimal places; max 13 integer digits → `DECIMAL(18,2)` confirmed.
- `fiscal_period` was 100% null in the raw `with_agency` file and is correctly dropped by the
  cleaning.

---

## `awards_ALL_FY.csv` + `recipients_ALL_FY.csv` — Level 5

**Both files are cumulative YTD**, contrary to an earlier assumption that they were per-quarter.
Verified — totals rise within every fiscal year:

```
awards      2024:  570 -> 1,159 -> 1,766 -> 2,532  ($B)
recipients  2024:  930 -> 1,974 -> 3,037 -> 4,270  ($B)
```

So Gaps 2, 3 and 5 all apply here, including the FY2017 Q1 gap — both files show no data at
2017 Q1.

### Gap 19 — Zero-padding not applied · `CONFIRMED`

**Problem**

The cleaning notebook zero-pads `budget_function_id` in the budget and federal-account files,
but the awards and recipients cells only rename columns and drop duplicates. The `zfill(3)` is
missing:

```python
# awards cell — no zfill anywhere
chunk = chunk.rename(columns={...})
chunk = chunk.drop(columns=['award_code'])
chunk['award_id'] = chunk['award_id'].astype('Int64')
```

These files hold `'50'`, `'51'`, `'53'`, `'54'` where every other file holds `'050'`, `'051'`,
`'053'`, `'054'`. `'50' == '050'` is **false**, so they do not join.

| File | Affected rows | % |
|---|---|---|
| awards | 535,211 | 6.42% |
| recipients | 649,465 | 5.19% |
| **total** | **1,184,676** | |

Both `budget_function_id` and `budget_subfunction_id` are affected. The codes hit are exactly
those beginning with zero — meaning **National Defense**, the largest budget function at $1.36T.
Under a foreign key the load fails; without one, every National Defense award and recipient row
silently orphans.

**Confirmed fix**

Apply `.str.zfill(3)` to both ID columns in the awards and recipients cleaning cells.

This is the **third instance** of the same defect, alongside the county FIPS truncation
(`1001` instead of `01001`) and `federal_account_code` (`100` instead of `0100`, Gap 14).
Fix as one zero-padding audit across all 22 cleaned files rather than case by case, and add a
post-cleaning assertion that every ID column matches its expected width.

---

### Gap 20 — `total_amount` is a redundant duplicate · `CONFIRMED`

**Problem**

| File | Rows with `total_amount` | Rows where it differs from `obligated_amount` |
|---|---|---|
| awards | 6,749,759 | **0** |
| recipients | 12,502,803 | **0** |

Not one row differs, across **19.25 million comparisons**.

In awards the column is null in 1,584,085 rows, and the rule is exact: **null precisely when
`obligated_amount` is 0** — verified at 1,584,085 matching rows and 0 exceptions. In recipients
it is never null.

**Confirmed fix**

Drop `total_amount` during cleaning. It carries no information and costs roughly 20 million
stored values across the two largest facts. Same reasoning as the `total` column in the budget
quarterly files and the constant columns in Gaps 12 and 15.

### Gap 21 — Null `award_id` / `recipient_id` · `CONFIRMED`

**Problem**

A normal row carries both identifiers:

```
  fy    quarter  award_id     award_name      obligated_amount
  2017  2        128686659    ITCCN140006     136,047.56        <- has both
```

12,938 award rows and 12,506 recipient rows are missing the ID:

```
  2017  2        NULL         SFR63017M2348   1,455.00          <- no ID
  2017  2        NULL         SNI50017M0190   8,880.00          <- no ID
```

SQL needs a key for each award; without an ID these rows have none. Spread evenly across all
8 years (~1,600/year), so the cause is systematic rather than a one-off.

**Recovery tested and rejected**

Matching the missing rows against `award_name` values that *do* have an ID elsewhere:

```
names needing recovery              5,684
  found elsewhere WITH an id          708
     -> mapping to exactly 1 id       536   <- recoverable
     -> mapping to multiple ids       172   <- ambiguous
  never found with an id            4,976   <- unrecoverable
```

Recovery would fix 536 of 5,684 names (9.4%). Not worth the complexity.

**Keying on `award_name` tested and rejected**

The names initially look like real contract numbers, but the value distribution shows otherwise:

```
  NONDATAACT           92 rows
  1                    54 rows
  NODATAACT            41 rows
  0001                 38 rows
  2                    30 rows
  0012                 26 rows
```

`NONDATAACT` is a placeholder meaning "not covered by DATA Act reporting" — one instance appeared
**9 times in a single quarter with 9 different amounts**, so it labels many unrelated awards at
once. `1`, `2`, `0001` are meaningless and would collide across agencies.

The names are a mix of genuine contract numbers and junk placeholders with no reliable way to
distinguish them. Keying on them would create dimension entries literally named "1" and "2" and
would merge unrelated awards sharing a placeholder.

**Confirmed fix**

Apply the Gap 1 / Gap 11 sentinel pattern:

```
dim_award      (-1, 'UNK', 'Unidentified Award')       <- all 12,938 rows
dim_recipient  (-1, 'UNK', 'Unidentified Recipient')   <- all 12,506 rows
```

Rationale:

- **The money is preserved either way.** $432.7B stays in the fact table regardless; only the
  ability to break it down by individual award differs.
- **It is honest.** These awards genuinely cannot be identified. A sentinel states that;
  synthesising keys from `NONDATAACT` would manufacture false precision.
- **The scale is small.** 12,938 of 8,333,844 rows = 0.16%, and $432.7B of $48,494B = 0.9%.
- **It is already the established pattern.** Budget functions and agency both use `UNK` for
  unattributable money, so `award_key = -1` finds exactly the rows nobody can attribute,
  consistently across every level of the model.

---

### Gap 22 — Dimension cardinality and Power BI model size · `CONFIRMED`

**Problem**

Awards and recipients produce far larger dimensions than anything above them:

```
distinct award_id      2,492,939
distinct recipient_id  2,393,588
                       ---------
                       4,886,527 dimension rows
```

High-cardinality free text is what VertiPaq compresses worst, and the Power BI Pro published
dataset limit is 1 GB. This was flagged as a likely blocker during planning.

**Measurement says the risk is smaller than expected**

| Dimension | Distinct | Mean name | Max | Raw text |
|---|---|---|---|---|
| `dim_award` | 2,492,939 | **15 chars** | 62 | 37 MB |
| `dim_recipient` | 2,393,588 | **25 chars** | 120 | 61 MB |
| | | | | **98 MB total** |

The reason: award names are **contract numbers, not descriptions** — `SFR63017M2348` is 13
characters. The original concern assumed long free-text titles, which is what would have
exceeded the budget.

98 MB of raw text before compression, and VertiPaq handles repeated short strings well. The
facts hold integer keys plus one decimal, which compress heavily. Rough estimate: **300–500 MB
total model**, within the 1 GB limit with headroom.

**Confirmed fix**

Load **full detail** — no aggregation, no composite model, no DirectQuery fallback. The simplest
option is viable.

Guardrail: measure the actual `.pbix` size after the first import. If it exceeds ~700 MB, fall
back to aggregating awards while keeping recipients at full detail — recipients carries the
longer names but is the more analytically useful table.

---

### Carry-overs confirmed for level 5

| Gap | Impact |
|---|---|
| 2 | Both files have no FY2017 Q1 data — FY2017 Q2 needs `amount_qtr = NULL` |
| 3 | Deobligation rate expected above level 4's 2.4%; signed decimals, no CHECK constraints |
| 4, 5, 7 | apply as-is |

### Verified clean — level 5

- `total_amount` matches `obligated_amount` in **all 19.25 million** comparisons — see Gap 20.
- Only 1,442 of 2,236 federal accounts appear in awards, and 17 of 19 budget functions.
  Governmental Receipts and Net Interest are absent, which is correct — neither issues awards.
- Award names max 62 characters, recipient names max 120 → `VARCHAR(80)` and `VARCHAR(150)`.

---

## Geography — 12 files (4 basic + 8 by-agency)

All 12 files were re-collected before auditing; the originals were too incomplete to assess
(county held 41 of 68 quarters, district 9, and the agency files 11–34 of 111 agencies). The
re-collected set is complete: 68/68 quarters everywhere, 111/111 agencies, and the agency files
independently reproduce the basic totals to 100.0%.

### Gap 23 — The unattributed bucket is coded three different ways · `CONFIRMED`

**Problem**

Every layer has a bucket for spending that cannot be pinned to a place, but the encoding differs:

```
country / state / district  ->  code = NULL,   name = NULL
county                      ->  code = '00000', name = 'Unattributed County'
```

Seen in the data, country FY2023 Q4:

```
code   name             amount             population
USA    United States    1,270,520,000,000  333,287,557
CHE    Switzerland          2,903,667,000    8,775,760
...
NaN    NaN                      2,260,542          NaN   <- real money, no identifier
```

and the same concept in the county file:

```
code    name                  amount     state_code
42091   Montgomery County   2,836,537,000    42
...
00000   Unattributed County        26,389    00
```

The county form differs because the API genuinely returns `00000` for that layer while
returning nothing at all for the other three. It is source inconsistency, not a cleaning error —
but only the county case was ever handled.

**Why it matters**

1. **NULL cannot be a primary key.** Three of the four layers cannot form `(date_key, geo_key)`
   as they stand — the same blocker as Gap 1.
2. **Two rules for one concept.** Excluding unattributed spending currently needs
   `WHERE geo_code IS NOT NULL` for three layers and `WHERE geo_code <> '00000'` for the fourth.
   Someone will apply one and silently miss the other.
3. **Volume is larger in the by-agency files,** because the bucket recurs per agency:

| File | NULL-code rows |
|---|---|
| country awarding | 218 |
| state awarding | 819 |
| district awarding | 1,838 |
| district funding | 1,496 |

Amounts are small — under 0.1% of each layer — so the inconsistency, not the money, is the cost.

**Confirmed fix**

Sentinel rows inside `dim_geography`, not a separate table:

```
dim_geography                    <- ONE table, all four layers
 geo_key  geo_code  geo_name        geo_layer   population
   -1     UNK       Unattributed    country       NULL
   -2     UNK       Unattributed    state         NULL
   -3     UNK       Unattributed    county        NULL
   -4     UNK       Unattributed    district      NULL
    1     USA       United States   country    333287557
    2     CHE       Switzerland     country      8775760
  244     CA        California      state       39538223
 3500     01001     Autauga County  county         58805
```

Four extra rows in a dimension of roughly 4,000.

The keys differ per layer because this is **one** dimension table, so every `geo_key` must be
unique. Four separate dimension tables could each reuse `-1`, but a single dimension is
preferable: dimensions are never summed, so there is no double-counting risk, and names and
populations are then maintained in one place.

**The facts stay separate** — four tables, one per layer — because those *are* summed, and
stacking the layers produced $4,325.4B against a true $1,266.7B for a single quarter (see the
model-shape section).

```
dim_geography ----+--> fact_geography_country_quarterly
   (one table)    +--> fact_geography_state_quarterly
                  +--> fact_geography_county_quarterly
                  +--> fact_geography_district_quarterly
```

Whatever the source said — `NULL` or `'00000'` — the fact row stores the layer's sentinel key.
Money preserved, identifier standardised, and one filter works everywhere:

```sql
WHERE geo_key > 0     -- excludes unattributed spending, in any layer
```

This is the fifth use of the same pattern, after Gap 1 (budget functions), Gap 11 (agency), and
Gap 21 (awards and recipients).

### Gap 24 — District has no state rollup, though county does · `CONFIRMED`

**Problem**

County carries a state rollup; district does not, despite the same information being present.

```
COUNTY
  code    name                  state_code   state_name
  06037   Los Angeles County       06         California
  29189   St. Louis County         29         Missouri

DISTRICT
  code   name    amount
  4206   PA-06   755,882,900
  2901   MO-01   4,782,292,000
  1198   DC-98   4,116,426,000

  columns: code, name, amount, population, fy, quarter, geo_layer
                                                        ^ no state anywhere
```

**The state is already present twice, and the two agree exactly**

```
code 4206   ->  42 = Pennsylvania FIPS  +  06 = district number
name PA-06  ->  PA = Pennsylvania       +  06 = district number
```

| Check | Result |
|---|---|
| FIPS prefixes mapping to more than one state abbreviation | **0 of 56** |
| State abbreviations mapping to more than one FIPS | **0 of 56** |
| District number in code matches the one in name | **all rows** |

So the rollup is derivable from either source, and each cross-validates the other. Nothing has
to be looked up or inferred.

**Why it matters**

Without those columns it is impossible to drill state → district in Power BI (though state →
county works), to answer "how much went to Pennsylvania's districts" without string-parsing in
every query, or to join district data to state data at all. This is an inconsistency between
layers rather than missing information.

**Two special district numbers, both legitimate**

```
district "00"  ->  at-large    SD-00, AK-00, ND-00, DE-00   (states with one representative)
district "98"  ->  delegate    DC-98, PR-98, GU-98, VI-98   (territories, non-voting)
```

Recorded because `00` and `98` look like placeholders and will otherwise be filtered out by
someone assuming they are junk.

**Confirmed fix**

Derive the two columns county already has, from the code prefix:

```python
df["state_code"] = df["code"].str[:2]                    # '42'
df["state_name"] = df["state_code"].map(FIPS_TO_STATE)   # 'Pennsylvania'
```

`FIPS_TO_STATE` already exists in `collect_geography.py` for the county rollup, so this reuses
it rather than adding a second mapping.

Because the name independently encodes the same state, the derivation is **asserted** rather
than trusted:

```python
assert (df.code.str[:2].map(FIPS_TO_ABBR) == df.name.str[:2]).all()
```

This passes today across all 56 states. Its value is catching the day USASpending changes a code
format — the kind of silent drift that produced the FIPS truncation and let the geography
collection gaps survive unnoticed.

### Gap 25 — Half of all counties share a name with another county · `CONFIRMED`

**Problem**

```
30 states have a "Washington County"
25 states have a "Jefferson County"
24 states have a "Franklin County"
23 states have a "Lincoln County"
23 states have a "Jackson County"
19 states have a "Madison County"
```

```
424 of 1,976 distinct names are shared
1,690 of 3,242 counties  ->  52% have a non-unique name
```

More than half the counties cannot be identified by name alone.

**County is the only affected layer**

| Layer | Names shared by more than one code |
|---|---|
| country | 0 of 243 |
| state | 0 of 56 |
| district | 0 of 441 |
| **county** | **424 of 1,976** |

District names are `PA-06`, `MO-01` — the state is baked in, so they are unique by construction.
Country and state names are inherently unique.

**Why it matters**

A Power BI slicer on county name shows "Washington County" thirty times with nothing to
distinguish them; a user selecting one cannot tell which state they picked. Worse, grouping by
name rather than code silently merges thirty unrelated counties into a single row and adds their
amounts together.

Codes are unique and joins are safe — this is purely about what a human sees and selects.

**Confirmed fix**

Reuse the `display_name` column introduced for Gaps 7, 10 and 16:

```
code    name                display_name
42125   Washington County   Washington County, Pennsylvania
01129   Washington County   Washington County, Alabama
36117   Washington County   Washington County, New York
```

Gap 24 makes this trivial — once county and district both carry `state_name`, the display name
is `name + ", " + state_name`, with nothing extra to look up.

Applied to county only. Extending it to all four layers for symmetry would yield
`"California, California"` at state level. The Gap 23 sentinel rows have no state, so their
display name is simply `"Unattributed"` — no comma, no dangling state.

**Alternatives considered**

- *Hierarchy only* — build State → County in Power BI and let the parent supply context.
  Requires no data change and is how Power BI is designed to work. Rejected as the sole measure
  because it protects only reports that use the hierarchy: a flat slicer, a chart axis without
  state, a SQL user, or a CSV export all lose the context. The existing Streamlit per-capita
  county choropleth is a concrete case — map tooltips do not inherit hierarchy context.
  **The hierarchy should still be built**; `display_name` is the backstop, not a replacement.
- *Show the code* (`Washington County (42125)`) — unique, but identifies without informing.
  Strictly worse than the state suffix for the same effort.
- *Overwrite `name` directly* — loses the tie back to USASpending. Rejected for the same reason
  as renaming the catch-all subfunctions in Gap 7.

The deciding factor is that `display_name` already exists for three earlier gaps, so county
disambiguation adds a case rather than a column. Had it not existed, the hierarchy-only approach
would have been defensible.

### Gap 26 — `geo_layer` is a constant column · `CONFIRMED`

```
geography_country     ['country']     14,977 rows
geography_state       ['state']        3,876 rows
geography_county      ['county']     219,771 rows
geography_district    ['district']    30,056 rows
```

One value per file, repeated 268,680 times in total. Because the four layers become four
separate fact tables (see the model-shape section), the table's identity already carries the
layer.

**Confirmed fix:** drop it during cleaning. Same as Gaps 12 and 15.

---

### Gap 29 — `agency_type` is also a constant column · `CONFIRMED`

```
geo_state_awarding    ['awarding']    130,823 rows
geo_state_funding     ['funding']     119,661 rows
geo_county_awarding   ['awarding']  2,316,234 rows
geo_county_funding    ['funding']   1,616,896 rows
```

**Initially assigned the opposite fix.** The first assessment was to *keep* this column as a
`flow_type` discriminator so the 8 agency files could collapse into fewer fact tables. Testing
whether awarding and funding can share a table showed they cannot:

```
FY2023 Q4, state layer
  true total (basic)   $1,266.7B
  awarding             $1,266.5B
  funding              $1,266.4B
  stacked SUM          $2,532.9B    <- 2.0x overcount
```

Awarding and funding are the **same money attributed two ways** — awarding is the agency that
signed the contract, funding is the agency whose budget paid. GSA signs a $1M contract using
Education's money and it appears in both files: one contract, two labels. Neither file is a
subset of the other; each is the complete total, sliced differently.

Confirmed by geography: **56 of 57 states have awarding == funding within $0.1B**, and both match
the independently-collected basic file. The two differ only in *agency* attribution, never in
geographic total.

So the 8 agency files become 8 fact tables, not 4, and the column has nothing left to
discriminate.

**Confirmed fix:** drop it during cleaning, same as Gap 26.

**Resulting fact tables — 12 for geography**

```
BASIC (4)                        BY AGENCY (8)
fact_geo_country_quarterly       fact_geo_country_awarding_quarterly
fact_geo_state_quarterly         fact_geo_country_funding_quarterly
fact_geo_county_quarterly        fact_geo_state_awarding_quarterly
fact_geo_district_quarterly      fact_geo_state_funding_quarterly
                                 fact_geo_county_awarding_quarterly
                                 fact_geo_county_funding_quarterly
                                 fact_geo_district_awarding_quarterly
                                 fact_geo_district_funding_quarterly
```

All share `dim_geography`, `dim_date` and `dim_agency`. Twelve tables is more than a
discriminated design, but it makes both double-counting errors — 3.4x across layers, 2.0x across
flows — impossible to write rather than merely discouraged.

Cost: comparing awarding against funding needs two measures rather than a slicer. Routine in
Power BI since both join the same dimensions.

**Note for report design:** since awarding and funding are identical at geography level, a report
that never breaks down by agency should use the **basic** files — 3,876 state rows instead of
130,823 + 119,661, for the same answer.

---

### Gap 30 — Geography covers only half of federal spending · `CONFIRMED`

**Problem**

The hierarchical and geography datasets cannot be reconciled with each other:

```
FY2023 total federal spending
  hierarchical (by agency)          $9,332.0B
  geography, state, all quarters    $4,710.6B    = 50%
  geography, country                $4,817.5B    = 52%
```

Geography captures only spending with a **place of performance**. Per agency the gap varies
enormously — only 28 of 81 agencies agree within 5%, and 18 agencies in the hierarchical data
appear nowhere in geography at all.

Any Power BI page mixing a hierarchical measure with a geography measure will show a ~50%
discrepancy that looks like a data error but is structural.

**The shortfall is explainable, not random**

Geographic coverage (geography ÷ hierarchical, FY2023) sorts agencies into three groups:

| Coverage | Agencies | Why |
|---|---|---|
| **High >80%** | National Science Foundation 92.7%, Social Security 92.6%, Pension Benefit Guaranty 87.6%, HUD 86.8%, Railroad Retirement 83.1% | benefits and grants — money reaches identifiable recipients in identifiable places |
| **Mid 30–80%** | Transportation 79.5%, Veterans Affairs 79.2%, FCC 73.1%, HHS 73.0%, Energy 71.8%, Agriculture 68.7% | mixed grants and operations |
| **Low <30%** | Justice 27.4%, SEC 24.3%, Corps of Engineers 23.1%, Labor 19.9%, GSA 16.2%, State 12.5%, USAID 9.3%, DFC 4.3% | operations, regulation, or overseas |

**And the country layer recovers the international agencies:**

```
                                  state%   country%   gain
Agency for International Dev.        9%       99%     +90
Intl. Development Finance Corp       4%       79%     +75
Department of State                 13%       46%     +33

Department of Education             34%       34%       0   <- domestic, no gain
Corps of Engineers                  23%       23%       0
Department of Energy                72%       72%       0
```

USAID is not 91% missing — 99% of it sits at country level, because the money went overseas.

So the 50% gap decomposes into three causes: overseas spending (recoverable via the country
layer), operational spending (genuinely has no place of performance), and transfers and interest
(Treasury at 1% — structurally unlocatable).

**Confirmed fix**

1. **Store the coverage ratio as a derived attribute on `dim_agency`:**

```sql
geo_coverage_state_pct    DECIMAL(5,1)   -- geography state / hierarchical, latest FY
geo_coverage_country_pct  DECIMAL(5,1)
```

It tells a Power BI user whether a geographic view of a given agency is representative. Without
it, someone charts USAID by state, sees 9%, and concludes the data is broken.

2. **Never place hierarchical and geography measures on the same visual.** They measure different
universes. Recorded in `meta_table_semantics` alongside the cumulative-versus-per-quarter flag.

3. **Rule of thumb for report design:**

```
domestic benefit/grant agency  ->  state or county layer is near-complete
international agency           ->  use the country layer
operations-heavy agency        ->  geography covers a minority; use hierarchical for totals
```

This is a property of the source data, not a defect. The value of recording it is that the
shortfall becomes explainable per agency rather than looking like a collection failure.

### Gap 27 — Population is a frozen 2020 snapshot, stored 67x over · `CONFIRMED`

**Problem — two defects in one column**

*Duplication.* Population is repeated on every fact row despite describing a place, not a
transaction:

```
country     14,909 fact rows carry population   ->    243 distinct geographies
state        3,808                              ->     56
county     219,771                              ->  3,242
district    29,988                              ->    441
-----------------------------------------------------------
TOTAL     268,476 stored values                 ->  3,982 actual facts   (67x)
```

*Frozen value.* Zero geographies have more than one distinct population across 68 quarters — but
that is an artifact of the source, not a property of population. California reads **39,538,223 in
every year from 2008 to 2024**, which is the 2020 Census figure. California's actual 2008
population was about 36.6 million.

```
        CA           FL           NY           TX
2008    39,538,223   21,538,187   20,201,249   29,145,505
2013    39,538,223   21,538,187   20,201,249   29,145,505
2024    39,538,223   21,538,187   20,201,249   29,145,505
```

Per-capita figures are therefore wrong for every year except around 2020, and the error grows
with distance from it — systematically understating growing states in early years and overstating
shrinking ones. A 17-year per-capita trend line would partly be measuring census drift rather
than real change. The Streamlit per-capita county choropleth is affected.

**Confirmed fix — move it, and collect real annual values for two layers**

Move population out of the facts onto `dim_geography`, one row per geography:

```sql
dim_geography (
  ...
  population        INT NULL,
  population_year   SMALLINT NULL   -- makes the basis visible in the schema
)
```

3,982 values instead of 268,476, and the facts lose the column.

**Decision: keep the 2020 snapshot; do not collect annual population.**

| Layer | Action |
|---|---|
| **state** | keep the 2020 Census figure, labelled via `population_year` |
| **county** | keep the 2020 Census figure, labelled |
| **district** | keep the current-boundary figure, labelled |
| **country** | **drop population entirely** — see Gap 28 |

Sourcing annual Census PEP estimates was considered and rejected. It would have given accurate
per-capita figures for every year, but at real cost: a new collection job spanning three
incompatible API vintage series (2000s, 2010s, 2020s) with different endpoints and variable
names, a free Census API key, and ~56,000 values across state and county.

More consequentially, annual population would stop being a dimension attribute. Seventeen values
per geography cannot sit in a single `dim_geography` column, so it would become its own periodic
snapshot fact:

```sql
fact_geo_population (fy, geo_key, population)   -- not built
```

That adds a table and a join to every per-capita measure, for a metric that is not central to
the analysis.

**Accepted limitation.** Per-capita figures divide by 2020 population regardless of year, so they
are understated for growing geographies in early years and overstated for shrinking ones —
roughly 8% for California in FY2008. The error is systematic and grows with distance from 2020,
so a 17-year per-capita trend line partly measures census drift rather than real change.

`population_year` makes this visible in the schema rather than buried in documentation, and
per-capita measures should be labelled explicitly, e.g. *"Spending per capita (2020 population)"*.
If per-capita accuracy later becomes important, the annual collection can be added — the change
is additive, replacing the dimension column with `fact_geo_population`.

**Why district would need no collection either way**

Congressional boundaries were redrawn in 2012 and 2022, so the obvious approach is population per
redistricting era. Testing showed the data has already removed the eras — district counts never
change:

```
                2008  2012  2016  2020  2023  2024
Pennsylvania      17    17    17    17    17    17
Texas             38    38    38    38    38    38
California        52    52    52    52    52    52
```

Those are the post-2020 apportionment figures. Real history: Pennsylvania had 19 seats
(2003–2012), then 18, now 17; Texas 32, then 36, now 38. **USASpending has retroactively re-mapped
all historical spending onto current district boundaries.**

So per-era population would *mismatch* the data — pairing 2008-era populations with spending
allocated to 2023-era boundaries. The current-boundary figure is the correct denominator, and
districts become the easiest layer rather than the hardest.

**Caveat to record:** the retroactive mapping is USASpending's approximation, not a fact.
"$4.78B went to MO-01 in FY2010" means "spending in the area now called MO-01" — nobody used that
name in 2010 and the boundary differed. District-level historical trends carry that assumption.

**No collection job outstanding.** The 2020 snapshot already present in the source data is what
ships; the only work is moving it onto `dim_geography` and adding `population_year`.

---

### Gap 28 — 37 countries have no population, and none is needed · `CONFIRMED`

**Problem**

```
country     37 of   243 geographies    1,322 rows    $11.4B
state        0 of    56                    0
county       1 of 3,242                   68   <- the Gap 23 sentinel
district     0 of   441                    0
```

The countries fall into three groups, all legitimate: uninhabited (Antarctica, Diego Garcia, US
Minor Outlying Islands), politically contested with no agreed figure (Taiwan, Kosovo, Gaza Strip,
West Bank), and territories without a separate census.

**Confirmed fix — drop population from the country layer entirely**

Per-capita is not a meaningful measure for foreign countries:

```
                US spending    population    per capita
United States   $4,723B        333.3M        $14,172
Japan           $7.6B          125.1M        $60
Germany         $5.4B           83.8M        $64
United Kingdom  $2.9B           67.0M        $44
```

"$60 per Japanese person" measures nothing. Japan funds its own services; US spending there is
largely bases and contracts, not services to residents. The ratio is meaningful only for the USA,
where US federal spending *is* the relevant spending for residents.

The right question at country level is the absolute amount — "how much did the US spend in
Ukraine" — not a rate.

Dropping the column disposes of the 37 missing values entirely: there is nothing to source, and
Census does not publish foreign population anyway (that would need World Bank or UN).

Narrow exception noted but not acted on: development economists do use *aid* per capita as a
standard metric. Too narrow to justify sourcing population for 243 countries.

**For the layers that keep it, `population` stays NULL rather than 0.**

```
population = 0     ->  divide by zero, or a nonsense infinite value
population = NULL  ->  the measure returns blank, which is the truth
```

Power BI's `DIVIDE(spending, population)` returns BLANK on a null denominator, so charts skip
those rows rather than showing a spike. Zero would break the visual or crash a SQL query. This
also handles the Gap 23 sentinel automatically — "Unattributed" has no population by definition,
with no special case required.

---

## Gaps identified but not yet discussed

Listed for tracking only — no fix agreed, nothing to implement.

**`budget_functions_quarterly_all.csv` + `budget_subfunctions_quarterly_all.csv`** — all gaps
reviewed and confirmed (Gaps 1–10). No open items.

**Verified clean — no gap, recorded as checked rather than assumed**

- Text quality: no leading/trailing whitespace, no double spaces, no non-ASCII. Max name length
  52 (function) and 64 (subfunction), so `VARCHAR(80)`/`VARCHAR(100)` are safe.
- ID format: every ID exactly 3 digits, numeric, consistently zero-padded.
- No exact duplicate rows and no duplicates on the grain.
- Names match between fact data and the mapping file — zero mismatches.
- Hierarchy integrity in `budget_subfunctions_quarterly_all.csv`: zero subfunctions sitting under
  more than one function, zero parentage mismatches against the reference mapping, zero IDs
  carrying more than one name at either level.
- 2 function and 4 subfunction names contain commas. Not a defect, but `LOAD DATA INFILE` needs
  proper quote handling or those rows will split into the wrong columns.

**Geography — audit complete.** Gaps 23–30 all confirmed.

**No collection jobs outstanding.** Gap 27 was resolved by keeping the 2020 Census snapshot
rather than sourcing annual estimates — see that gap for the trade-off and the accepted
limitation.

Carry-overs: Gap 3 (negatives everywhere — 123,834 in county awarding, 5.3%), Gap 4 (`ds`),
Gap 7 (surrogate keys; code formats differ per layer). **Gap 5 does not apply** — geography is
per-quarter, not cumulative.

Verified clean: grain unique in all 12 files, code → name 1:1 in every layer, all amounts exactly
2dp, and county FIPS 3,933,130 of 3,933,130 five-digit across both agency files.

**The county FIPS zero-padding defect is resolved at source** — `collect_geography.py` forces
string dtype on write and read, and `--consolidate` refuses to write if any code is not 5 digits.

**Zero-padding — three confirmed instances, fix as one sweep**

| Location | Wrong | Right | Rows |
|---|---|---|---|
| awards + recipients (Gap 19) | `50` | `050` | 1,184,676 |
| county geography | `1001` | `01001` | 12,980 |
| `federal_account_code` (Gap 14) | `100` | `0100` | — |

Same root cause: `zfill` applied inconsistently across the cleaning notebook. Fix as a single
audit over all 22 cleaned files, and add a post-cleaning assertion that every ID column matches
its expected width.
