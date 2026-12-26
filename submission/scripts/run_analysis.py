#!/usr/bin/env python
# -*- coding: utf-8 -*-
"""
run_analysis.py — deterministic engine behind the multistep-scientific-data-analysis Skill.

Pipeline (every stage is logged into a ledger with row counts and rules):
    ingest → field alignment → cleaning (ledger) → statistics (assumption checks)
           → figures → report (numbers rendered from the result files only)
           → result.json (mapped onto the case's output_contract)

Design rules
  * Nothing is silently dropped: every removed row / changed cell is counted and justified.
  * Numbers in the report are rendered from the saved result files (single source of truth).
  * Failures are classified: missing_material | undeterminable | run_failure | data_quality.
  * result.json is written early with status=running, then updated (honest partial results).

Exit codes: 0 = complete, 2 = partial (anomalies recorded), 1 = failed (result.json still written).
"""
from __future__ import annotations

import argparse
import csv
import hashlib
import io
import json
import logging
import math
import os
import platform
import re
import sqlite3
import sys
import time
import traceback
from datetime import datetime, timezone
from difflib import SequenceMatcher
from pathlib import Path

SKILL_NAME = "multistep-scientific-data-analysis"
SKILL_VERSION = "1.0.0"
DATA_EXT = {".csv", ".tsv", ".txt", ".data", ".db", ".sqlite", ".sqlite3", ".json", ".xlsx"}
TABLE_EXT = {".csv", ".tsv", ".txt", ".data"}
SENTINELS = {"na", "n/a", "n\\a", "nan", "null", "none", "missing", "unknown", "-", "--", "?", "", "#n/a", "#value!", "#div/0!"}
ANOMALY_KINDS = ("missing_material", "undeterminable", "run_failure", "data_quality")

try:
    import numpy as np
except Exception:  # pragma: no cover
    np = None
try:
    import pandas as pd
except Exception:  # pragma: no cover
    pd = None
try:
    import scipy
    from scipy import stats as sps
except Exception:  # pragma: no cover
    scipy = None
    sps = None
try:
    import matplotlib
    matplotlib.use("Agg")
    import matplotlib.pyplot as plt
except Exception:  # pragma: no cover
    plt = None


# ----------------------------------------------------------------------------- utils
class EngineError(Exception):
    pass


def now_iso() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def ensure_dir(p) -> Path:
    p = Path(p)
    p.mkdir(parents=True, exist_ok=True)
    return p


def sha256_file(path) -> str:
    h = hashlib.sha256()
    try:
        with open(path, "rb") as f:
            for chunk in iter(lambda: f.read(1 << 20), b""):
                h.update(chunk)
        return h.hexdigest()
    except Exception as e:  # pragma: no cover
        return f"unreadable: {e}"


def to_builtin(o):
    """Make numpy / pandas / Path objects JSON serialisable."""
    if np is not None and isinstance(o, np.generic):
        return o.item()
    if isinstance(o, Path):
        return str(o)
    if isinstance(o, (set, tuple)):
        return list(o)
    if hasattr(o, "isoformat") and not isinstance(o, str):
        return o.isoformat()
    return str(o)


def dump_json(obj, path) -> None:
    Path(path).write_text(json.dumps(obj, ensure_ascii=False, indent=2, default=to_builtin), encoding="utf-8")


def load_json(path):
    raw = Path(path).read_bytes()
    for enc in ("utf-8", "utf-8-sig", "gb18030", "latin-1"):
        try:
            return json.loads(raw.decode(enc))
        except UnicodeDecodeError:
            continue
        except json.JSONDecodeError:
            raise EngineError(f"invalid JSON in {path}")
    raise EngineError(f"cannot decode {path}")


def deep_get(d, keys):
    """Return the first non-empty value among keys (case-insensitive, camel/snake tolerant)."""
    if not isinstance(d, dict):
        return None
    low = {str(k).lower().replace("-", "_"): k for k in d.keys()}
    for k in keys:
        kk = k.lower()
        if kk in low:
            v = d[low[kk]]
            if v is None or v == "" or v == [] or v == {}:
                continue
            return v
    return None


def deep_merge(base: dict, extra) -> dict:
    if not isinstance(extra, dict):
        return base
    out = dict(base)
    for k, v in extra.items():
        if isinstance(v, dict) and isinstance(out.get(k), dict):
            out[k] = deep_merge(out[k], v)
        else:
            out[k] = v
    return out


def norm_name(s) -> str:
    s = unicodedata_norm(str(s))
    s = re.sub(r"\(.*?\)|\[.*?\]", "", s)  # drop units in parentheses
    s = s.lower()
    s = re.sub(r"[^0-9a-z\u4e00-\u9fff]+", "_", s)
    return s.strip("_")


def unicodedata_norm(s):
    import unicodedata
    return unicodedata.normalize("NFKC", s)


def fmt(x, sig=4):
    try:
        if x is None:
            return "NA"
        xf = float(x)
        if math.isnan(xf):
            return "NA"
        if xf == 0:
            return "0"
        if abs(xf) < 1e-3 or abs(xf) >= 1e5:
            return f"{xf:.{sig - 1}e}"
        return f"{xf:.{sig}g}"
    except Exception:
        return str(x)


def is_num(s) -> bool:
    return pd is not None and pd.api.types.is_numeric_dtype(s) and not pd.api.types.is_bool_dtype(s)


def is_cat(s) -> bool:
    n = len(s)
    if n == 0:
        return False
    if pd.api.types.is_bool_dtype(s):
        return True
    nu = int(s.nunique(dropna=True))
    if nu == 0:
        return False
    if pd.api.types.is_numeric_dtype(s):
        return nu <= 20 and nu / n < 0.5 and not pd.api.types.is_float_dtype(s)
    return nu <= 50 and nu / n <= 0.7


def to_float(v):
    """Parse numbers embedded in strings ('1,234.5', '30 %', '12.5 kg'). Returns float or NaN."""
    if v is None:
        return float("nan")
    if isinstance(v, bool):
        return float("nan")
    if isinstance(v, (int, float)):
        try:
            return float(v)
        except Exception:
            return float("nan")
    if np is not None and isinstance(v, np.generic):
        try:
            return float(v)
        except Exception:
            return float("nan")
    s = str(v).strip().replace("\u00a0", "")
    if s == "":
        return float("nan")
    s = re.sub(r"^(.{1,60}?)[,；;]?\s*$", r"\1", s)
    s = re.sub(r"([0-9]),(?=[0-9]{3}(\D|$))", r"\1", s)  # thousands separators
    m = re.match(r"^[+-]?(\d+\.?\d*|\.\d+)([eE][+-]?\d+)?", s.replace(" ", ""))
    if not m:
        return float("nan")
    try:
        return float(m.group(0))
    except Exception:
        return float("nan")


def holm(pvals):
    m = len(pvals)
    out = [float("nan")] * m
    idx = sorted(range(m), key=lambda i: (pvals[i] if pvals[i] is not None and not (isinstance(pvals[i], float) and math.isnan(pvals[i])) else 1.0))
    running = 0.0
    for rank, i in enumerate(idx):
        p = pvals[i]
        if p is None or (isinstance(p, float) and math.isnan(p)):
            continue
        val = min(1.0, (m - rank) * float(p))
        running = max(running, val)
        out[i] = running
    return out


def df_to_md(df, max_rows=40, floatfmt=4):
    if df is None:
        return "_无_"
    d = df.head(max_rows).copy()
    cols = [str(c) for c in d.columns]

    def cell(v):
        if isinstance(v, float):
            return fmt(v, floatfmt) if not math.isnan(v) else "NA"
        return str(v).replace("|", "\\|").replace("\n", " ")

    lines = ["| " + " | ".join(cols) + " |", "|" + "|".join(["---"] * len(cols)) + "|"]
    for _, row in d.iterrows():
        lines.append("| " + " | ".join(cell(v) for v in row.tolist()) + " |")
    if len(df) > max_rows:
        lines.append(f"| _…{len(df) - max_rows} more rows_ |" + " |" * (len(cols) - 1))
    return "\n".join(lines)


# ----------------------------------------------------------------------------- context
class Ctx:
    def __init__(self, out_dir, work_dir, seed=0):
        self.out = ensure_dir(out_dir)
        self.work = ensure_dir(work_dir)
        self.fig_dir = ensure_dir(self.out / "figures")
        self.code_dir = ensure_dir(self.out / "code")
        self.log_path = self.work / "run.log"
        self.logger = logging.getLogger(f"run_{id(self)}")
        self.logger.setLevel(logging.INFO)
        self.logger.handlers.clear()
        fh = logging.FileHandler(self.log_path, encoding="utf-8")
        fh.setFormatter(logging.Formatter("%(asctime)s %(levelname)s %(message)s"))
        self.logger.addHandler(fh)
        self.ledger = []
        self.anomalies = []
        self.uncertainty = []
        self.notes = []
        self.inputs = []
        self.t0 = time.time()
        self.seed = seed

    def log(self, msg):
        self.logger.info(msg)

    def anomaly(self, kind, scope, detail, action="", severity="warning"):
        if kind not in ANOMALY_KINDS:
            kind = "undeterminable"
        self.anomalies.append({"type": kind, "scope": str(scope), "detail": str(detail), "action": action, "severity": severity, "at": now_iso()})
        self.log(f"ANOMALY[{kind}] {scope}: {detail} -> {action}")

    def step(self, name, rule, rows_before, rows_after, details=None, columns=None, cells=None, status="done"):
        rec = {
            "step": name,
            "rule": rule,
            "columns": columns or [],
            "rows_before": int(rows_before) if rows_before is not None else None,
            "rows_after": int(rows_after) if rows_after is not None else None,
            "rows_removed": (int(rows_before - rows_after) if rows_before is not None and rows_after is not None else None),
            "cells_changed": cells,
            "status": status,
            "details": details or {},
            "at": now_iso(),
        }
        self.ledger.append(rec)
        self.log(f"STEP {name}: rows {rec['rows_before']} -> {rec['rows_after']} ({rule})")
        return rec


# ----------------------------------------------------------------------------- case / plan
def extract_contract(case):
    """Return {mode, fields, additional_properties, raw} for whatever the case calls its output contract."""
    c = deep_get(case, ["output_contract", "outputContract", "contract", "output_schema", "outputSchema", "required_outputs", "requiredOutputs", "expected_outputs", "expectedOutputs", "outputs"])
    if c is None:
        return {"mode": "none", "fields": [], "additional_properties": True, "raw": None}
    if isinstance(c, dict):
        props = c.get("properties")
        if isinstance(props, dict) and ("type" in c or "required" in c or props):
            fields = list(dict.fromkeys(list(c.get("required", []) or []) + list(props.keys())))
            add = c.get("additionalProperties", True)
            return {"mode": "schema", "fields": [str(f) for f in fields], "additional_properties": bool(add) if not isinstance(add, dict) else True, "raw": c}
        if all(isinstance(v, (str, dict, list)) for v in c.values()) and c:
            return {"mode": "fields", "fields": [str(k) for k in c.keys()], "additional_properties": True, "raw": c}
    if isinstance(c, list):
        fields = []
        for it in c:
            if isinstance(it, dict):
                nm = it.get("name") or it.get("field") or it.get("key") or it.get("id")
                fields.append(str(nm) if nm else json.dumps(it, ensure_ascii=False)[:60])
            else:
                fields.append(str(it))
        return {"mode": "fields", "fields": fields, "additional_properties": True, "raw": c}
    if isinstance(c, str):
        return {"mode": "text", "fields": [], "additional_properties": True, "raw": c}
    return {"mode": "none", "fields": [], "additional_properties": True, "raw": c}


def extract_dictionary(case):
    for k in ("data_dictionary", "dataDictionary", "field_dictionary", "fieldDictionary", "dictionary", "variables", "fields", "columns", "column_descriptions"):
        v = deep_get(case, [k])
        if v is None:
            continue
        if isinstance(v, dict) and "properties" in v and "type" in v:
            continue  # JSON schema of the output, not a dictionary
        return v
    return None


def normalise_dictionary(raw):
    """Normalise a dictionary (dict / list of dicts / text) to {field: {type, unit, description, synonyms, min, max, allowed, role}}."""
    out = {}
    if raw is None:
        return out
    if isinstance(raw, str):
        for line in raw.splitlines():
            if ":" in line or "\t" in line:
                k, _, d = re.split(r"[:\t]", line, maxsplit=1)
                out[k.strip()] = {"description": d.strip()}
        return out
    if isinstance(raw, dict):
        for k, v in raw.items():
            if isinstance(v, dict):
                out[str(k)] = dict(v)
            else:
                out[str(k)] = {"description": str(v)}
        return out
    if isinstance(raw, list):
        for it in raw:
            if isinstance(it, dict):
                nm = it.get("name") or it.get("field") or it.get("column") or it.get("variable")
                if nm:
                    d = {kk: vv for kk, vv in it.items() if kk not in ("name", "field", "column", "variable")}
                    d.setdefault("description", it.get("description", ""))
                    out[str(nm)] = d
            elif isinstance(it, str) and (":" in it or "\t" in it):
                k, _, d = re.split(r"[:\t]", it, maxsplit=1)
                out[k.strip()] = {"description": d.strip()}
    return out


