#!/usr/bin/env python
# -*- coding: utf-8
"""
sql_query.py — run SQLite queries with an auditable record.

Every call appends {db, sql, ok, row_count, columns, error, preview} to the queries file so the
report can cite exactly which query produced which table. Failed queries are recorded, never hidden.

Examples
  python sql_query.py --db /input/wine.db --tables
  python sql_query.py --db /input/wine.db --schema wine
  python sql_query.py --db /input/wine.db --sql "SELECT class, COUNT(*) AS n FROM wine GROUP BY class" \
         --out /app/output/queries.json --csv /app/output/code/query_class_counts.csv
"""
from __future__ import annotations

import argparse
import json
import sqlite3
import sys
from datetime import datetime, timezone
from pathlib import Path

try:
    import pandas as pd
except Exception:  # pragma: no cover
    pd = None


def main(argv=None):
    ap = argparse.ArgumentParser(description="auditable SQLite helper")
    ap.add_argument("--db", required=True)
    g = ap.add_mutually_exclusive_group(required=True)
    g.add_argument("--sql", help="SQL statement to run")
    g.add_argument("--tables", action="store_true", help="list tables with row counts")
    g.add_argument("--schema", help="show columns of one table")
    ap.add_argument("--out", default="queries.json", help="JSON file that accumulates query records")
    ap.add_argument("--csv", help="write the result table to this CSV path")
    ap.add_argument("--limit", type=int, default=20, help="preview rows printed")
    args = ap.parse_args(argv)
    rec = {"db": args.db, "at": datetime.now(timezone.utc).isoformat(timespec="seconds"), "ok": False}
    conn = None
    try:
        conn = sqlite3.connect(f"file:{Path(args.db)}?mode=ro", uri=True)
        if args.tables:
            rows = conn.execute("SELECT name FROM sqlite_master WHERE type IN ('table','view') AND name NOT LIKE 'sqlite_%'").fetchall()
            tables = {}
            for (t,) in rows:
                try:
                    tables[t] = int(conn.execute(f'SELECT COUNT(*) FROM "{t}"').fetchone()[0])
                except Exception as e:  # pragma: no cover
                    tables[t] = f"error: {e}"
            rec.update({"sql": "--tables", "ok": True, "tables": tables})
            print(json.dumps(rec, ensure_ascii=False, indent=2))
        elif args.schema:
            cols = conn.execute(f'PRAGMA table_info("{args.schema}")').fetchall()
            rec.update({"sql": f"--schema {args.schema}", "ok": True, "columns": [{"name": c[1], "type": c[2], "notnull": bool(c[3]), "pk": bool(c[5])} for c in cols]})
            print(json.dumps(rec, ensure_ascii=False, indent=2))
        else:
            rec["sql"] = args.sql
            if pd is not None:
                df = pd.read_sql_query(args.sql, conn)
                rec.update({"row_count": int(len(df)), "columns": [str(c) for c in df.columns]})
                if args.csv:
                    Path(args.csv).parent.mkdir(parents=True, exist_ok=True)
                    df.to_csv(args.csv, index=False, encoding="utf-8")
                    rec["csv"] = args.csv
                rec["preview"] = json.loads(df.head(args.limit).to_json(orient="records", force_ascii=False))
            else:
                cur = conn.execute(args.sql)
                cols = [d[0] for d in cur.description] if cur.description else []
                rows = cur.fetchmany(args.limit)
                rec.update({"row_count": len(rows), "columns": cols, "preview": [list(map(lambda v: v if isinstance(v, (int, float, str, type(None))) else str(v), r)) for r in rows], "note": "pandas unavailable; preview only"})
            rec["ok"] = True
            print(json.dumps(rec, ensure_ascii=False, indent=2, default=str))
    except Exception as e:
        rec["error"] = f"{type(e).__name__}: {e}"
        print(json.dumps(rec, ensure_ascii=False, indent=2))
    finally:
        if conn is not None:
            conn.close()
    p = Path(args.out)
    p.parent.mkdir(parents=True, exist_ok=True)
    hist = []
    if p.exists():
        try:
            hist = json.loads(p.read_text(encoding="utf-8"))
            if not isinstance(hist, list):
                hist = [hist]
        except Exception:
            hist = []
    hist.append(rec)
    p.write_text(json.dumps(hist, ensure_ascii=False, indent=2, default=str), encoding="utf-8")
    return 0 if rec.get("ok") else 1


if __name__ == "__main__":
    sys.exit(main())
