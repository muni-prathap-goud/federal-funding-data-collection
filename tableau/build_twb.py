"""Build tableau/federal_spending.twb from the CSV files in dashboard_data/.

Tableau Public needs extracts; on first open choose "Regenerate the extract" for each
data source and save it in My Tableau Repository/Datasources (the path this file uses).

Run:  python tableau/build_twb.py
"""
from pathlib import Path
from xml.sax.saxutils import quoteattr, escape
import csv
import itertools
import uuid

ROOT = Path(__file__).resolve().parent.parent
DATA = Path.home() / "fedflow_tableau_data"  # daily copy of main's dashboard_data (sync_data.sh)
OUT = ROOT / "tableau" / "federal_spending.twb"
EXTRACTS = Path.home() / "Documents" / "My Tableau Repository" / "Datasources"
BUILD = "2026.3.2 (20263.26.1120.1648)"

BLUE, LIGHT, DARK, ORANGE, GREY = "#1f5fd1", "#9db8ea", "#333333", "#e07b24", "#9a9a9a"
_n = itertools.count()


def q(s):          # attribute value
    return quoteattr(s)


def lit(s):        # Tableau string literal inside an attribute-escaped formula
    return '"' + s + '"'


def sid_tag():
    return "<simple-id uuid='{%s}' />" % str(uuid.uuid5(uuid.NAMESPACE_URL, "fedflow" + str(next(_n)))).upper()


BOOL = {"in_force", "one_off", "beat_baseline", "inside_50", "inside_80", "inside_95", "within_5mn"}
DATE = {"period_end", "target_period", "data_through"}


def dtype(c):
    if c in BOOL: return "boolean"
    if c in DATE: return "date"
    if c == "horizon": return "integer"
    if c.endswith(("_bn", "_mn", "_pct")): return "real"
    return "string"


SOURCES = {"actuals": "actuals.csv", "forecasts": "forecasts.csv", "live_scores": "live_scores.csv",
           "history": "forecast_history.csv", "by_period": "replay_by_period.csv",
           "recon": "reconciliation.csv", "medicaid": "medicaid_check.csv"}


def ds(sid):
    return f"federated.{sid}"


# ---- number/text helpers for formulas --------------------------------------------------
def n1(x):
    """formula text: x rounded to 1 decimal as a string, e.g. 551.8 (x may be negative)"""
    return (f'(IF {x} < 0 THEN "-" ELSE "" END + STR(INT(ROUND(ABS({x}),1))) + "." + '
            f'STR(INT(ROUND(ABS({x})*10,0)) % 10))')


def month_label(d):
    return f'(DATENAME("month",{d}) + " " + STR(YEAR({d})))'


SERIES_MATCH = "[series_id] = [Parameters].[Series]"
M = SERIES_MATCH + " AND "
V6 = '[model]="ensemble_v6"'
V6S = M + V6
LATEST_SCORED = "{FIXED : MAX(IF [model]=\"ensemble_v6\" THEN [target_period] END)}"
LATEST_CUT = "{FIXED : MAX([data_through])}"
INFORCE = M + '[in_force] AND ([model]="ensemble" OR [model]="ensemble_v6")'