def collect_strings(obj, acc):
    if isinstance(obj, str):
        acc.append(obj)
    elif isinstance(obj, dict):
        for v in obj.values():
            collect_strings(v, acc)
    elif isinstance(obj, (list, tuple)):
        for v in obj:
            collect_strings(v, acc)


def discover_data(case, case_path, work, ctx):
    """Find data files referenced by case.json, then scan the case directory and /input."""
    found = []
    seen = set()
    roots = []
    if case_path:
        roots.append(Path(case_path).parent)
    for r in ("/input",):
        if Path(r).exists():
            roots.append(Path(r))
    if not case_path and Path.cwd().exists():
        roots.append(Path.cwd())
    skip_dirs = {str(Path(d).resolve()).lower() for d in (ctx.out, ctx.work)}
    # inline records inside case.json
    for key in ("data", "records", "rows", "table", "samples"):
        v = deep_get(case, [key])
        if isinstance(v, list) and v and isinstance(v[0], dict):
            p = work / f"inline_{key}.json"
            dump_json(v, p)
            found.append({"path": str(p), "kind": "json", "origin": f"case.json#{key}", "inline": True})
    strings = []
    collect_strings(case, strings)
    for s in strings:
        s0 = s.strip()
        if not s0 or "\n" in s0 or len(s0) > 300:
            continue
        if Path(s0).suffix.lower() not in DATA_EXT:
            continue
        cands = [Path(s0)] if Path(s0).is_absolute() else []
        if not Path(s0).is_absolute():
            cands += [r / s0 for r in roots]
        hit = next((c for c in cands if c.exists() and c.is_file()), None)
        if hit is not None:
            key = str(hit.resolve()).lower()
            if key not in seen:
                seen.add(key)
                found.append({"path": str(hit), "kind": kind_of(hit), "origin": "case.json reference"})
        else:
            ctx.anomaly("missing_material", s0, f"data file referenced in case.json not found: {s0}", "looked in case dir, /input, cwd", "error")
    if not found or len(found) == 0:
        for r in roots:
            if not r.exists():
                continue
            for p in sorted(r.rglob("*")):
                if p.is_file() and p.suffix.lower() in DATA_EXT and p.name.lower() not in ("case.json", "config.json", "challenge.json"):
                    rp = str(p.resolve()).lower()
                    if any(part in ("output", "work", "figures", "code", "__pycache__") for part in p.parts) or any(rp.startswith(d + os.sep) for d in skip_dirs):
                        continue
                    key = str(p.resolve()).lower()
                    if key not in seen:
                        seen.add(key)
                        found.append({"path": str(p), "kind": kind_of(p), "origin": f"scan {r}"})
    return found


def kind_of(p: Path) -> str:
    ext = p.suffix.lower()
    if ext in (".db", ".sqlite", ".sqlite3"):
        return "sqlite"
    if ext == ".json":
        return "json"
    if ext == ".xlsx":
        return "xlsx"
    return "csv"


DEFAULT_PLAN = {
    "case_id": None,
    "data": [],
    "primary": None,
    "target": None,
    "group": None,
    "id": None,
    "infer_roles": True,
    "dictionary": None,
    "constraints": {},
    "clean": {"missing_threshold": 0.6, "outlier_policy": "flag", "impute": True, "drop_exact_duplicates": True, "drop_key_duplicates": False, "numeric_sentinels": [-999, -9999], "sentinels": sorted(SENTINELS)},
    "stats": {"alpha": 0.05, "pairs": [], "correlations": True, "max_groups": 20},
    "figures": {"enabled": True, "max": 6, "dpi": 150},
    "report": {"enabled": True, "language": "auto", "title": None, "answers": []},
    "contract": {"fields": [], "map": {}},
    "rename": {},
    "revision_note": None,
}


def build_plan(args, case, case_path, ctx):
    plan = json.loads(json.dumps(DEFAULT_PLAN))
    cfg = None
    if args.config:
        cfg = load_json(args.config)
        if not isinstance(cfg, dict):
            raise EngineError("--config must be a JSON object")
        plan = deep_merge(plan, cfg)
    if args.data:
        plan["data"] = [{"path": d, "kind": kind_of(Path(d))} for d in args.data] + [d for d in plan.get("data", []) if d.get("origin")]
    if args.table:
        plan["table"] = args.table
    if args.query:
        plan["query"] = args.query
    if args.target:
        plan["target"] = args.target
    if args.group:
        plan["group"] = args.group
    if args.id:
        plan["id"] = args.id
    if args.outlier_policy:
        plan["clean"]["outlier_policy"] = args.outlier_policy
    if args.missing_threshold is not None:
        plan["clean"]["missing_threshold"] = args.missing_threshold
    if args.no_impute:
        plan["clean"]["impute"] = False
    if args.no_stats:
        plan["stats"]["enabled"] = False
    if args.no_figures:
        plan["figures"]["enabled"] = False
    if args.no_report:
        plan["report"]["enabled"] = False
    if args.language:
        plan["report"]["language"] = args.language
    if args.answers:
        plan["report"]["answers"] = plan["report"].get("answers", []) + [ln.strip() for ln in Path(args.answers).read_text(encoding="utf-8").splitlines() if ln.strip()]
    # case id
    cid = plan.get("case_id") or deep_get(case, ["case_id", "caseId", "id", "case"]) if isinstance(case, dict) else plan.get("case_id")
    plan["case_id"] = str(cid) if cid else (Path(case_path).stem if case_path else "unknown")
    # dictionary / contract from the case unless the plan overrides
    if not plan.get("dictionary"):
        plan["dictionary"] = normalise_dictionary(extract_dictionary(case)) if isinstance(case, dict) else {}
    contract = extract_contract(case) if isinstance(case, dict) else {"mode": "none", "fields": [], "additional_properties": True}
    if plan["contract"].get("fields"):
        contract["fields"] = list(plan["contract"]["fields"])
    contract["map"] = plan["contract"].get("map", {}) or {}
    plan["_contract"] = contract
    # data discovery
    if not [d for d in plan["data"] if not d.get("inline")] and not any(d.get("inline") for d in plan["data"]):
        plan["data"] = discover_data(case, case_path, ctx.work, ctx) + plan["data"]
    return plan


def plan_summary(plan, ctx):
    return {
        "case_id": plan["case_id"],
        "data": plan["data"],
        "table": plan.get("table"),
        "query": plan.get("query"),
        "target": plan["target"],
        "group": plan["group"],
        "id": plan["id"],
        "infer_roles": plan["infer_roles"],
        "dictionary_fields": list((plan.get("dictionary") or {}).keys())[:50],
        "contract": {"mode": plan["_contract"]["mode"], "fields": plan["_contract"]["fields"]},
        "clean": plan["clean"],
        "stats": plan["stats"],
        "figures": plan["figures"],
        "report": plan["report"],
        "out": str(ctx.out),
        "work": str(ctx.work),
        "warnings": ctx.anomalies,
    }


# ----------------------------------------------------------------------------- ingest
def read_table(path: Path, ctx):
    raw = Path(path).read_bytes()
    text, enc = None, None
    for e in ("utf-8", "utf-8-sig", "gb18030", "latin-1"):
        try:
            text = raw.decode(e)
            enc = e
            break
        except UnicodeDecodeError:
            continue
    if text is None:
        text, enc = raw.decode("utf-8", errors="replace"), "utf-8(replace)"
        ctx.anomaly("data_quality", str(path), "file is not valid UTF-8/GBK; decoded with replacement characters", "check encoding of the source file")
    lines = text.splitlines()
    skip = 0
    while skip < len(lines) and (lines[skip].strip() == "" or lines[skip].lstrip().startswith("#") or lines[skip].lstrip().startswith("//")):
        skip += 1
    header = lines[skip] if skip < len(lines) else ""
    body = "\n".join(lines[skip:])
    if not body.strip():
        raise EngineError("table file has no data rows")
    counts = {",": header.count(","), "\t": header.count("\t"), ";": header.count(";"), "|": header.count("|")}
    sep = max(counts, key=counts.get) if max(counts.values()) > 0 else None
    engine = "c"
    if sep is None:
        sep, engine = r"\s+", "python"
    elif len(header.split(sep)) <= 1 and len(re.findall(r"\s{2,}", header)) > 0:
        sep, engine = r"\s+", "python"
    if sep == r"\s+" and "," in body.split("\n")[0]:
        sep, engine = ",", "c"
    info = {"encoding": enc, "separator": sep, "comment_lines_skipped": skip}
    df = pd.read_csv(io.StringIO(body), sep=sep, engine=engine, low_memory=False)
    df.columns = [str(c).strip() for c in df.columns]
    # de-duplicate column names
    cols, seen = [], {}
    for c in df.columns:
        if c in seen:
            seen[c] += 1
            cols.append(f"{c}_{seen[c]}")
        else:
            seen[c] = 0
            cols.append(c)
    df.columns = cols
    return df, info


def list_sqlite_tables(conn):
    cur = conn.execute("SELECT name FROM sqlite_master WHERE type IN ('table','view') AND name NOT LIKE 'sqlite_%'")
    return [r[0] for r in cur.fetchall()]


def table_columns(conn, t):
    return [(r[1], r[2]) for r in conn.execute(f'PRAGMA table_info("{t}")').fetchall()]


def choose_table(conn, plan, ctx, path):
    tables = list_sqlite_tables(conn)
    if not tables:
        raise EngineError("sqlite file contains no tables")
    want = plan.get("table")
    if want:
        if want not in tables:
            ctx.anomaly("undeterminable", want, f"table not found in {path}; available: {tables}", "choose another table via plan.table", "error")
            return None, tables
        return want, tables
    keys = {norm_name(k) for k in [plan.get("target"), plan.get("group"), plan.get("id")] if k}
    keys |= {norm_name(k) for k in (plan.get("dictionary") or {}).keys()}
    best, best_score = None, -1
    for t in tables:
        cols = {norm_name(c) for c, _ in table_columns(conn, t)}
        try:
            n = conn.execute(f'SELECT COUNT(*) FROM "{t}"').fetchone()[0]
        except Exception:
            n = 0
        score = 10 * len(cols & keys) + min(n, 1e6) / 1e6
        if score > best_score:
            best, best_score = t, score
    ctx.notes.append(f"sqlite table chosen automatically: '{best}' (candidates {tables}); override with plan.table")
    return best, tables


def read_sqlite(path: Path, plan, ctx, rec):
    conn = sqlite3.connect(f"file:{path}?mode=ro", uri=True)
    try:
        tables = list_sqlite_tables(conn)
        rec["tables"] = tables
        for t in tables:
            try:
                rec.setdefault("table_rows", {})[t] = int(conn.execute(f'SELECT COUNT(*) FROM "{t}"').fetchone()[0])
                rec.setdefault("table_columns", {})[t] = [c for c, _ in table_columns(conn, t)]
            except Exception as e:
                ctx.anomaly("run_failure", f"{path}#{t}", f"cannot inspect table: {e}")
        if plan.get("query"):
            rec["query"] = plan["query"]
            df = pd.read_sql_query(plan["query"], conn)
            rec["table"] = f"query:{plan['query'][:80]}"
        else:
            t, _ = choose_table(conn, plan, ctx, path)
            if t is None:
                raise EngineError("no usable sqlite table")
            rec["table"] = t
            df = pd.read_sql_query(f'SELECT * FROM "{t}"', conn)
        return df
    finally:
        conn.close()


def read_json_records(path: Path):
    obj = load_json(path)
    if isinstance(obj, list):
        return pd.DataFrame(obj)
    if isinstance(obj, dict):
        for k in ("data", "records", "rows", "results", "items"):
            if isinstance(obj.get(k), list):
                return pd.DataFrame(obj[k])
        if all(isinstance(v, list) for v in obj.values()) and len({len(v) for v in obj.values()}) == 1:
            return pd.DataFrame(obj)
    raise EngineError("JSON is not a list of records")


def ingest(ctx, plan):
    frames = []
    for d in plan["data"]:
        p = Path(d["path"])
        rec = {"path": str(p), "kind": d.get("kind", kind_of(p)), "origin": d.get("origin", "plan"), "role": "input"}
        if not p.exists():
            ctx.anomaly("missing_material", str(p), "data file does not exist", "", "error")
            ctx.inputs.append(rec)
            continue
        rec["sha256"] = sha256_file(p)
        rec["bytes"] = p.stat().st_size
        try:
            if rec["kind"] == "csv":
                df, info = read_table(p, ctx)
                rec.update(info)
            elif rec["kind"] == "sqlite":
                df = read_sqlite(p, plan, ctx, rec)
            elif rec["kind"] == "json":
                df = read_json_records(p)
            elif rec["kind"] == "xlsx":
                try:
                    xl = pd.ExcelFile(p)
                except Exception as e:
                    raise EngineError(f"cannot read xlsx ({e}); openpyxl missing or file corrupt")
                sheet = plan.get("sheet") or xl.sheet_names[0]
                rec["sheet"] = sheet
                df = xl.parse(sheet)
            else:
                raise EngineError(f"unsupported kind {rec['kind']}")
            rec["rows"] = int(len(df))
            rec["columns"] = [str(c) for c in df.columns]
            frames.append((df, rec, d))
            ctx.log(f"INGEST {p}: {df.shape}")
        except Exception as e:
            rec["error"] = f"{type(e).__name__}: {e}"
            ctx.anomaly("run_failure", str(p), rec["error"], "file skipped; see run.log", "error")
        ctx.inputs.append(rec)
    if not frames:
        raise EngineError("no readable data file")
    # choose the primary frame
    prim = plan.get("primary")
    chosen = None
    if prim:
        for fr in frames:
            if str(prim) in fr[1]["path"] or prim == fr[1].get("table"):
                chosen = fr
        if chosen is None:
            ctx.anomaly("undeterminable", prim, "plan.primary does not match any loaded file", "using the largest table", "warning")
    if chosen is None:
        chosen = max(frames, key=lambda fr: len(fr[0]))
    for fr in frames:
        fr[1]["role"] = "primary" if fr is chosen else "secondary"
        if fr is not chosen:
            ctx.notes.append(f"secondary table loaded but not analysed: {fr[1]['path']} (use scripts/sql_query.py for joins)")
    for _, rec, _ in frames:
        ctx.inputs.append(rec) if rec not in ctx.inputs else None
    return chosen[0], chosen[1]


