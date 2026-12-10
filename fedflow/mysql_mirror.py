"""Mirror the CSV tables in store/ into MySQL (the CSV files stay the record).

    .venv/bin/python -m fedflow.mysql_mirror

Login comes from .env (git-ignored). Each table is rebuilt in a staging table and
swapped in with one RENAME, so readers never see a half-loaded table. The ledger
also gets a primary key, so a duplicate forecast row cannot exist.
"""
import pandas as pd
import pymysql
from dotenv import dotenv_values

from .config import ROOT, STORE

TABLES = {
    "dim_series": ("series_id",),
    "fact_actual": ("series_id", "period_end", "vintage"),
    "forecast_ledger": ("as_of", "data_through", "series_id", "model", "target_period", "quantity"),
    "forecast_score": None,
    "backtest_summary": None,
    "pipeline_run_log": None,
}


def _sqltype(s):
    if pd.api.types.is_bool_dtype(s):
        return "BOOLEAN"
    if pd.api.types.is_integer_dtype(s):
        return "BIGINT"
    if pd.api.types.is_float_dtype(s):
        return "DOUBLE"
    n = int(s.astype(str).str.len().max() or 1)
    return f"VARCHAR({max(16, min(n * 2, 1000))})"


def connect():
    c = dotenv_values(ROOT / ".env")
    return pymysql.connect(host=c.get("MYSQL_HOST", "127.0.0.1"), port=int(c.get("MYSQL_PORT", 3306)),
                           user=c["MYSQL_USER"], password=c["MYSQL_PASSWORD"],
                           database=c.get("MYSQL_DATABASE", "fedflow"), autocommit=False)


def mirror():
    cn = connect()
    cur = cn.cursor()
    done = {}
    for name, key in TABLES.items():
        path = STORE / f"{name}.csv"
        if not path.exists() or path.stat().st_size == 0:
            continue
        try:
            df = pd.read_csv(path)
        except pd.errors.EmptyDataError:   # e.g. no forecast has been scored yet
            continue
        if df.empty:
            continue
        df = df.replace([float("inf"), float("-inf")], float("nan"))   # MySQL has no infinity
        cols = ", ".join(f"`{c}` {_sqltype(df[c])}" for c in df.columns)
        pk = f", PRIMARY KEY ({', '.join(f'`{k}`' for k in key)})" if key else ""
        cur.execute(f"DROP TABLE IF EXISTS `{name}__new`")
        cur.execute(f"CREATE TABLE `{name}__new` ({cols}{pk}) ENGINE=InnoDB")
        ph = ", ".join(["%s"] * len(df.columns))
        rows = [tuple(None if pd.isna(v) else v for v in r) for r in df.itertuples(index=False)]
        for i in range(0, len(rows), 5000):
            cur.executemany(f"INSERT INTO `{name}__new` VALUES ({ph})", rows[i:i + 5000])
        cur.execute(f"CREATE TABLE IF NOT EXISTS `{name}` LIKE `{name}__new`")
        cur.execute(f"RENAME TABLE `{name}` TO `{name}__old`, `{name}__new` TO `{name}`")
        cur.execute(f"DROP TABLE `{name}__old`")
        cn.commit()
        done[name] = len(df)
    cn.close()
    return done


if __name__ == "__main__":
    print(mirror())