# calculated fields: source -> [(name, caption, formula, datatype, role)]
CALCS = {
    "history": [
        ("match", "Series match", SERIES_MATCH, "boolean", "dimension"),
        ("h_actual", "Actual", f"AVG(IF {INFORCE} THEN [actual_bn] END)", "real", "measure"),
        ("h_fc", "Forecast (version in force)", f"AVG(IF {INFORCE} THEN [forecast_bn] END)", "real", "measure"),
        ("h_base", "Baseline: same month last year", f'AVG(IF {M}[model]="seasonal_naive" THEN [forecast_bn] END)', "real", "measure"),
        ("h_miss", "Miss %", f"AVG(IF {INFORCE} THEN [miss_pct] END)", "real", "measure"),
        ("v_miss", "Avg miss %", f"AVG(IF {M}NOT [one_off] THEN [miss_pct] END)", "real", "measure"),
    ],
    "forecasts": [
        ("match", "Series match", SERIES_MATCH, "boolean", "dimension"),
        ("f_mean", "Forecast", f"AVG(IF {V6S} AND [data_through]={LATEST_CUT} THEN [mean_bn] END)", "real", "measure"),
        ("f_hi", "80% range, high", f"AVG(IF {V6S} AND [data_through]={LATEST_CUT} THEN [hi_80_bn] END)", "real", "measure"),
        ("f_lo", "80% range, low", f"AVG(IF {V6S} AND [data_through]={LATEST_CUT} THEN [lo_80_bn] END)", "real", "measure"),
    ],
    "live_scores": [
        ("match", "Series match", SERIES_MATCH, "boolean", "dimension"),
        ("k_fc", "v6 forecast $B", f"AVG(IF {V6S} AND [target_period]={LATEST_SCORED} THEN [forecast_bn] END)", "real", "measure"),
        ("k_act", "Actual $B", f"AVG(IF {V6S} AND [target_period]={LATEST_SCORED} THEN [actual_bn] END)", "real", "measure"),
        ("k_miss", "Miss %", f"AVG(IF {V6S} AND [target_period]={LATEST_SCORED} THEN [miss_pct] END)", "real", "measure"),
        ("k_month", "Latest month", f"MIN(IF {V6S} AND [target_period]={LATEST_SCORED} THEN {month_label('[target_period]')} END)", "string", "measure"),
        ("s_miss", "Median miss %", "MEDIAN([miss_pct])", "real", "measure"),
        ("s_beat", "Beat baseline %", "AVG(IF [beat_baseline] THEN 100 ELSE 0 END)", "real", "measure"),
        ("s_in80", "Inside 80% range %", "AVG(IF [inside_80] THEN 100 ELSE 0 END)", "real", "measure"),
    ],
    "recon": [
        ("r_ok", "Months reconciled",
         'STR(SUM(IF [within_5mn] THEN 1 ELSE 0 END)) + " of " + STR(COUNT([period_end]))', "string", "measure"),
        ("r_max", "Largest gap $M", "ROUND(MAX(ABS([gap_mn])), 1)", "real", "measure"),
        ("r_gap", "Gap $M", "ROUND(SUM([gap_mn]), 1)", "real", "measure"),
    ],
}
# commentary text (built on the live data source; "next" uses the forecasts source)
k_fc, k_act, k_miss = ("AVG(IF %s AND [target_period]=%s THEN [%s] END)" % (V6S, LATEST_SCORED, c)
                       for c in ("forecast_bn", "actual_bn", "miss_pct"))
in50 = f"MIN(IF {V6S} AND [target_period]={LATEST_SCORED} THEN INT([inside_50]) END)"
in80 = f"MIN(IF {V6S} AND [target_period]={LATEST_SCORED} THEN INT([inside_80]) END)"
CALCS["live_scores"].append(("c_result", "Commentary result",
    f'MIN(IF {V6S} AND [target_period]={LATEST_SCORED} THEN {month_label("[target_period]")} END) + ": actual $" + {n1(k_act)} + "B vs v6 forecast $" + '
    f'{n1(k_fc)} + "B, a " + {n1(k_miss)} + "% miss (forecast " + IIF({k_fc} > {k_act}, "above", "below") + '
    f'" actual), " + IIF({in50}=1, "inside the 50% range.", IIF({in80}=1, "inside the 80% range.", "outside the 80% range."))',
    "string", "measure"))
nxt = f"{{FIXED : MIN(IF {V6} AND [data_through]={LATEST_CUT} THEN [target_period] END)}}"
f_of = lambda c: f"AVG(IF {V6S} AND [data_through]={LATEST_CUT} AND [target_period]={nxt} THEN [{c}] END)"
CALCS["forecasts"].append(("c_next", "Commentary next",
    f'"Next: " + MIN(IF {V6S} AND [data_through]={LATEST_CUT} AND [target_period]={nxt} THEN {month_label("[target_period]")} END) + '
    f'" forecast $" + {n1(f_of("mean_bn"))} + "B (80% range $" + {n1(f_of("lo_80_bn"))} + "B to $" + {n1(f_of("hi_80_bn"))} + '
    f'"B). Treasury publishes it around the 8th business day of the following month."', "string", "measure"))