# ----------------------------------------------------------------------------- align
def match_column(field, cols_norm):
    nf = norm_name(field)
    if nf in cols_norm:
        return cols_norm[nf], "exact"
    nf2 = re.sub(r"_(kg|g|mg|cm|mm|m|km|ml|l|s|ms|min|h|hr|percent|pct|c|k|f)$", "", nf)
    for c, orig in cols_norm.items():
        if c == nf2 or c.startswith(nf2) or nf2.startswith(c):
            return orig, "prefix"
    best, bs = None, 0.0
    for c, orig in cols_norm.items():
        r = SequenceMatcher(None, nf, c).ratio()
        if r > bs:
            best, bs = orig, r
    if bs >= 0.8:
        return best, f"fuzzy({bs:.2f})"
    return None, "none"


def align_fields(ctx, plan, df):
    info = {"n_rows_raw": int(len(df)), "n_cols_raw": int(df.shape[1]), "dropped_empty_columns": [], "fieldmap": [], "coercions": []}
    # unnamed / all-empty columns
    empty_cols = [c for c in df.columns if str(c).startswith("Unnamed:") or (df[c].isna().all())]
    if empty_cols:
        df = df.drop(columns=empty_cols)
        info["dropped_empty_columns"] = [str(c) for c in empty_cols]
        ctx.step("drop_empty_columns", "remove columns that are unnamed or entirely empty", len(df), len(df), {"columns": [str(c) for c in empty_cols]}, columns=empty_cols, status="done")
    before = len(df)
    df = df.dropna(how="all")
    if len(df) != before:
        ctx.step("drop_empty_rows", "remove rows where every value is missing", before, len(df))
    if len(df) == 0:
        raise EngineError("table has no non-empty rows")
    # dictionary alignment
    cols_norm = {norm_name(c): c for c in df.columns}
    dictionary = plan.get("dictionary") or {}
    fieldmap = []
    if dictionary:
        for field, spec in dictionary.items():
            syn = [field] + [str(s) for s in (spec.get("synonyms") or spec.get("aliases") or [])] if isinstance(spec, dict) else [field]
            col, how = None, "none"
            for s in syn:
                col, how = match_column(s, cols_norm)
                if col:
                    break
            fieldmap.append({"field": str(field), "column": col, "match": how, "type": (spec or {}).get("type") if isinstance(spec, dict) else None, "unit": (spec or {}).get("unit") if isinstance(spec, dict) else None, "description": ((spec or {}).get("description") or "")[:120] if isinstance(spec, dict) else ""})
            if col is None:
                ctx.anomaly("data_quality", str(field), "dictionary field not found among data columns", "field ignored; check spelling/units", "info")
    else:
        for c in df.columns:
            fieldmap.append({"field": str(c), "column": str(c), "match": "identity", "type": "numeric" if is_num(df[c]) else ("categorical" if is_cat(df[c]) else "text"), "unit": None, "description": ""})
    info["fieldmap"] = fieldmap
    # renames requested by plan
    ren = {k: v for k, v in (plan.get("rename") or {}).items() if k in df.columns}
    if ren:
        df = df.rename(columns=ren)
        ctx.step("rename_columns", "plan.rename", len(df), len(df), {"renamed": ren})
        for fm in fieldmap:
            if fm["column"] in ren:
                fm["column"] = ren[fm["column"]]
    # role validation & inference
    roles = {"target": plan.get("target"), "group": plan.get("group"), "id": plan.get("id")}
    inferred = []
    for r, v in list(roles.items()):
        if v and v not in df.columns:
            col, how = match_column(v, {norm_name(c): c for c in df.columns})
            if col:
                roles[r] = col
                ctx.notes.append(f"{r} '{v}' resolved to column '{col}' ({how})")
            else:
                ctx.anomaly("undeterminable", v, f"requested {r} column not found in data", f"{r} set to None", "warning")
                roles[r] = None
    numeric_cols = [c for c in df.columns if is_num(df[c])]
    cat_cols = [c for c in df.columns if c not in numeric_cols and is_cat(df[c])]
    cat_cols += [c for c in numeric_cols if is_cat(df[c])]
    if plan.get("infer_roles", True):
        if not roles["target"]:
            cand = [c for c in numeric_cols if re.search(r"target|label|class|strength|quality|outcome|result|score|response|yield|value", norm_name(c))]
            if cand:
                roles["target"] = cand[0]
            elif numeric_cols:
                roles["target"] = numeric_cols[-1]
            if roles["target"]:
                inferred.append(f"target={roles['target']}")
        if not roles["group"]:
            cand = [c for c in cat_cols if re.search(r"group|class|species|type|category|label|variety|cultivar|region|treatment|condition|gender|sex|site|batch", norm_name(c))]
            roles["group"] = cand[0] if cand else (cat_cols[0] if cat_cols else None)
            if roles["group"]:
                inferred.append(f"group={roles['group']}")
        if not roles["id"]:
            cand = [c for c in df.columns if re.fullmatch(r"id|no|index|sample_id|sample_no|uuid|code", norm_name(c))]
            if cand:
                roles["id"] = cand[0]
                inferred.append(f"id={roles['id']}")
    if roles["group"] == roles["target"] and roles["group"]:
        roles["group"] = None
    info["roles"] = roles
    info["roles_inferred"] = inferred
    if inferred:
        ctx.uncertainty.append({"scope": "roles", "detail": "analysis roles inferred from column names: " + ", ".join(inferred), "impact": "if the case defines other target/group columns, set plan.target / plan.group and rerun"})
    # type coercion (target must be numeric; dictionary numeric fields coerced; mostly-numeric text columns coerced)
    coerce_targets = set(c for c in [roles["target"]] if c)
    coerce_targets |= {fm["column"] for fm in fieldmap if fm["column"] and isinstance(dictionary.get(fm["field"]), dict) and str(dictionary[fm["field"]].get("type", "")).lower() in ("numeric", "number", "float", "int", "integer", "continuous", "real")}
    for c in df.columns:
        if c in (roles["group"], roles["id"]) or str(c).startswith("_"):
            continue
        s = df[c]
        if pd.api.types.is_numeric_dtype(s):
            continue
        nonnull = s.dropna()
        if len(nonnull) == 0:
            continue
        parsed = nonnull.map(to_float)
        ok = float(parsed.notna().mean())
        if c in coerce_targets or ok >= 0.9:
            new = s.map(to_float)
            changed = int((new.notna() & s.notna()).sum())
            unparseable = int((s.notna() & new.isna()).sum())
            df[c] = new
            rec = {"column": str(c), "parsed": changed, "unparseable_to_nan": unparseable, "method": "to_float (thousands separators, %, unit suffixes stripped)"}
            info["coercions"].append(rec)
            if unparseable:
                ex = s[s.notna() & new.isna()].astype(str).unique()[:3].tolist()
                ctx.anomaly("data_quality", str(c), f"{unparseable} non-numeric value(s) in a numeric column, e.g. {ex}", "set to missing and counted in the cleaning ledger", "warning")
    df = df.copy()
    df.columns = [str(c) for c in df.columns]
    info["n_rows"] = int(len(df))
    info["n_cols"] = int(df.shape[1])
    info["columns"] = list(df.columns)
    info["dtypes"] = {c: str(df[c].dtype) for c in df.columns}
    return df, info


# ----------------------------------------------------------------------------- clean
def clean(ctx, plan, df, roles):
    cfg = plan["clean"]
    thr = float(cfg.get("missing_threshold", 0.6))
    n0 = len(df)
    # R1 sentinels in text columns
    sent = set(cfg.get("sentinels") or SENTINELS)
    for c in df.columns:
        if c in (roles["id"],) or pd.api.types.is_numeric_dtype(df[c]):
            continue
        s = df[c]
        mask = s.map(lambda v: (isinstance(v, str) and v.strip().lower() in sent))
        n = int(mask.sum())
        if n:
            df[c] = s.mask(mask)
            ctx.step("sentinels_to_missing", f"text sentinels {sorted(sent)[:8]}… → missing", n0, n0, {"column": c, "cells": n, "examples": s[mask].astype(str).unique()[:3].tolist()}, columns=[c], cells=n)
    # numeric sentinels
    for c in df.columns:
        if not pd.api.types.is_numeric_dtype(df[c]):
            continue
        for sv in cfg.get("numeric_sentinels", []):
            m = df[c] == sv
            if m.any():
                rest = df[c][~m].dropna()
                med = float(rest.median()) if len(rest) else float("nan")
                q1, q3 = (float(rest.quantile(0.25)), float(rest.quantile(0.75))) if len(rest) else (float("nan"), float("nan"))
                far = (not math.isnan(med)) and abs(sv - med) > 3 * (q3 - q1 + 1e-9)
                if far:
                    df[c] = df[c].mask(m)
                    ctx.step("sentinels_to_missing", f"numeric sentinel {sv} → missing (far outside IQR)", n0, n0, {"column": c, "cells": int(m.sum())}, columns=[c], cells=int(m.sum()))
                else:
                    ctx.anomaly("data_quality", c, f"value {sv} occurs {int(m.sum())} times but lies inside the data range; not treated as missing", "kept as a real value", "info")
    # constraints
    for c, rule in (plan.get("constraints") or {}).items():
        if c not in df.columns:
            ctx.anomaly("undeterminable", c, "constraint refers to a missing column", "constraint skipped", "warning")
            continue
        s = df[c]
        mask = pd.Series(False, index=df.index)
        try:
            if "min" in rule:
                mask |= s < float(rule["min"])
            if "max" in rule:
                mask |= s > float(rule["max"])
            if "allowed" in rule:
                mask |= ~s.isin(rule["allowed"])
        except Exception as e:
            ctx.anomaly("run_failure", c, f"constraint could not be applied: {e}")
            continue
        n = int(mask.sum())
        if n:
            ex = df.loc[mask, c].astype(str).unique()[:3].tolist()
            df[c] = s.mask(mask)
            ctx.step("constraint_violations", f"values outside {rule} → missing", n0, n0, {"column": c, "cells": n, "examples": ex}, columns=[c], cells=n)
    # exact duplicates
    before = len(df)
    if cfg.get("drop_exact_duplicates", True):
        df = df.drop_duplicates(keep="first")
        if len(df) != before:
            ctx.step("drop_exact_duplicates", "remove rows identical in all columns (keep first)", before, len(df), {"removed": before - len(df)})
    # key duplicates
    idc = roles["id"]
    if idc and idc in df.columns:
        dup = df.duplicated(subset=[idc], keep=False)
        n = int(dup.sum())
        if n:
            df["_duplicate_key"] = dup.astype(int)
            if cfg.get("drop_key_duplicates", False):
                before = len(df)
                df = df.drop_duplicates(subset=[idc], keep="first")
                ctx.step("drop_key_duplicates", f"remove rows sharing the same key '{idc}' (keep first)", before, len(df), {"key": idc, "rows_flagged": n})
            else:
                ctx.step("flag_key_duplicates", f"rows sharing key '{idc}' are flagged in column _duplicate_key, not removed", len(df), len(df), {"key": idc, "rows_flagged": n}, cells=n)
                ctx.anomaly("data_quality", idc, f"{n} rows share duplicate key values", "flagged only; set clean.drop_key_duplicates=true to remove", "warning")
    # missing values
    miss = df.isna().sum()
    miss_table = miss[miss > 0].reset_index()
    miss_table.columns = ["column", "missing_n"]
    miss_table["missing_pct"] = miss_table["missing_n"] / max(len(df), 1)
    df["_row_has_missing"] = df.isna().any(axis=1).astype(int)
    dropped_cols = []
    imputed = []
    tgt = roles["target"]
    if tgt and tgt in df.columns and df[tgt].isna().any():
        before = len(df)
        df = df[df[tgt].notna()]
        ctx.step("drop_missing_target", f"remove rows where the target '{tgt}' is missing", before, len(df), {"target": tgt})
    for c in list(df.columns):
        if c in (roles["id"], roles["group"], tgt) or str(c).startswith("_"):
            continue
        nmiss = int(df[c].isna().sum())
        if nmiss == 0:
            continue
        pct = nmiss / max(len(df), 1)
        if pct > thr:
            dropped_cols.append(c)
            ctx.step("drop_column_missing", f"column '{c}' has {pct:.1%} missing (> threshold {thr:.0%}); column dropped", len(df), len(df), {"column": c, "missing_n": nmiss}, columns=[c])
            continue
        if not cfg.get("impute", True):
            ctx.step("keep_missing", f"missing values in '{c}' kept (imputation disabled)", len(df), len(df), {"column": c, "missing_n": nmiss}, columns=[c])
            continue
        before_vals = df[c].isna()
        if pd.api.types.is_numeric_dtype(df[c]):
            fill = float(df[c].median())
            df[f"_was_missing_{c}"] = before_vals.astype(int)
            df[c] = df[c].fillna(fill)
            imputed.append({"column": c, "method": "median", "value": fill, "n": int(before_vals.sum())})
        else:
            mode = df[c].mode(dropna=True)
            fill = mode.iloc[0] if len(mode) else "Unknown"
            df[f"_was_missing_{c}"] = before_vals.astype(int)
            df[c] = df[c].fillna(fill)
            imputed.append({"column": c, "method": "mode", "value": fill, "n": int(before_vals.sum())})
        ctx.step("impute_missing", f"missing in '{c}' imputed with {imputed[-1]['method']} = {imputed[-1]['value']!r}; indicator column _was_missing_{c} added", len(df), len(df), {"column": c, "n": int(before_vals.sum()), "fill": imputed[-1]["value"]}, columns=[c], cells=int(before_vals.sum()))
    for c in dropped_cols:
        df = df.drop(columns=[c])
    if (roles["group"]) and roles["group"] in df.columns and df[roles["group"]].isna().any():
        n = int(df[roles["group"]].isna().sum())
        df = df[df[roles["group"]].notna()]
        ctx.step("drop_missing_group", f"remove rows where the grouping column '{roles['group']}' is missing", len(df) + n, len(df), {"group": roles["group"]})
    # outliers
    policy = cfg.get("outlier_policy", "flag")
    out_counts = {}
    num_cols = [c for c in df.columns if is_num(df[c]) and not str(c).startswith("_") and c != roles["id"]]
    for c in num_cols:
        s = df[c].dropna().astype(float)
        if len(s) < 4:
            continue
        q1, q3 = float(s.quantile(0.25)), float(s.quantile(0.75))
        iqr = q3 - q1
        lo, hi = q1 - 1.5 * iqr, q3 + 1.5 * iqr
        med = float(s.median())
        mad = float((s - med).abs().median())
        rz = 0.6745 * (s - med) / mad if mad > 0 else pd.Series(0.0, index=s.index)
        flag = ((s < lo) | (s > hi) | (rz.abs() > 3.5))
        df[f"_outlier_{c}"] = 0
        df.loc[flag.index[flag], f"_outlier_{c}"] = 1
        out_counts[c] = {"iqr_flags": int(((s < lo) | (s > hi)).sum()), "robust_z_flags": int((rz.abs() > 3.5).sum()), "bounds": [lo, hi]}
    if out_counts:
        ctx.step("flag_outliers", "IQR rule (1.5×IQR outside Q1/Q3) or robust |z|>3.5 → flag column _outlier_<col>; rows kept", len(df), len(df), {"counts": out_counts}, columns=list(out_counts))
        if policy in ("drop_target", "drop_any"):
            cols = [tgt] if (policy == "drop_target" and tgt) else list(out_counts)
            cols = [c for c in cols if f"_outlier_{c}" in df.columns]
            mask = pd.Series(False, index=df.index)
            for c in cols:
                mask |= df[f"_outlier_{c}"] == 1
            before = len(df)
            df = df[~mask]
            ctx.step("drop_outliers", f"remove rows flagged as outliers in {cols}", before, len(df), {"policy": policy})
    df = df.reset_index(drop=True)
    # conservation check
    removed = sum(r["rows_removed"] or 0 for r in ctx.ledger if (r["rows_removed"] or 0) > 0)
    if n0 - len(df) != removed:
        ctx.anomaly("run_failure", "ledger", f"row conservation violated: raw {n0} - kept {len(df)} ≠ removed {removed}", "inspect cleaning_ledger.json", "error")
    clean_info = {"n_rows_raw": n0, "n_rows_clean": len(df), "n_rows_removed": n0 - len(df), "dropped_columns": dropped_cols, "imputed": imputed, "outlier_counts": out_counts, "policy": policy, "missing_table": miss_table}
    miss_table.to_csv(ctx.out / "missing_values.csv", index=False, encoding="utf-8")
    return df, clean_info