CALC = {(s, n): (cap, f, dt, role) for s, lst in CALCS.items() for n, cap, f, dt, role in lst}
COLS = {s: next(csv.reader(open(DATA / f))) for s, f in SOURCES.items()}


def calc_xml(sid, n, indent="    "):
    cap, f, dt, role = CALC[(sid, n)]
    typ = "quantitative" if dt == "real" else "nominal"
    fmt = " default-format='n#,##0.0'" if dt == "real" else ""
    return (f"{indent}<column caption={q(cap)} datatype='{dt}'{fmt} name='[{n}]' role='{role}' type='{typ}'>"
            f"<calculation class='tableau' formula={q(f)} /></column>")


# ---- series parameter ------------------------------------------------------------------
def series_members():
    rows = list(csv.DictReader(open(DATA / "actuals.csv")))
    seen, out = set(), []
    for r in rows:
        if r["series_id"] in seen: continue
        seen.add(r["series_id"]); out.append((r["series_id"], r["series_name"], r["level"]))
    names = [o[1] for o in out]
    order = {"total": 0, "agency": 1, "function": 2}
    out.sort(key=lambda o: (order.get(o[2], 3), o[1]))
    return [(i, n + (" (function)" if names.count(n) > 1 and lv == "function" else "")) for i, n, lv in out]


def parameters_ds():
    mem = "\n".join(f"        <member alias={q(a)} value={q(lit(v))} />" for v, a in series_members())
    return f"""    <datasource hasconnection='false' inline='true' name='Parameters' version='18.1'>
      <aliases enabled='yes' />
      <column alias='Total net outlays' caption='Series' datatype='string' name='[Series]' param-domain-type='list' role='measure' type='nominal' value={q(lit('mts.total'))}>
        <calculation class='tableau' formula={q(lit('mts.total'))} />
        <aliases>
{chr(10).join(f"          <alias key={q(lit(v))} value={q(a)} />" for v, a in series_members())}
        </aliases>
        <members>
{mem}
        </members>
      </column>
    </datasource>"""


# ---- data sources ----------------------------------------------------------------------
def color_style(sid):
    """palette for Measure Names in this data source"""
    maps = {
        "history": [("h_actual", DARK), ("h_fc", BLUE), ("h_base", ORANGE)],
        "forecasts": [("f_mean", BLUE), ("f_hi", LIGHT), ("f_lo", LIGHT)],
    }.get(sid)
    if not maps:
        return ""
    m = "\n".join(f"            <map to='{c}'><bucket>&quot;[{ds(sid)}].[usr:{n}:qk]&quot;</bucket></map>" for n, c in maps)
    return f"""    <style>
      <style-rule element='mark'>
        <encoding attr='color' field='[:Measure Names]' type='palette'>
{m}
        </encoding>
      </style-rule>
    </style>"""