# ----------------------------------------------------------------------------- statistics
def describe_numeric(df, cols):
    rows = []
    for c in cols:
        s = df[c].dropna().astype(float)
        n = int(len(s))
        rows.append({"variable": c, "n": n, "missing": int(df[c].isna().sum()), "mean": float(s.mean()) if n else float("nan"), "sd": float(s.std(ddof=1)) if n > 1 else float("nan"), "se": float(s.std(ddof=1) / math.sqrt(n)) if n > 1 else float("nan"), "median": float(s.median()) if n else float("nan"), "q1": float(s.quantile(0.25)) if n else float("nan"), "q3": float(s.quantile(0.75)) if n else float("nan"), "min": float(s.min()) if n else float("nan"), "max": float(s.max()) if n else float("nan"), "skew": float(s.skew()) if n > 2 else float("nan")})
    return pd.DataFrame(rows)


def normality_test(x):
    x = np.asarray(x, dtype=float)
    x = x[np.isfinite(x)]
    n = int(len(x))
    res = {"test": "none", "stat": float("nan"), "p": float("nan"), "n": n}
    if n < 3:
        res["note"] = "n<3; normality not testable"
        return res
    if sps is None:
        res["test"] = "skew/kurtosis (numpy only)"
        sd = x.std()
        if sd > 0:
            z = (x - x.mean()) / sd
            res["stat"] = float((z ** 3).mean())
        res["note"] = "scipy unavailable; p-value not computed"
        return res
    try:
        if n <= 5000:
            w, p = sps.shapiro(x)
            res.update({"test": "Shapiro-Wilk", "stat": float(w), "p": float(p)})
        else:
            s, p = sps.normaltest(x)
            res.update({"test": "D'Agostino-Pearson", "stat": float(s), "p": float(p)})
    except Exception as e:
        res["note"] = f"normality test failed: {e}"
    return res


def cohen_d(a, b):
    na, nb = len(a), len(b)
    if na < 2 or nb < 2:
        return float("nan"), float("nan")
    va, vb = float(np.var(a, ddof=1)), float(np.var(b, ddof=1))
    pooled = math.sqrt(((na - 1) * va + (nb - 1) * vb) / (na + nb - 2))
    d = (float(np.mean(a)) - float(np.mean(b))) / pooled if pooled > 0 else float("nan")
    g = d * (1 - 3 / (4 * (na + nb) - 9)) if (na + nb) > 2 else float("nan")
    return d, g


def perm_two(a, b, iters=5000, seed=0):
    rng = np.random.default_rng(seed)
    a, b = np.asarray(a, float), np.asarray(b, float)
    obs = abs(a.mean() - b.mean())
    pool = np.concatenate([a, b])
    cnt = 0
    for _ in range(iters):
        rng.shuffle(pool)
        if abs(pool[: len(a)].mean() - pool[len(a):].mean()) >= obs:
            cnt += 1
    return (cnt + 1) / (iters + 1)


def perm_anova(arrays, iters=5000, seed=0):
    rng = np.random.default_rng(seed)
    allv = np.concatenate(arrays)
    labels = np.concatenate([np.full(len(a), i) for i, a in enumerate(arrays)])

    def F(vals, lab):
        gm = vals.mean()
        ssb = sum(((vals[lab == i].mean() - gm) ** 2) * (lab == i).sum() for i in range(len(arrays)))
        ssw = sum(((vals[lab == i] - vals[lab == i].mean()) ** 2).sum() for i in range(len(arrays)))
        return (ssb / (len(arrays) - 1)) / (ssw / (len(vals) - len(arrays))) if ssw > 0 else float("nan")

    obs = F(allv, labels)
    cnt = 0
    for _ in range(iters):
        rng.shuffle(labels)
        if F(allv, labels) >= obs:
            cnt += 1
    return obs, (cnt + 1) / (iters + 1)


def compare_groups(ctx, plan, df, group, target, alpha, lang):
    sub = df[[group, target]].dropna()
    arrays, labels = [], []
    for g, s in sub.groupby(group, observed=True)[target]:
        if len(s) >= 1:
            arrays.append(s.astype(float).to_numpy()), labels.append(str(g))
    k = len(arrays)
    out = {"group": group, "target": target, "k": k, "n": int(len(sub)), "group_n": {lab: int(len(a)) for lab, a in zip(labels, arrays)}, "assumptions": [], "tests": [], "posthoc": [], "primary": None}
    if k < 2:
        ctx.anomaly("undeterminable", f"{group}", "fewer than 2 groups with data; no group comparison possible", "", "warning")
        return out
    if k > int(plan["stats"].get("max_groups", 20)):
        ctx.anomaly("undeterminable", group, f"{k} groups exceed max_groups; inferential comparison skipped", "treat as categorical descriptive only", "warning")
        return out
    grand = sub[target].astype(float)
    resid = grand - sub.groupby(group, observed=True)[target].transform("mean")
    norm = normality_test(resid)
    lev = {"test": "none", "stat": float("nan"), "p": float("nan")}
    try:
        if sps is not None and all(len(a) >= 3 for a in arrays):
            lt = sps.levene(*arrays, center="median")
            lev = {"test": "Levene (Brown–Forsythe)", "stat": float(lt.statistic), "p": float(lt.pvalue)}
    except Exception as e:
        lev["note"] = str(e)
    out["assumptions"] = [dict(norm, scope="residuals of target after group means"), dict(lev, scope="variance homogeneity across groups")]
    normal = norm["p"] == norm["p"] and norm["p"] > alpha
    equal_var = lev["p"] == lev["p"] and lev["p"] > alpha
    balanced = min(len(a) for a in arrays) / max(len(a) for a in arrays) >= 0.75
    small = [lab for lab, a in zip(labels, arrays) if len(a) < 5]
    if small:
        ctx.uncertainty.append({"scope": f"{group}", "detail": f"groups with n<5: {small}", "impact": "non-parametric tests have low power; treat group means for these groups as descriptive"})
    T = []
    if k == 2:
        a, b = arrays
        d, g = cohen_d(a, b)
        if sps is not None:
            w = sps.ttest_ind(a, b, equal_var=False)
            T.append({"comparison": f"{labels[0]} vs {labels[1]}", "test": "Welch t-test", "stat_name": "t", "stat": float(w.statistic), "p": float(w.pvalue), "effect": "Hedges g", "effect_value": g, "n1": len(a), "n2": len(b), "mean_diff": float(a.mean() - b.mean())})
            if equal_var:
                s_ = sps.ttest_ind(a, b, equal_var=True)
                T.append({"comparison": f"{labels[0]} vs {labels[1]}", "test": "Student t-test", "stat_name": "t", "stat": float(s_.statistic), "p": float(s_.pvalue), "effect": "Cohen d", "effect_value": d, "n1": len(a), "n2": len(b), "mean_diff": float(a.mean() - b.mean())})
            try:
                u = sps.mannwhitneyu(a, b, alternative="two-sided")
                rb = 2 * float(u.statistic) / (len(a) * len(b)) - 1
                T.append({"comparison": f"{labels[0]} vs {labels[1]}", "test": "Mann–Whitney U", "stat_name": "U", "stat": float(u.statistic), "p": float(u.pvalue), "effect": "rank-biserial r", "effect_value": rb, "n1": len(a), "n2": len(b), "mean_diff": float(np.median(a) - np.median(b))})
            except Exception as e:
                ctx.anomaly("run_failure", "Mann–Whitney U", str(e))
        else:
            p = perm_two(a, b, seed=ctx.seed)
            T.append({"comparison": f"{labels[0]} vs {labels[1]}", "test": "permutation test (mean difference)", "stat_name": "|Δmean|", "stat": float(abs(a.mean() - b.mean())), "p": float(p), "effect": "Cohen d", "effect_value": d, "n1": len(a), "n2": len(b), "mean_diff": float(a.mean() - b.mean())})
        primary = "Mann–Whitney U" if not normal else ("Student t-test" if equal_var else "Welch t-test")
        reason = ("residuals non-normal (Shapiro p≤α) → rank-based test" if not normal else ("residuals normal, variances equal → Student t" if equal_var else "residuals normal, variances unequal → Welch t"))
        if sps is None:
            primary, reason = T[0]["test"], "scipy unavailable → permutation test"
    else:
        if sps is not None:
            F = sps.f_oneway(*arrays)
            ss_tot = float(((grand - grand.mean()) ** 2).sum())
            ss_b = float(sum(((a.mean() - grand.mean()) ** 2) * len(a) for a in arrays))
            eta2 = ss_b / ss_tot if ss_tot > 0 else float("nan")
            T.append({"comparison": f"across {k} groups", "test": "one-way ANOVA", "stat_name": "F", "stat": float(F.statistic), "p": float(F.pvalue), "effect": "eta²", "effect_value": eta2, "df1": k - 1, "df2": len(sub) - k})
            H = sps.kruskal(*arrays)
            eps2 = (float(H.statistic) - k + 1) / (len(sub) - k) if len(sub) > k else float("nan")
            T.append({"comparison": f"across {k} groups", "test": "Kruskal–Wallis", "stat_name": "H", "stat": float(H.statistic), "p": float(H.pvalue), "effect": "epsilon²", "effect_value": eps2, "df1": k - 1})
        else:
            f, p = perm_anova(arrays, seed=ctx.seed)
            T.append({"comparison": f"across {k} groups", "test": "permutation ANOVA (F)", "stat_name": "F", "stat": float(f), "p": float(p), "effect": "eta²", "effect_value": float("nan"), "df1": k - 1, "df2": len(sub) - k})
        use_anova = normal and (equal_var or balanced)
        primary = "one-way ANOVA" if use_anova else "Kruskal–Wallis"
        reason = ("residuals normal and variances equal/balanced → ANOVA" if use_anova else "residuals non-normal or variances unequal & unbalanced → Kruskal–Wallis")
        if sps is None:
            primary, reason = T[0]["test"], "scipy unavailable → permutation ANOVA"
        # post-hoc
        pairs = []
        for i in range(k):
            for j in range(i + 1, k):
                pairs.append((labels[i], labels[j], arrays[i], arrays[j]))
        if primary == "one-way ANOVA" and hasattr(sps, "tukey_hsd"):
            tk = sps.tukey_hsd(*arrays)
            ps = [float(tk.pvalue[i][j]) for i in range(k) for j in range(i + 1, k)]
            adj = holm(ps)
            for (la, lb, a, b), p, ph in zip(pairs, ps, adj):
                out["posthoc"].append({"group_a": la, "group_b": lb, "test": "Tukey HSD", "mean_diff": float(a.mean() - b.mean()), "p_raw": p, "p_holm": ph, "significant_holm": bool(ph < alpha)})
        else:
            ps = []
            for la, lb, a, b in pairs:
                if sps is not None:
                    try:
                        u = sps.mannwhitneyu(a, b, alternative="two-sided")
                        ps.append((la, lb, a, b, float(u.statistic), float(u.pvalue), "Mann–Whitney U", "U"))
                    except Exception as e:
                        ctx.anomaly("run_failure", f"posthoc {la}-{lb}", str(e))
                else:
                    ps.append((la, lb, a, b, float(abs(a.mean() - b.mean())), perm_two(a, b, seed=ctx.seed), "permutation (mean diff)", "|Δmean|"))
            adj = holm([x[5] for x in ps])
            for (la, lb, a, b, st, p, tn, sn), ph in zip(ps, adj):
                out["posthoc"].append({"group_a": la, "group_b": lb, "test": tn, "stat_name": sn, "stat": st, "mean_diff": float(a.mean() - b.mean()), "p_raw": p, "p_holm": ph, "significant_holm": bool(ph < alpha)})
    for t in T:
        t["is_primary"] = t["test"] == primary
    out["tests"] = T
    prim = next((t for t in T if t["is_primary"]), T[0])
    out["primary"] = dict(prim, selection_reason=reason)
    return out