def datasource(sid, fname):
    cols = COLS[sid]
    colxml = "\n".join(f"            <column datatype='{dtype(c)}' name={q(c)} ordinal='{i}' />" for i, c in enumerate(cols))
    calcs = "\n".join(calc_xml(sid, n) for (s, n) in CALC if s == sid)
    conn = f"textscan.{sid}"
    oid = fname.replace(".", "_") + "_" + (sid.upper().replace("_", "") + "0" * 32)[:32]
    rel = lambda ind: (f"{ind}<relation connection='{conn}' name={q(fname)} table='[{fname.replace('.', '#')}]' type='table'>\n"
                       f"{ind}  <columns character-set='UTF-8' header='yes' locale='en_US' separator=','>\n{colxml}\n"
                       f"{ind}  </columns>\n{ind}</relation>")
    return f"""    <datasource caption={q(fname.replace('.csv', ''))} inline='true' name='{ds(sid)}' version='18.1'>
      <connection class='federated'>
        <named-connections>
          <named-connection caption={q(fname)} name='{conn}'>
            <connection class='textscan' directory={q(str(DATA))} filename={q(fname)} password='' server='' />
          </named-connection>
        </named-connections>
{rel('        ')}
      </connection>
      <aliases enabled='yes' />
{calcs}
      <extract count='-1' enabled='true' object-id='' units='records' user-specific='false'>
        <connection access_mode='readonly' author-locale='en_US' class='hyper' dbname={q(str(EXTRACTS / (sid + '.hyper')))} default-settings='hyper' schema='Extract' sslmode='' tablename='Extract' username='tableau_internal_user'>
          <relation name='Extract' table='[Extract].[Extract]' type='table' />
        </connection>
      </extract>
      <layout dim-ordering='alphabetic' measure-ordering='alphabetic' show-structure='true' />
{color_style(sid)}
      <object-graph>
        <objects>
          <object caption={q(fname)} id='{oid}'>
            <properties context=''>
{rel('              ')}
            </properties>
            <properties context='extract'>
              <relation name='Extract' table='[Extract].[Extract]' type='table' />
            </properties>
          </object>
        </objects>
      </object-graph>
    </datasource>"""


# ---- worksheets --------------------------------------------------------------------------
def raw_col(sid, c):
    dt = dtype(c)
    role = "measure" if dt in ("real", "integer") else "dimension"
    typ = "quantitative" if role == "measure" else ("ordinal" if dt == "date" else "nominal")
    return f"          <column datatype='{dt}' name='[{c}]' role='{role}' type='{typ}' />"


INST = {  # instance prefix -> (derivation, type)
    "none": ("None", "nominal"), "tmn": ("Month-Trunc", "quantitative"), "usr": ("User", "quantitative"),
    "avg": ("Avg", "quantitative"), "sum": ("Sum", "quantitative"),
}


def worksheet(name, sid, rows="", cols="", mark="Automatic", insts=(), filters=(), measure_names=None,
              color=None, text=None, label=None, mark_color=None, series=True, title=None, size=None, font=None):
    """insts: list of (prefix, field, kind) kind: 'raw' or 'calc'; filters: list of xml strings"""
    d = ds(sid)
    deps, seen = [], set()
    for pre, f, kind in insts:
        if f not in seen:
            seen.add(f)
            deps.append(calc_xml(sid, f, "          ") if kind == "calc" else raw_col(sid, f))
        der, typ = INST[pre]
        if pre == "usr" and CALC.get((sid, f), (0, 0, "real"))[2] == "string":
            typ = "nominal"
        if pre == "none" and dtype(f) == "date":
            typ = "ordinal"
        suffix = "qk" if typ == "quantitative" else ("ok" if typ == "ordinal" else "nk")
        deps.append(f"          <column-instance column='[{f}]' derivation='{der}' name='[{pre}:{f}:{suffix}]' pivot='key' type='{typ}' />")
    flt, slices = list(filters), []
    if measure_names:
        mem = "\n".join(f"            <groupfilter function='member' level='[:Measure Names]' member='&quot;[{d}].[usr:{m}:qk]&quot;' />" for m in measure_names)
        flt.append(f"        <filter class='categorical' column='[{d}].[:Measure Names]'>\n"
                   f"          <groupfilter function='union' user:op='manual'>\n{mem}\n          </groupfilter>\n        </filter>")
        slices.append(f"[{d}].[:Measure Names]")
    for f in filters:
        col = f.split("column='", 1)[1].split("'", 1)[0]
        slices.append(col)
    slices_xml = ("          <slices>\n" + "\n".join(f'            <column>{s}</column>' for s in slices)
                  + "\n          </slices>\n") if slices else ""
    params = ""
    pdeps = ""
    if series:
        params = "            <datasource name='Parameters' />\n"
        pdeps = ("        <datasource-dependencies datasource='Parameters'>\n"
                 f"          <column caption='Series' datatype='string' name='[Series]' param-domain-type='list' role='measure' type='nominal' value={q(lit('mts.total'))}>"
                 f"<calculation class='tableau' formula={q(lit('mts.total'))} /></column>\n"
                 "        </datasource-dependencies>\n")
    enc = []
    if color: enc.append(f"<color column='{color}' />")
    if text: enc.append(f"<text column='{text}' />")
    if label: enc.append(f"<text column='{label}' />")
    if size: enc.append(f"<size column='{size}' />")
    encs = f"<encodings>{''.join(enc)}</encodings>" if enc else ""
    tstyle = (f"<style><style-rule element='cell'><format attr='font-size' value='{font}' />"
              f"<format attr='text-align' value='left' /></style-rule></style>") if font else "<style />"
    pstyle = ""
    if mark_color or label:
        fm = []
        if mark_color: fm.append(f"<format attr='mark-color' value='{mark_color}' />")
        if label: fm.append("<format attr='mark-labels-show' value='true' />")
        pstyle = f"<style><style-rule element='mark'>{''.join(fm)}</style-rule></style>"
    ttl = ""
    if title:
        ttl = (f"      <layout-options>\n        <title>\n          <formatted-text>\n"
               f"            <run fontsize='13'>{escape(title)}</run>\n          </formatted-text>\n        </title>\n      </layout-options>\n")
    return f"""    <worksheet name={q(name)}>
{ttl}      <table>
        <view>
          <datasources>
            <datasource caption={q(SOURCES[sid].replace('.csv', ''))} name='{d}' />
{params}          </datasources>
          <datasource-dependencies datasource='{d}'>
{chr(10).join(deps)}
          </datasource-dependencies>
{pdeps}{chr(10).join(flt)}
{slices_xml}          <aggregation value='true' />
        </view>
        {tstyle}
        <panes>
          <pane selection-relaxation-option='selection-relaxation-allow'>
            <view><breakdown value='auto' /></view>
            <mark class='{mark}' />
            {encs}
            {pstyle}
          </pane>
        </panes>
        <rows>{rows}</rows>
        <cols>{cols}</cols>
      </table>
      {sid_tag()}
    </worksheet>"""


def F(sid, pre, f, kind="raw"):
    der, typ = INST[pre]
    if pre == "usr" and CALC.get((sid, f), (0, 0, "real"))[2] == "string":
        typ = "nominal"
    suffix = "qk" if typ == "quantitative" else ("ok" if typ == "ordinal" else "nk")
    return f"[{ds(sid)}].[{pre}:{f}:{suffix}]"


def cat_filter(sid, field, members, dt="string"):
    d = ds(sid)
    lvl = f"[none:{field}:nk]"
    mem = (lambda m: m) if dt == "boolean" else (lambda m: f"&quot;{escape(m)}&quot;")
    if len(members) == 1:
        inner = f"          <groupfilter function='member' level='{lvl}' member='{mem(members[0])}' user:ui-domain='database' user:ui-enumeration='inclusive' user:ui-marker='enumerate' />"
    else:
        inner = ("          <groupfilter function='union' user:ui-domain='database' user:ui-enumeration='inclusive' user:ui-marker='enumerate'>\n"
                 + "\n".join(f"            <groupfilter function='member' level='{lvl}' member='{mem(m)}' />" for m in members)
                 + "\n          </groupfilter>")
    return f"        <filter class='categorical' column='[{d}].{lvl}'>\n{inner}\n        </filter>"