def analyze(ctx, plan, df, roles):
    alpha = float(plan["stats"].get("alpha", 0.05))
    lang = plan["_lang"]
    num_cols = [c for c in df.columns if is_num(df[c]) and not str(c).startswith("_") and c != roles["id"] and c != roles["group"]]
    S = {"alpha": alpha, "target": roles["target"], "group": roles["group"], "numeric_columns": num_cols, "tests": [], "posthoc": [], "assumptions": [], "correlations": [], "categorical_tests": [], "primary_findings": []}
    desc = describe_numeric(df, num_cols) if num_cols else pd.DataFrame()
    desc.to_csv(ctx.out / "descriptive.csv", index=False, encoding="utf-8")
    S["descriptive"] = "descriptive.csv"
    if roles["group"] and roles["group"] in df.columns and num_cols:
        g = df.groupby(roles["group"], observed=True)
        by = g[num_cols].agg(["count", "mean", "std", "median"]).reset_index()
        by.columns = ["_".join([str(x) for x in c if x]) if isinstance(c, tuple) else str(c) for c in by.columns]
        by.to_csv(ctx.out / "descriptive_by_group.csv", index=False, encoding="utf-8")
        S["descriptive_by_group"] = "descriptive_by_group.csv"
    if roles["group"] and roles["target"]:
        cmp = compare_groups(ctx, plan, df, roles["group"], roles["target"], alpha, lang)
        S["tests"] = cmp["tests"]
        S["posthoc"] = cmp["posthoc"]
        S["assumptions"] = cmp["assumptions"]
        S["group_comparison"] = {"group": cmp["group"], "target": cmp["target"], "k": cmp["k"], "n": cmp["n"], "group_n": cmp["group_n"]}
        if cmp["primary"]:
            p = cmp["primary"]
            sig = p["p"] == p["p"] and p["p"] < alpha
            df_txt = f", df={p['df1']},{p['df2']}" if p.get("df1") is not None and p.get("df2") is not None else ""
            if lang == "zh":
                txt = f"按 {cmp['group']} 分组比较 {cmp['target']}：{p['test']}（{p['stat_name']}={fmt(p['stat'])}, p={fmt(p['p'])}, n={cmp['n']}{df_txt}），{'检出' if sig else '未检出'}显著差异（α={alpha}）；效应量 {p['effect']}={fmt(p['effect_value'])}。"
            else:
                txt = f"{cmp['target']} by {cmp['group']}: {p['test']} ({p['stat_name']}={fmt(p['stat'])}, p={fmt(p['p'])}, n={cmp['n']}{df_txt}); {'significant' if sig else 'no significant'} difference at α={alpha}; effect size {p['effect']}={fmt(p['effect_value'])}."
            S["primary_findings"].append({"claim": txt, "source": "stats.json#/tests", "numbers": {"stat": p["stat"], "p": p["p"], "effect": p["effect_value"]}})
            gm = df.groupby(cmp["group"], observed=True)[cmp["target"]].agg(["count", "mean", "std"]).sort_values("mean", ascending=False)
            for gname, row in gm.iterrows():
                S["primary_findings"].append({"claim": (f"组 {gname}: n={int(row['count'])}, 均值={fmt(row['mean'])}, 标准差={fmt(row['std'])}" if lang == "zh" else f"Group {gname}: n={int(row['count'])}, mean={fmt(row['mean'])}, sd={fmt(row['std'])}"), "source": "descriptive_by_group.csv", "numbers": {"n": int(row["count"]), "mean": row["mean"], "sd": row["std"]}})
            if cmp["posthoc"]:
                sigp = [ph for ph in cmp["posthoc"] if ph.get("significant_holm")]
                S["primary_findings"].append({"claim": (f"多重比较（Holm 校正）后显著的两两对比 {len(sigp)}/{len(cmp['posthoc'])} 组" if lang == "zh" else f"Holm-adjusted significant pairwise comparisons: {len(sigp)}/{len(cmp['posthoc'])}"), "source": "posthoc.csv", "numbers": {"significant_pairs": len(sigp)}})
    elif roles["group"] and not roles["target"]:
        ctx.notes.append("group column present but no numeric target; only descriptive statistics computed")
    # paired columns
    for a, b in plan["stats"].get("pairs", []) or []:
        if a in df.columns and b in df.columns and is_num(df[a]) and is_num(df[b]):
            sub = df[[a, b]].dropna()
            if len(sub) >= 3:
                row = {"comparison": f"{a} vs {b}", "test": "paired columns", "n": int(len(sub))}
                try:
                    r, p = sps.pearsonr(sub[a], sub[b])
                    row.update({"pearson_r": float(r), "pearson_p": float(p)})
                    t = sps.ttest_rel(sub[a], sub[b])
                    row.update({"paired_t": float(t.statistic), "paired_t_p": float(t.pvalue)})
                except Exception as e:
                    row["error"] = str(e)
                S["tests"].append(row)
    # correlations
    if plan["stats"].get("correlations", True) and len(num_cols) >= 2 and len(num_cols) <= 30:
        rows = []
        for i in range(len(num_cols)):
            for j in range(i + 1, len(num_cols)):
                a, b = num_cols[i], num_cols[j]
                sub = df[[a, b]].dropna()
                if len(sub) < 3:
                    continue
                row = {"var_a": a, "var_b": b, "n": int(len(sub))}
                try:
                    r, p = sps.pearsonr(sub[a], sub[b])
                    rs, ps = sps.spearmanr(sub[a], sub[b])
                    row.update({"pearson_r": float(r), "pearson_p": float(p), "spearman_r": float(rs), "spearman_p": float(ps)})
                except Exception as e:
                    row["error"] = str(e)
                rows.append(row)
        adj = holm([r.get("pearson_p", float("nan")) for r in rows])
        for r, ph in zip(rows, adj):
            r["pearson_p_holm"] = ph
        if rows:
            corr = pd.DataFrame(rows).sort_values("pearson_r", key=lambda s: s.abs(), ascending=False)
            corr.to_csv(ctx.out / "correlations.csv", index=False, encoding="utf-8")
            S["correlations"] = "correlations.csv"
            top = corr.iloc[0]
            if top["pearson_r"] == top["pearson_r"]:
                S["primary_findings"].append({"claim": (f"最强线性相关：{top['var_a']} 与 {top['var_b']}，Pearson r={fmt(top['pearson_r'])}（p={fmt(top['pearson_p'])}, n={int(top['n'])}）" if lang == "zh" else f"Strongest linear correlation: {top['var_a']} vs {top['var_b']}, Pearson r={fmt(top['pearson_r'])} (p={fmt(top['pearson_p'])}, n={int(top['n'])})"), "source": "correlations.csv", "numbers": {"r": top["pearson_r"], "p": top["pearson_p"]}})
    # categorical association
    cat_cols = [c for c in df.columns if c != roles["group"] and not str(c).startswith("_") and c != roles["id"] and not is_num(df[c]) and is_cat(df[c])]
    if roles["group"] and cat_cols and sps is not None:
        for c in cat_cols[:3]:
            try:
                ct = pd.crosstab(df[roles["group"]], df[c])
                if ct.shape[0] > 1 and ct.shape[1] > 1:
                    chi2, p, dof, _ = sps.chi2_contingency(ct)
                    n = ct.values.sum()
                    v = math.sqrt(chi2 / (n * (min(ct.shape) - 1))) if n > 0 else float("nan")
                    S["categorical_tests"].append({"group": roles["group"], "column": c, "test": "chi-square", "stat": float(chi2), "p": float(p), "dof": int(dof), "cramers_v": float(v), "n": int(n)})
            except Exception as e:
                ctx.anomaly("run_failure", f"chi2 {c}", str(e))
    # tables
    if S["tests"]:
        pd.DataFrame(S["tests"]).to_csv(ctx.out / "tests.csv", index=False, encoding="utf-8")
    if S["posthoc"]:
        pd.DataFrame(S["posthoc"]).to_csv(ctx.out / "posthoc.csv", index=False, encoding="utf-8")
    # caveats
    if S["assumptions"]:
        bad = [a for a in S["assumptions"] if a.get("p") == a.get("p") and a["p"] <= alpha]
        if bad:
            ctx.uncertainty.append({"scope": "statistical assumptions", "detail": "assumptions not met: " + "; ".join(f"{a['test']} p={fmt(a['p'])}" for a in bad), "impact": "test selection followed the decision rule in references/statistics.md; see stats.json"})
    if len(S["posthoc"]) > 1:
        ctx.uncertainty.append({"scope": "multiple comparisons", "detail": f"{len(S['posthoc'])} pairwise tests; Holm-adjusted p-values reported", "impact": "use p_holm for decisions"})
    if scipy is None:
        ctx.uncertainty.append({"scope": "software", "detail": "scipy unavailable; p-values come from permutation tests (5000 permutations, seed=0)", "impact": "slightly different p-values across runs with other seeds"})
    dump_json(S, ctx.out / "stats.json")
    return S


# ----------------------------------------------------------------------------- figures
def pick_cjk_font():
    try:
        from matplotlib import font_manager
        names = {f.name for f in font_manager.fontManager.ttflist}
        for cand in ("Microsoft YaHei", "SimHei", "Noto Sans CJK SC", "Source Han Sans SC", "PingFang SC", "WenQuanYi Micro Hei", "Arial Unicode MS"):
            if cand in names:
                matplotlib.rcParams["font.sans-serif"] = [cand] + [f for f in matplotlib.rcParams["font.sans-serif"] if f != cand]
                return cand
    except Exception:
        pass
    return None


def save_fig(ctx, fig, name):
    png = ctx.fig_dir / f"{name}.png"
    pdf = ctx.fig_dir / f"{name}.pdf"
    fig.savefig(png, dpi=int(ctx.dpi), bbox_inches="tight")
    fig.savefig(pdf, bbox_inches="tight")
    plt.close(fig)
    return f"figures/{name}.png", f"figures/{name}.pdf"