def sheets():
    H, Fc, L, R, M, P = "history", "forecasts", "live_scores", "recon", "medicaid", "by_period"
    out = []
    out.append(("Forecast vs actual", worksheet(
        "Forecast vs actual", H, rows=f"[{ds(H)}].[Multiple Values]", cols=F(H, "tmn", "target_period"), mark="Line",
        insts=[("tmn", "target_period", "raw"), ("usr", "h_actual", "calc"), ("usr", "h_fc", "calc"), ("usr", "h_base", "calc")],
        measure_names=["h_actual", "h_fc", "h_base"], color=f"[{ds(H)}].[:Measure Names]",
        title="Forecast vs actual, one month ahead, $B. Black: actual. Blue: forecast. Orange: same month last year")))
    out.append(("Miss by month", worksheet(
        "Miss by month", H, rows=F(H, "usr", "h_miss"), cols=F(H, "tmn", "target_period"), mark="Bar",
        insts=[("tmn", "target_period", "raw"), ("usr", "h_miss", "calc")], mark_color=BLUE,
        title="Forecast miss each month, % of actual")))
    out.append(("Next 12 months", worksheet(
        "Next 12 months", Fc, rows=f"[{ds(Fc)}].[Multiple Values]", cols=F(Fc, "tmn", "target_period"), mark="Line",
        insts=[("tmn", "target_period", "raw"), ("usr", "f_mean", "calc"), ("usr", "f_hi", "calc"), ("usr", "f_lo", "calc")],
        measure_names=["f_mean", "f_hi", "f_lo"], color=f"[{ds(Fc)}].[:Measure Names]",
        title="What v6 expects next, $B. Dark line: forecast. Light lines: 80% range")))
    for n, sheet, cap in (("k_fc", "KPI forecast", "v6 forecast, $B"), ("k_act", "KPI actual", "Actual, $B"), ("k_miss", "KPI miss", "Miss %")):
        out.append((sheet, worksheet(sheet, L, mark="Text", insts=[("usr", n, "calc")], text=F(L, "usr", n), title=cap, font=24)))
    out.append(("Commentary result", worksheet("Commentary result", L, mark="Text", insts=[("usr", "c_result", "calc")],
                                               text=F(L, "usr", "c_result"), title="Latest month", font=11)))
    out.append(("Commentary next", worksheet("Commentary next", Fc, mark="Text", insts=[("usr", "c_next", "calc")],
                                             text=F(Fc, "usr", "c_next"), title="Next", font=11)))
    # page 2
    out.append(("Reconciliation gap", worksheet(
        "Reconciliation gap", R, rows=F(R, "usr", "r_gap"), cols=F(R, "tmn", "period_end"), mark="Line", series=False,
        insts=[("tmn", "period_end", "raw"), ("usr", "r_gap", "calc")], mark_color=BLUE,
        title="Outlays by agency minus outlays by function, $M (run stops beyond ±5)")))
    out.append(("Months reconciled", worksheet("Months reconciled", R, mark="Text", series=False,
                                               insts=[("usr", "r_ok", "calc")], text=F(R, "usr", "r_ok"), title="Months reconciled", font=24)))
    out.append(("Largest gap", worksheet("Largest gap", R, mark="Text", series=False,
                                         insts=[("usr", "r_max", "calc")], text=F(R, "usr", "r_max"), title="Largest gap, $M", font=24)))
    out.append(("Medicaid codes", worksheet(
        "Medicaid codes", M, rows=f"({F(M, 'none', 'fiscal_year')} / {F(M, 'none', 'codes')})", cols=F(M, "sum", "assistance_bn"),
        mark="Bar", series=False, insts=[("none", "fiscal_year", "raw"), ("none", "codes", "raw"), ("sum", "assistance_bn", "raw")],
        color=F(M, "none", "codes"), label=F(M, "sum", "assistance_bn"),
        title="$650B looked missing until both award-code sets were queried ($B, first three quarters)")))
    # page 3
    out.append(("Scorecard", worksheet(
        "Scorecard", L, rows=F(L, "none", "model_name"), cols=f"[{ds(L)}].[:Measure Names]", mark="Text", series=False,
        insts=[("none", "model_name", "raw"), ("usr", "s_miss", "calc"), ("usr", "s_beat", "calc"), ("usr", "s_in80", "calc")],
        measure_names=["s_miss", "s_beat", "s_in80"], text=f"[{ds(L)}].[Multiple Values]",
        title="Live scorecard, all 50 monthly series, latest scored month")))
    out.append(("Versions by period", worksheet(
        "Versions by period", H, rows=F(H, "none", "model_name"), cols=F(H, "none", "period"), mark="Square",
        insts=[("none", "model_name", "raw"), ("none", "period", "raw"), ("usr", "v_miss", "calc")],
        filters=[cat_filter(H, "model_name", ["Baseline: same month last year", "Ensemble (original)", "Ensemble v1", "Ensemble v2",
                                              "Ensemble v3", "Ensemble v4", "Ensemble v5", "Ensemble v6"])],
        color=F(H, "usr", "v_miss"), label=F(H, "usr", "v_miss"),
        title="Average miss % for each Ensemble version and the baseline, by period (one-off accounting months left out)")))
    out.append(("Replay by period", worksheet(
        "Replay by period", P, rows=F(P, "avg", "miss_pct"), cols=F(P, "none", "period"), mark="Line", series=False,
        insts=[("none", "period", "raw"), ("avg", "miss_pct", "raw"), ("none", "line", "raw")],
        color=F(P, "none", "line"),
        title="Replay of total outlays, miss % by period. Red: updated each period. Orange: never updated. Blue: baseline. Built with hindsight in Dec 2026")))
    return out