def make_figures(ctx, plan, df, roles, S):
    figs = []
    if plt is None:
        ctx.anomaly("run_failure", "figures", "matplotlib unavailable", "report proceeds without figures", "warning")
        return figs
    pick_cjk_font()
    plt.rcParams["axes.unicode_minus"] = False
    mx = int(plan["figures"].get("max", 6))
    rng = np.random.default_rng(ctx.seed)
    tgt, grp = roles["target"], roles["group"]
    num_cols = [c for c in df.columns if is_num(df[c]) and not str(c).startswith("_") and c != roles["id"] and c != grp]
    # 1 group comparison
    if grp and tgt and len(figs) < mx:
        sub = df[[grp, tgt]].dropna()
        groups = list(sub.groupby(grp, observed=True))
        data = [s[tgt].astype(float).to_numpy() for _, s in groups]
        labels = [str(g) for g, _ in groups]
        fig, ax = plt.subplots(figsize=(max(4, 1.2 * len(groups) + 2), 4))
        import inspect
        bp_kwargs = {}
        bp_params = inspect.signature(ax.boxplot).parameters
        if "tick_labels" in bp_params:
            bp_kwargs["tick_labels"] = labels
        elif "labels" in bp_params:
            bp_kwargs["labels"] = labels
        bp = ax.boxplot(data, showfliers=False, patch_artist=True, **bp_kwargs)
        if not bp_kwargs:
            ax.set_xticklabels(labels)
        for patch in bp["boxes"]:
            patch.set_facecolor("#9ecae1")
            patch.set_alpha(0.7)
        for i, d in enumerate(data):
            x = rng.normal(i + 1, 0.06, size=len(d))
            ax.scatter(x, d, s=8, color="#1f4e79", alpha=0.4, linewidths=0)
            ax.scatter([i + 1], [np.mean(d)], marker="D", color="#d62728", zorder=5, s=30)
        ax.set_xlabel(grp)
        ax.set_ylabel(tgt)
        ax.set_title(f"{tgt} by {grp} (box = IQR, whiskers = 1.5×IQR, ◆ = mean, dots = observations)", fontsize=10)
        ax.grid(axis="y", alpha=0.3)
        png, pdf = save_fig(ctx, fig, "fig1_group_comparison")
        figs.append({"png": png, "pdf": pdf, "type": "box+strip", "x": grp, "y": tgt, "aggregation": "raw observations per group", "error_representation": "box=IQR, whiskers=1.5×IQR, mean marker", "n": int(len(sub)), "caption": (f"图1 各 {grp} 组的 {tgt} 分布（每点一个观测，箱体为四分位距，菱形为均值）" if plan["_lang"] == "zh" else f"Figure 1. Distribution of {tgt} by {grp} (one dot per observation; box = IQR; diamond = mean)")})
    # 2 histograms of key numeric columns
    hist_cols = ([tgt] if tgt else []) + [c for c in num_cols if c != tgt]
    for c in hist_cols[:2]:
        if len(figs) >= mx:
            break
        s = df[c].dropna().astype(float)
        if len(s) < 2:
            continue
        fig, ax = plt.subplots(figsize=(5, 3.5))
        bins = np.histogram_bin_edges(s.to_numpy(), bins="auto")
        ax.hist(s, bins=bins, color="#6baed6", edgecolor="white")
        ax.axvline(float(s.mean()), color="#d62728", ls="--", lw=1, label=f"mean={fmt(s.mean(), 3)}")
        ax.axvline(float(s.median()), color="#2ca02c", ls=":", lw=1.2, label=f"median={fmt(s.median(), 3)}")
        ax.set_xlabel(c)
        ax.set_ylabel("count")
        ax.set_title(f"Histogram of {c} (n={len(s)})", fontsize=10)
        ax.legend(fontsize=8)
        png, pdf = save_fig(ctx, fig, f"fig{len(figs) + 1}_hist_{norm_name(c)[:30]}")
        figs.append({"png": png, "pdf": pdf, "type": "histogram", "x": c, "aggregation": f"counts in {len(bins) - 1} equal-width bins", "error_representation": "none", "n": int(len(s)), "caption": (f"图{len(figs) + 1} {c} 的分布直方图（虚线均值，点线中位数）" if plan["_lang"] == "zh" else f"Figure {len(figs) + 1}. Histogram of {c} (dashed = mean, dotted = median)")})
    # 3 scatter of the strongest correlation
    if len(num_cols) >= 2 and len(figs) < mx and S.get("correlations"):
        try:
            corr = pd.read_csv(ctx.out / "correlations.csv")
            top = corr.iloc[0]
            a, b = top["var_a"], top["var_b"]
            sub = df[[a, b]].dropna()
            fig, ax = plt.subplots(figsize=(5, 3.8))
            ax.scatter(sub[a], sub[b], s=10, color="#1f4e79", alpha=0.5, linewidths=0)
            if len(sub) >= 2:
                k, b0 = np.polyfit(sub[a].astype(float), sub[b].astype(float), 1)
                xs = np.linspace(float(sub[a].min()), float(sub[a].max()), 50)
                ax.plot(xs, k * xs + b0, color="#d62728", lw=1.2, label=f"OLS slope={fmt(k, 3)}; r={fmt(top['pearson_r'], 3)}")
                ax.legend(fontsize=8)
            ax.set_xlabel(a)
            ax.set_ylabel(b)
            ax.set_title(f"{a} vs {b} (n={len(sub)})", fontsize=10)
            png, pdf = save_fig(ctx, fig, f"fig{len(figs) + 1}_scatter")
            figs.append({"png": png, "pdf": pdf, "type": "scatter+OLS", "x": a, "y": b, "aggregation": "raw observations", "error_representation": "none (OLS line drawn, no CI band)", "n": int(len(sub)), "caption": (f"图{len(figs) + 1} {a} 与 {b} 的散点图及最小二乘直线" if plan["_lang"] == "zh" else f"Figure {len(figs) + 1}. Scatter of {a} vs {b} with least-squares line")})
        except Exception as e:
            ctx.anomaly("run_failure", "scatter figure", str(e))
    # 4 correlation heatmap
    if 2 <= len(num_cols) <= 14 and len(figs) < mx:
        corr = df[num_cols].corr(method="pearson")
        fig, ax = plt.subplots(figsize=(0.6 * len(num_cols) + 2, 0.6 * len(num_cols) + 2))
        im = ax.imshow(corr.to_numpy(), cmap="coolwarm", vmin=-1, vmax=1)
        ax.set_xticks(range(len(num_cols)))
        ax.set_yticks(range(len(num_cols)))
        ax.set_xticklabels(num_cols, rotation=60, ha="right", fontsize=7)
        ax.set_yticklabels(num_cols, fontsize=7)
        if len(num_cols) <= 10:
            for i in range(len(num_cols)):
                for j in range(len(num_cols)):
                    ax.text(j, i, fmt(corr.iloc[i, j], 2), ha="center", va="center", fontsize=6)
        fig.colorbar(im, ax=ax, shrink=0.8, label="Pearson r")
        ax.set_title("Correlation matrix (Pearson, pairwise complete observations)", fontsize=9)
        png, pdf = save_fig(ctx, fig, f"fig{len(figs) + 1}_correlation")
        figs.append({"png": png, "pdf": pdf, "type": "correlation heatmap", "x": num_cols, "aggregation": "pairwise complete Pearson r", "error_representation": "none", "n": int(len(df)), "caption": (f"图{len(figs) + 1} 数值变量 Pearson 相关矩阵" if plan["_lang"] == "zh" else f"Figure {len(figs) + 1}. Pearson correlation matrix of numeric variables")})
    # 5 bar chart of a categorical column
    if grp and len(figs) < mx:
        vc = df[grp].astype(str).value_counts()
        fig, ax = plt.subplots(figsize=(max(3.5, 0.7 * len(vc) + 2), 3.5))
        ax.bar(vc.index.astype(str), vc.values, color="#6baed6")
        for i, v in enumerate(vc.values):
            ax.text(i, v, str(int(v)), ha="center", va="bottom", fontsize=8)
        ax.set_ylim(0, max(vc.values) * 1.15 if len(vc) else 1)
        ax.set_ylabel("count")
        ax.set_title(f"Observations per {grp} (total n={int(vc.sum())})", fontsize=10)
        png, pdf = save_fig(ctx, fig, f"fig{len(figs) + 1}_counts")
        figs.append({"png": png, "pdf": pdf, "type": "bar (counts)", "x": grp, "aggregation": "row counts per category", "error_representation": "none", "n": int(vc.sum()), "caption": (f"图{len(figs) + 1} 各 {grp} 组的样本量" if plan["_lang"] == "zh" else f"Figure {len(figs) + 1}. Number of observations per {grp}")})
    dump_json(figs, ctx.out / "figures.json")
    return figs


# ----------------------------------------------------------------------------- report
LABELS = {
    "zh": {"title_suffix": "多步骤数据分析报告", "status": {"complete": "完成", "partial": "部分完成", "failed": "失败"}, "sec_task": "任务与输入", "sec_data": "字段对齐与数据概况", "sec_clean": "清洗规则与影响", "sec_stats": "统计方法与前提检验", "sec_results": "结果", "sec_figs": "图表", "sec_anom": "异常与不确定性", "sec_ans": "对任务问题的回答", "sec_repro": "复现说明", "raw": "原始数据", "rows": "行", "cols": "列", "cleaned": "清洗后", "target": "目标变量", "group": "分组变量", "id": "主键", "roles_note": "角色来源", "conservation": "行数守恒", "command": "命令", "env": "环境", "artifacts": "产物", "no_anom": "未记录到异常。", "no_unc": "未记录到额外的不确定性说明。", "none": "无"},
    "en": {"title_suffix": "multi-step data analysis report", "status": {"complete": "complete", "partial": "partial", "failed": "failed"}, "sec_task": "Task and inputs", "sec_data": "Field alignment and data overview", "sec_clean": "Cleaning rules and their effect", "sec_stats": "Statistical methods and assumption checks", "sec_results": "Results", "sec_figs": "Figures", "sec_anom": "Anomalies and uncertainty", "sec_ans": "Answers to the task questions", "sec_repro": "Reproduction", "raw": "Raw data", "rows": "rows", "cols": "columns", "cleaned": "after cleaning", "target": "target", "group": "grouping variable", "id": "primary key", "roles_note": "roles", "conservation": "Row conservation", "command": "Command", "env": "Environment", "artifacts": "Artifacts", "no_anom": "No anomalies recorded.", "no_unc": "No additional uncertainty notes.", "none": "none"},
}


def render_report(ctx, plan, case, case_path, roles, align_info, clean_info, S, figs, canonical, status):
    lang = plan["_lang"]
    L = LABELS[lang]
    numbers = []

    def reg(key, value, source):
        numbers.append({"key": key, "value": value, "source": source})

    task_text = ""
    if isinstance(case, dict):
        t = deep_get(case, ["task", "instructions", "instruction", "prompt", "description", "task_description", "question", "questions"])
        if isinstance(t, (list, tuple)):
            task_text = "\n".join(f"- {x}" for x in t)
        elif t is not None:
            task_text = str(t)
    if not task_text and case_path:
        tm = Path(case_path).parent / "task.md"
        if tm.exists():
            task_text = tm.read_text(encoding="utf-8", errors="replace")
    task_text = task_text.strip()[:6000] or "_（案例文件中未找到任务描述）_" if lang == "zh" else task_text.strip()[:6000] or "_(no task text found in the case file)_"
    title = plan["report"].get("title") or f"{canonical['case_id']} · {L['title_suffix']}"
    # tables
    files_tbl = pd.DataFrame([{"file": Path(r["path"]).name, "role": r.get("role"), "kind": r.get("kind"), "table": r.get("table", ""), "rows": r.get("rows", ""), "cols": len(r.get("columns", [])) if r.get("columns") else "", "encoding": r.get("encoding", ""), "sep": r.get("separator", "") if r.get("kind") == "csv" else ""} for r in ctx.inputs])
    fm = pd.DataFrame([{"field": f["field"], "column": f["column"] or L["none"], "match": f["match"], "type": f.get("type") or "", "unit": f.get("unit") or ""} for f in align_info["fieldmap"]]) if align_info["fieldmap"] else None
    ledger = pd.DataFrame([{"step": s["step"], "rule": s["rule"], "rows_before": s["rows_before"], "rows_after": s["rows_after"], "rows_removed": s["rows_removed"] or 0, "cells_changed": s["cells_changed"] if s["cells_changed"] is not None else ""} for s in ctx.ledger if s["step"].startswith(("drop", "impute", "sentinel", "constraint", "flag", "keep", "rename"))])
    assumptions = pd.DataFrame([{k: v for k, v in a.items() if k in ("test", "scope", "stat", "p", "n")} for a in S.get("assumptions", [])]) if S.get("assumptions") else None
    tests = pd.DataFrame([{k: v for k, v in t.items() if k in ("comparison", "test", "stat_name", "stat", "p", "effect", "effect_value", "is_primary")} for t in S.get("tests", [])]) if S.get("tests") else None
    posthoc = pd.DataFrame([{k: v for k, v in p.items() if k in ("group_a", "group_b", "test", "mean_diff", "p_raw", "p_holm", "significant_holm")} for p in S.get("posthoc", [])]) if S.get("posthoc") else None
    desc = pd.read_csv(ctx.out / "descriptive.csv") if (ctx.out / "descriptive.csv").exists() else None
    if desc is not None:
        desc = desc[["variable", "n", "missing", "mean", "sd", "median", "q1", "q3", "min", "max"]]
    anom = pd.DataFrame([{"type": a["type"], "scope": a["scope"], "detail": a["detail"][:160], "action": a["action"][:80]} for a in ctx.anomalies])
    roles_txt = ", ".join(f"{L['target']}=`{roles['target']}`" if roles["target"] else "", ) if False else ", ".join(x for x in [f"{L['target']}=`{roles['target']}`" if roles["target"] else "", f"{L['group']}=`{roles['group']}`" if roles["group"] else "", f"{L['id']}=`{roles['id']}`" if roles["id"] else ""] if x) or L["none"]
    if align_info["roles_inferred"]:
        roles_txt += f"（{L['roles_note']}: {', '.join(align_info['roles_inferred'])}）" if lang == "zh" else f" ({L['roles_note']}: {', '.join(align_info['roles_inferred'])})"
    cons = f"{L['raw']} {clean_info['n_rows_raw']} {L['rows']} = {L['cleaned']} {clean_info['n_rows_clean']} {L['rows']} + 移除 {clean_info['n_rows_removed']} {L['rows']}" if lang == "zh" else f"{L['raw']} {clean_info['n_rows_raw']} {L['rows']} = {L['cleaned']} {clean_info['n_rows_clean']} {L['rows']} + removed {clean_info['n_rows_removed']} {L['rows']}"
    for k, v in (("n_raw", clean_info["n_rows_raw"]), ("n_clean", clean_info["n_rows_clean"]), ("n_removed", clean_info["n_rows_removed"])):
        reg(k, v, "cleaning_ledger.json")
    findings = "\n".join(f"- {f['claim']}" for f in S.get("primary_findings", [])) or ("_尚未生成自动结论（无分组比较或统计被禁用）。_" if lang == "zh" else "_No automatic findings (no group comparison or statistics disabled)._")
    for f in S.get("primary_findings", []):
        for k, v in f.get("numbers", {}).items():
            reg(f"{f['source']}:{k}", v, f["source"])
    figs_md = "\n\n".join(f"![{f['caption']}]({f['png']})\n\n*{f['caption']}* — 类型：{f['type']}；x：{f['x'] if isinstance(f['x'], str) else ', '.join(f['x'])}；y：{f.get('y', '—')}；聚合：{f['aggregation']}；误差表示：{f['error_representation']}；n={f['n']}。可编辑版本：`{f['pdf']}`" if lang == "zh" else f"![{f['caption']}]({f['png']})\n\n*{f['caption']}* — type: {f['type']}; x: {f['x'] if isinstance(f['x'], str) else ', '.join(f['x'])}; y: {f.get('y', '—')}; aggregation: {f['aggregation']}; error representation: {f['error_representation']}; n={f['n']}. Editable version: `{f['pdf']}`" for f in figs) or (L["none"] if lang == "en" else "无（图表被禁用或无法生成）。")
    anom_md = df_to_md(anom) if len(anom) else L["no_anom"]
    unc_md = "\n".join(f"- **{u['scope']}**：{u['detail']}（影响：{u.get('impact', '')}）" if lang == "zh" else f"- **{u['scope']}**: {u['detail']} (impact: {u.get('impact', '')})" for u in ctx.uncertainty) or L["no_unc"]
    answers = plan["report"].get("answers") or []
    auto_ans = "\n".join(f"{i + 1}. {f['claim']}" for i, f in enumerate(S.get("primary_findings", [])[:3]))
    ans_md = "\n\n".join(f"{i + 1}. {a}" for i, a in enumerate(answers)) or ((auto_ans + ("\n\n_（以上为引擎根据 stats.json 自动生成的主结论；代理未另写回答。）_" if lang == "zh" else "\n\n_(Automatic findings generated from stats.json; the agent did not add a separate answer.)_")) if auto_ans else ("_未提供；统计被禁用。_" if lang == "zh" else "_Not provided; statistics disabled._"))
    cmd = canonical["evidence"]["command"]
    env = canonical["evidence"]["environment_versions"]
    env_txt = f"Python {env['python']}; numpy {env['numpy']}; pandas {env['pandas']}; scipy {env['scipy']}; matplotlib {env['matplotlib']}"
    arts = ", ".join(canonical["evidence"]["artifacts"])
    parts = [
        f"# {title}",
        "",
        f"- {('案例编号' if lang == 'zh' else 'Case ID')}: `{canonical['case_id']}`",
        f"- {('运行状态' if lang == 'zh' else 'Status')}: **{status}** ({STATUS_LABEL_TOKEN})",
        f"- {('生成时间' if lang == 'zh' else 'Generated')}: {now_iso()}",
        f"- {('分析引擎' if lang == 'zh' else 'Engine')}: {SKILL_NAME} v{SKILL_VERSION}",
        "",
        f"## 1. {L['sec_task']}",
        task_text,
        "",
        df_to_md(files_tbl),
        "",
        f"## 2. {L['sec_data']}",
        (f"{L['raw']} {clean_info['n_rows_raw']} {L['rows']} × {align_info['n_cols_raw']} {L['cols']}；{L['cleaned']} {clean_info['n_rows_clean']} {L['rows']} × {len(canonical['results']['columns_clean'])} {L['cols']}（含 _outlier_/_was_missing_ 标记列）。" if lang == "zh" else f"Raw data {clean_info['n_rows_raw']} {L['rows']} × {align_info['n_cols_raw']} {L['cols']}; {L['cleaned']} {clean_info['n_rows_clean']} {L['rows']} × {len(canonical['results']['columns_clean'])} {L['cols']} (including _outlier_/_was_missing_ flag columns)."),
        "",
        f"{roles_txt}",
        "",
        df_to_md(fm, max_rows=60) if fm is not None else L["none"],
        "",
        f"## 3. {L['sec_clean']}",
        (f"{L['conservation']}：{cons}。" if lang == "zh" else f"{L['conservation']}: {cons}."),
        "",
        df_to_md(ledger, max_rows=60),
        "",
        (f"缺失值明细见 `missing_values.csv`；被剔除的列：{', '.join(clean_info['dropped_columns']) or L['none']}；插补记录：{len(clean_info['imputed'])} 列。异常值策略：`{clean_info['policy']}`（标记列 `_outlier_<col>`，默认不移除）。" if lang == "zh" else f"Missing-value details in `missing_values.csv`; dropped columns: {', '.join(clean_info['dropped_columns']) or L['none']}; imputed columns: {len(clean_info['imputed'])}. Outlier policy: `{clean_info['policy']}` (flag columns `_outlier_<col>`, rows kept by default)."),
        "",
        f"## 4. {L['sec_stats']}",
        (f"检验选择规则：对分组均值残差做正态性检验，对方差做 Levene 检验；残差正态且方差相等/样本均衡时用参数检验（t / ANOVA），否则用秩检验（Mann–Whitney U / Kruskal–Wallis）；两两比较用 Holm 校正。α = {S.get('alpha', 0.05)}。" if lang == "zh" else f"Test selection: residuals of group means are checked for normality, variances with Levene; parametric tests (t / ANOVA) when residuals are normal and variances are equal or groups balanced, otherwise rank tests (Mann–Whitney U / Kruskal–Wallis); pairwise comparisons are Holm-adjusted. α = {S.get('alpha', 0.05)}."),
        "",
        df_to_md(assumptions) if assumptions is not None else (f"{L['sec_stats']}：{L['none']}" if lang == "zh" else f"{L['sec_stats']}: {L['none']}"),
        "",
        f"## 5. {L['sec_results']}",
        findings,
        "",
        f"**{('分组比较' if lang == 'zh' else 'Group comparison')}**",
        "",
        df_to_md(tests) if tests is not None else L["none"],
        "",
        f"**{('两两比较（Holm 校正）' if lang == 'zh' else 'Pairwise comparisons (Holm-adjusted)')}**",
        "",
        df_to_md(posthoc) if posthoc is not None else L["none"],
        "",
        f"**{('描述统计' if lang == 'zh' else 'Descriptive statistics')}**",
        "",
        df_to_md(desc) if desc is not None else L["none"],
        "",
        f"## 6. {L['sec_figs']}",
        figs_md,
        "",
        f"## 7. {L['sec_anom']}",
        anom_md,
        "",
        unc_md,
        "",
        f"## 8. {L['sec_ans']}",
        ans_md,
        "",
        f"## 9. {L['sec_repro']}",
        f"- {L['command']}: `{cmd}`",
        f"- {L['env']}: {env_txt}",
        f"- {L['artifacts']}: {arts}",
        f"- {('完整台账与日志' if lang == 'zh' else 'Ledger and log')}: `cleaning_ledger.json`, `stats.json`, `figures.json`, `report_numbers.json`, `environment.json`, `{canonical['evidence']['log']}`",
    ]
    text = "\n".join(parts) + "\n"
    (ctx.out / "report.md").write_text(text, encoding="utf-8")
    dump_json(numbers, ctx.out / "report_numbers.json")
    return text, numbers


# ----------------------------------------------------------------------------- result
CONTRACT_HEURISTICS = [
    (r"case[_ ]?id|^id$", "case_id"),
    (r"^run[_ ]?status$|^state$", "run_status"),
    (r"^status$", "status"),
    (r"uncertain|limitation|caveat", "uncertainty"),
    (r"anomal|issue|exception|warning|error|quality|missing", "anomalies"),
    (r"change[_ ]?record|version|history|changelog", "change_records"),
    (r"environment|runtime|reproduc", "evidence.environment_versions"),
    (r"^code$|script|program|query|sql", "evidence.code"),
    (r"evidence|source|provenance|citation|reference", "evidence"),
    (r"clean", "results.cleaned_table"),
    (r"figure|plot|chart|visual", "results.figures"),
    (r"report", "results.report"),
    (r"finding|conclusion|answer|summary|interpretation", "results.statistics.primary_findings"),
    (r"descriptive", "results.statistics.descriptive"),
    (r"statistic|test|inference|p[_ ]?value", "results.statistics"),
    (r"^table$|dataset|^data$", "results.cleaned_table"),
    (r"^input|input[_ ]?id", "input"),
    (r"^result|^output|main", "results"),
]


def heuristic_contract_path(name):
    n = name.lower().strip()
    for pat, path in CONTRACT_HEURISTICS:
        if re.search(pat, n):
            return path
    return None


def resolve_path(d, path):
    cur = d
    for part in path.split("."):
        if isinstance(cur, dict) and part in cur:
            cur = cur[part]
        else:
            return None
    return cur


def is_empty_value(val):
    if val is None:
        return True
    if isinstance(val, str) and val.strip() == "":
        return True
    if isinstance(val, dict) and not val:
        return True
    return False  # an empty list is an explicit "none recorded", not a gap


def build_contract_result(canonical, contract, ctx):
    fields = contract.get("fields") or []
    mapped, unmapped = {}, []
    out = {}
    for name in fields:
        path = (contract.get("map") or {}).get(name) or heuristic_contract_path(name)
        val = resolve_path(canonical, path) if path else None
        if is_empty_value(val):
            if path:
                unmapped.append({"field": name, "reason": f"canonical path '{path}' is empty for this run"})
            else:
                unmapped.append({"field": name, "reason": "no mapping from the analysis outputs to this contract field"})
            val = {"status": "undetermined", "reason": unmapped[-1]["reason"]}
        else:
            mapped[name] = path
        out[name] = val
    extras = {k: v for k, v in canonical.items() if k not in out}
    if contract.get("additional_properties", True):
        out.update(extras)
        out["_contract"] = {"mode": contract.get("mode"), "required_fields": fields, "mapped": mapped, "unmapped": unmapped, "note": "contract fields are top-level; canonical keys follow when additional properties are allowed"}
    else:
        canonical["_contract"] = {"mode": contract.get("mode"), "required_fields": fields, "mapped": mapped, "unmapped": unmapped, "note": "strict schema: result.json holds only the declared fields; this full record is result_full.json"}
    out["case_id"] = canonical["case_id"]
    for u in unmapped:
        ctx.anomaly("undeterminable", u["field"], f"output_contract field could not be filled: {u['reason']}", "value set to status=undetermined; fill manually from case materials if possible", "warning")
    return out


def environment_versions():
    return {"python": platform.python_version(), "numpy": getattr(np, "__version__", "missing") if np else "missing", "pandas": getattr(pd, "__version__", "missing") if pd else "missing", "scipy": getattr(scipy, "__version__", "missing") if scipy else "missing", "matplotlib": getattr(matplotlib, "__version__", "missing") if "matplotlib" in globals() else "missing", "platform": platform.platform(), "skill": f"{SKILL_NAME} v{SKILL_VERSION}"}