def window(name):
    return f"""    <window class='worksheet' name={q(name)}>
      <cards>
        <edge name='left'>
          <strip size='160'>
            <card type='pages' />
            <card type='filters' />
            <card type='marks' />
          </strip>
        </edge>
        <edge name='top'>
          <strip size='2147483647'><card type='columns' /></strip>
          <strip size='2147483647'><card type='rows' /></strip>
          <strip size='31'><card type='title' /></strip>
        </edge>
        <edge name='right'>
          <strip size='160'>
            <card param='[Parameters].[Series]' type='parameter' />
          </strip>
        </edge>
      </cards>
      {sid_tag()}
    </window>"""


_zid = itertools.count(100)


def zones(node, x, y, w, h):
    """node: ("v"|"h", [(weight, child), ...]) | ("sheet", name) | ("text", runs) | ("param",)"""
    kind = node[0]
    z = f"floating='true' x='{int(x)}' y='{int(y)}' w='{int(w)}' h='{int(h)}' id='{next(_zid)}'"
    if kind == "sheet":
        return f"<zone {z} name={q(node[1])} />"
    if kind == "param":
        return f"<zone {z} mode='compact' param='[Parameters].[Series]' type-v2='paramctrl' />"
    if kind == "text":
        runs = "".join(f"<run{' bold=' + q('true') if b else ''} fontsize='{fs}' fontcolor='{c}'>{escape(t)}</run>"
                       for t, fs, b, c in node[1])
        return f"<zone {z} type-v2='text'><formatted-text>{runs}</formatted-text></zone>"
    kids, tot = node[1], sum(k[0] for k in node[1])
    out, pos = [], 0
    for wt, child in kids:
        if kind == "v":
            out.append(zones(child, x, y + h * pos / tot, w, h * wt / tot))
        else:
            out.append(zones(child, x + w * pos / tot, y, w * wt / tot, h))
        pos += wt
    return "".join(out)  # containers flattened: every leaf is placed at its exact position


def T(text, fs=11, bold=False, color="#333333"):
    return ("text", [(text, fs, bold, color)])


DASHBOARDS = [
    ("1 Forecast vs actual", ("v", [
        (7, T("Federal spending: forecast before each Treasury release, scored when the number arrives", 18, True)),
        (6, ("h", [(30, ("param",)), (70, T("Pick a series. Forecasts are published to GitHub before each Monthly Treasury Statement.", 10, False, "#666666"))])),
        (40, ("h", [(55, ("sheet", "Forecast vs actual")), (45, ("sheet", "Miss by month"))])),
        (47, ("h", [(50, ("sheet", "Next 12 months")), (50, ("v", [
            (38, ("h", [(1, ("sheet", "KPI forecast")), (1, ("sheet", "KPI actual")), (1, ("sheet", "KPI miss"))])),
            (24, ("sheet", "Commentary result")),
            (16, T("Why: November 1 fell on a Sunday, so some benefit payments went out in October. v6 adjusts for the payment calendar; the original model does not and missed by $106B.", 11)),
            (22, ("sheet", "Commentary next")),
        ]))])),
    ])),
    ("2 Data checks", ("v", [
        (8, T("Two Treasury tables, every month since March 2015, $0 apart", 18, True)),
        (46, ("h", [(30, ("v", [(1, ("sheet", "Months reconciled")), (1, ("sheet", "Largest gap"))])), (70, ("sheet", "Reconciliation gap"))])),
        (34, ("sheet", "Medicaid codes")),
        (12, T("The daily run stops if outlays by agency and by function differ by more than $5 million in any month. "
               "The Medicaid drop was a query that used only the old award codes after HHS moved to code F001 in October 2025.", 11)),
    ])),
    ("3 Model scorecard", ("v", [
        (8, T("Updating the models every six months cut the miss on total outlays to 8.2%, against 15.6% for the baseline", 18, True)),
        (6, ("h", [(30, ("param",)), (70, T("The version matrix follows the series picker; the scorecard covers all 50 series.", 10, False, "#666666"))])),
        (42, ("h", [(42, ("sheet", "Scorecard")), (58, ("sheet", "Replay by period"))])),
        (44, ("sheet", "Versions by period")),
    ])),
]


def dashboard(name, tree):
    return f"""    <dashboard name={q(name)}>
      <style />
      <size maxheight='820' maxwidth='1300' minheight='820' minwidth='1300' sizing-mode='fixed' />
      <zones>
        <zone h='100000' id='1' type-v2='layout-basic' w='100000' x='0' y='0'>
          {zones(tree, 800, 1000, 98400, 98000)}
        </zone>
      </zones>
      {sid_tag()}
    </dashboard>"""


def dash_window(name, tree):
    names = []
    def walk(n):
        if n[0] == "sheet": names.append(n[1])
        elif n[0] in ("v", "h"):
            for _, c in n[1]: walk(c)
    walk(tree)
    vp = "".join(f"<viewpoint name={q(s)}><zoom type='entire-view' /></viewpoint>" for s in names)
    mx = " maximized='true'" if name.startswith("1 ") else ""
    return f"""    <window class='dashboard'{mx} name={q(name)}>
      <viewpoints>{vp}</viewpoints>
      <active id='-1' />
      {sid_tag()}
    </window>"""


def build():
    sh = sheets()
    xml = f"""<?xml version='1.0' encoding='utf-8' ?>
<workbook original-version='18.1' source-build={q(BUILD)} source-platform='mac' version='18.1' xmlns:user='http://www.tableausoftware.com/xml/user'>
  <document-format-change-manifest>
    <AnimationOnByDefault />
    <MarkAnimation />
    <ObjectModelEncapsulateLegacy />
    <ObjectModelExtractV2 />
    <ObjectModelTableType />
    <SchemaViewerObjectModel />
    <SheetIdentifierTracking />
    <VConnDownstreamExtractsWithWarnings />
    <WindowsPersistSimpleIdentifiers />
  </document-format-change-manifest>
  <preferences />
  <datasources>
{parameters_ds()}
{chr(10).join(datasource(s, f) for s, f in SOURCES.items())}
  </datasources>
  <worksheets>
{chr(10).join(x for _, x in sh)}
  </worksheets>
  <dashboards>
{chr(10).join(dashboard(n, t) for n, t in DASHBOARDS)}
  </dashboards>
  <windows source-height='30'>
{chr(10).join(window(n) for n, _ in sh)}
{chr(10).join(dash_window(n, t) for n, t in DASHBOARDS)}
  </windows>
</workbook>
"""
    OUT.write_text(xml)
    print("wrote", OUT, len(sh), "sheets")


if __name__ == "__main__":
    build()