def write_result(ctx, result, status):
    """Update status fields. Canonical bookkeeping keys are only added when the contract allows extra keys
    (strict JSON-schema contracts keep result.json to the declared fields; the full record goes to result_full.json)."""
    result["status"] = status
    strict = "_contract" not in result
    if not strict or "run_status" in result:
        result.setdefault("run_status", {})
        result["run_status"].update({"state": status, "finished_at": now_iso(), "duration_s": round(time.time() - ctx.t0, 2)})
    if not strict:
        result["anomalies"] = ctx.anomalies
        result["uncertainty"] = ctx.uncertainty
        result["change_records"] = ctx.ledger
        result["notes"] = ctx.notes
    dump_json(result, ctx.out / "result.json")


def skeleton(case_id):
    return {"case_id": case_id, "status": "running", "run_status": {"state": "running", "started_at": now_iso()}, "input": {}, "results": {}, "evidence": {}, "uncertainty": [], "anomalies": [], "change_records": [], "notes": []}


STATUS_TOKEN = "__STATUS_PLACEHOLDER__"
STATUS_LABEL_TOKEN = "__STATUS_LABEL_PLACEHOLDER__"


def build_canonical(ctx, plan, case_path, roles, align_info, clean_info, S, figs, report_text, numbers):
    cid = plan["case_id"]
    hard = [a for a in ctx.anomalies if a["severity"] == "error" and a["type"] in ("missing_material", "run_failure")]
    undet = [a for a in ctx.anomalies if a["type"] == "undeterminable" and a["severity"] != "info"]
    status = "failed" if hard and not clean_info.get("n_rows_clean") else ("partial" if (hard or undet) else "complete")
    artifacts = sorted(str(p.relative_to(ctx.out)).replace("\\", "/") for p in ctx.out.rglob("*") if p.is_file())
    command = f"python <skill>/scripts/run_analysis.py --case {case_path or '/input/case.json'} --config <plan.json> --out {ctx.out} --work {ctx.work}"
    canonical = {
        "case_id": cid,
        "status": status,
        "run_status": {"state": status, "engine": f"{SKILL_NAME} v{SKILL_VERSION}", "started_at": None, "duration_s": None},
        "input": {
            "case_json": str(case_path) if case_path else None,
            "task_md": (str(Path(case_path).parent / "task.md") if case_path and (Path(case_path).parent / "task.md").exists() else None),
            "data_files": [{k: v for k, v in r.items() if k not in ("columns",)} for r in ctx.inputs],
            "dictionary_fields": list((plan.get("dictionary") or {}).keys()),
            "target": roles["target"],
            "group": roles["group"],
            "id": roles["id"],
            "roles_inferred": align_info.get("roles_inferred", []),
        },
        "results": {
            "cleaned_table": "cleaned.csv",
            "n_rows_raw": clean_info["n_rows_raw"],
            "n_rows_clean": clean_info["n_rows_clean"],
            "n_rows_removed": clean_info["n_rows_removed"],
            "columns_clean": align_info.get("columns", []),
            "cleaning_ledger": "cleaning_ledger.json",
            "column_map": "column_map.json",
            "missing_values": "missing_values.csv",
            "statistics": {"stats": "stats.json", "descriptive": S.get("descriptive"), "descriptive_by_group": S.get("descriptive_by_group"), "tests": "tests.csv" if S.get("tests") else None, "posthoc": "posthoc.csv" if S.get("posthoc") else None, "correlations": S.get("correlations"), "primary_findings": S.get("primary_findings", []), "assumptions": S.get("assumptions", []), "group_comparison": S.get("group_comparison"), "alpha": S.get("alpha")},
            "figures": figs,
            "report": "report.md" if report_text else None,
            "report_numbers": "report_numbers.json" if numbers else None,
            "extra": [],
        },
        "evidence": {
            "sources": [{"path": r["path"], "sha256": r.get("sha256"), "bytes": r.get("bytes"), "role": r.get("role"), "table": r.get("table")} for r in ctx.inputs],
            "code": ["<skill>/scripts/run_analysis.py", "<skill>/scripts/selfcheck.py", "<skill>/scripts/sql_query.py"],
            "environment": "environment.json",
            "environment_versions": environment_versions(),
            "log": os.path.relpath(ctx.log_path, ctx.out).replace("\\", "/"),
            "command": command,
            "artifacts": artifacts,
        },
        "uncertainty": ctx.uncertainty,
        "anomalies": ctx.anomalies,
        "change_records": ctx.ledger,
        "notes": ctx.notes,
    }
    return canonical, status


# ----------------------------------------------------------------------------- main
def parse_args(argv=None):
    ap = argparse.ArgumentParser(description=f"{SKILL_NAME} engine v{SKILL_VERSION}: ingest → align → clean → stats → figures → report → result.json")
    ap.add_argument("--case", help="path to case.json (usually /input/case.json)")
    ap.add_argument("--config", help="plan.json written by the agent (see references/case_adapter.md)")
    ap.add_argument("--out", default="/app/output")
    ap.add_argument("--work", default=None)
    ap.add_argument("--data", action="append", help="data file (repeatable): csv/tsv/txt, sqlite, json, xlsx")
    ap.add_argument("--table", help="sqlite table to analyse")
    ap.add_argument("--query", help="SQL query for sqlite inputs (overrides --table)")
    ap.add_argument("--target", help="numeric outcome column")
    ap.add_argument("--group", help="grouping column")
    ap.add_argument("--id", help="primary key column")
    ap.add_argument("--plan-only", action="store_true", help="print the resolved plan and exit")
    ap.add_argument("--no-clean", action="store_true")
    ap.add_argument("--no-stats", action="store_true")
    ap.add_argument("--no-figures", action="store_true")
    ap.add_argument("--no-report", action="store_true")
    ap.add_argument("--outlier-policy", choices=["flag", "drop_target", "drop_any"])
    ap.add_argument("--missing-threshold", type=float)
    ap.add_argument("--no-impute", action="store_true")
    ap.add_argument("--language", choices=["auto", "zh", "en"])
    ap.add_argument("--answers", help="text file whose non-empty lines are the final answers for the report")
    ap.add_argument("--seed", type=int, default=0)
    return ap.parse_args(argv)


def main(argv=None):
    try:
        sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    except Exception:
        pass
    args = parse_args(argv)
    out_dir = Path(args.out)
    work_dir = Path(args.work) if args.work else (Path("/app/work") if str(out_dir).replace("\\", "/").rstrip("/") == "/app/output" else out_dir.parent / "work")
    ctx = None
    case = case_path = plan = roles = clean_info = S = figs = None
    result = None
    case_id = "unknown"
    try:
        ctx = Ctx(out_dir, work_dir, args.seed)
        ctx.dpi = 150
        case_path = Path(args.case) if args.case else None
        if case_path and case_path.exists():
            case = load_json(case_path)
            if not isinstance(case, dict):
                case = {"_value": case}
            cid = deep_get(case, ["case_id", "caseId", "id", "case"])
            case_id = str(cid) if cid else case_path.stem
        else:
            if case_path:
                ctx.anomaly("missing_material", str(case_path), "case.json not found", "run with explicit --data/--target/--group", "error")
        result = skeleton(case_id)
        write_result(ctx, result, "running")
        plan = build_plan(args, case, case_path, ctx)
        lang = plan["report"].get("language", "auto")
        if lang == "auto":
            txt = ""
            if isinstance(case, dict):
                t = deep_get(case, ["task", "instructions", "instruction", "prompt", "description", "task_description", "question", "questions"])
                txt = json.dumps(t, ensure_ascii=False) if t is not None else ""
            if not txt and case_path and (Path(case_path).parent / "task.md").exists():
                txt = (Path(case_path).parent / "task.md").read_text(encoding="utf-8", errors="replace")
            if not txt:
                txt = json.dumps(case, ensure_ascii=False) if case else ""
            cjk = len(re.findall(r"[\u4e00-\u9fff]", txt))
            latin = len(re.findall(r"[A-Za-z]", txt))
            lang = "zh" if cjk > 0 and cjk / max(1, cjk + latin) > 0.1 else "en"
        plan["_lang"] = lang if lang in ("zh", "en") else "en"
        if args.plan_only:
            print(json.dumps(plan_summary(plan, ctx), ensure_ascii=False, indent=2, default=to_builtin))
            write_result(ctx, result, "running")
            return 0
        if pd is None or np is None:
            raise EngineError("pandas/numpy are required but not importable")
        dump_json(environment_versions(), ctx.out / "environment.json")
        raw, primary_rec = ingest(ctx, plan)
        aligned, align_info = align_fields(ctx, plan, raw)
        roles = align_info["roles"]
        dump_json({"fieldmap": align_info["fieldmap"], "roles": roles, "roles_inferred": align_info["roles_inferred"], "coercions": align_info["coercions"], "dtypes": align_info["dtypes"]}, ctx.out / "column_map.json")
        if args.no_clean:
            clean_info = {"n_rows_raw": len(aligned), "n_rows_clean": len(aligned), "n_rows_removed": 0, "dropped_columns": [], "imputed": [], "outlier_counts": {}, "policy": "disabled", "missing_table": pd.DataFrame()}
            cleaned = aligned
            ctx.step("cleaning", "disabled by --no-clean", len(aligned), len(aligned))
        else:
            cleaned, clean_info = clean(ctx, plan, aligned, roles)
        cleaned.to_csv(ctx.out / "cleaned.csv", index=False, encoding="utf-8")
        dump_json(ctx.ledger, ctx.out / "cleaning_ledger.json")
        S = analyze(ctx, plan, cleaned, roles) if not args.no_stats else {"alpha": plan["stats"].get("alpha", 0.05), "tests": [], "posthoc": [], "assumptions": [], "primary_findings": []}
        ctx.dpi = int(plan["figures"].get("dpi", 150))
        figs = make_figures(ctx, plan, cleaned, roles, S) if (plan["figures"].get("enabled", True) and not args.no_figures) else []
        if args.no_report or not plan["report"].get("enabled", True):
            report_text, numbers = "", []
        else:
            pre, _ = build_canonical(ctx, plan, case_path, roles, align_info, clean_info, S, figs, "", [])
            report_text, numbers = render_report(ctx, plan, case, case_path, roles, align_info, clean_info, S, figs, pre, STATUS_TOKEN)
        canonical, status = build_canonical(ctx, plan, case_path, roles, align_info, clean_info, S, figs, report_text, numbers)
        result = build_contract_result(canonical, plan["_contract"], ctx)
        if report_text:
            status = canonical["status"]
            if [a for a in ctx.anomalies if a["type"] == "undeterminable" and a["severity"] != "info"]:
                status = "partial" if status != "failed" else status
            report_text = report_text.replace(STATUS_TOKEN, status).replace(STATUS_LABEL_TOKEN, LABELS[plan["_lang"]]["status"].get(status, status))
            (ctx.out / "report.md").write_text(report_text, encoding="utf-8")
        write_result(ctx, result, status)
        dump_json(canonical, ctx.work / "canonical_result.json")
        if "_contract" in canonical:
            dump_json(canonical, ctx.out / "result_full.json")
        dump_json(result, ctx.out / "result.json")
        summary = {
            "status": status,
            "case_id": case_id,
            "rows_raw": clean_info["n_rows_raw"],
            "rows_clean": clean_info["n_rows_clean"],
            "rows_removed": clean_info["n_rows_removed"],
            "target": roles["target"],
            "group": roles["group"],
            "roles_inferred": align_info["roles_inferred"],
            "primary_test": (next((t["test"] for t in S.get("tests", []) if t.get("is_primary")), None)) if S.get("tests") else None,
            "findings": [f["claim"] for f in S.get("primary_findings", [])][:6],
            "figures": len(figs),
            "anomalies": {k: sum(1 for a in ctx.anomalies if a["type"] == k) for k in ANOMALY_KINDS},
            "contract": {"fields": plan["_contract"]["fields"], "unmapped": [u["field"] for u in (result.get("_contract") or canonical.get("_contract") or {}).get("unmapped", [])]},
            "outputs": str(ctx.out),
            "report": str(ctx.out / "report.md") if report_text else None,
            "exit_hint": {"complete": 0, "partial": 2, "failed": 1}[status],
        }
        print("SUMMARY " + json.dumps(summary, ensure_ascii=False, default=to_builtin))
        return summary["exit_hint"]
    except Exception as e:
        tb = traceback.format_exc()
        if ctx:
            ctx.log(tb)
            ctx.anomaly("run_failure", "pipeline", f"{type(e).__name__}: {e}", "result.json written with status=failed; see run.log", "error")
        if result is None:
            result = skeleton(case_id)
        try:
            if ctx and plan is not None and plan.get("_contract"):
                result = build_contract_result(skeleton(case_id), plan["_contract"], ctx)
        except Exception as e3:  # pragma: no cover
            print(f"contract mapping during failure handling failed: {e3}", file=sys.stderr)
        try:
            if ctx:
                write_result(ctx, result, "failed")
        except Exception as e2:  # pragma: no cover
            print(f"could not write result.json: {e2}", file=sys.stderr)
        print("SUMMARY " + json.dumps({"status": "failed", "case_id": case_id, "error": f"{type(e).__name__}: {e}", "anomalies": ctx.anomalies if ctx else [], "outputs": str(ctx.out) if ctx else None}, ensure_ascii=False, default=to_builtin))
        return 1


if __name__ == "__main__":
    sys.exit(main())
