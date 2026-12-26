#!/usr/bin/env python
# -*- coding: utf-8 -*-
"""
selfcheck.py — verify that an analysis output directory is complete, internally consistent and
safe to submit. Exit 0 = no critical failure, 1 = at least one critical failure.

Checks
  C1  result.json exists and parses
  C2  case_id present and equal to the case's id
  C3  every output_contract field is present and filled (undetermined values are reported)
  C4  status is one of complete / partial / failed (failed is critical unless --allow-failed)
  C5  row conservation: raw = clean + removed, ledger sums match, cleaned.csv row count matches
  C6  listed statistics files exist and all p-values lie in [0, 1]
  C7  listed figures exist on disk
  C8  report.md exists and its numbers can be traced back to the result files (coverage warning)
  C9  anomaly records are well formed (type / scope / detail / action)
  C10 no credentials or API keys in any text artefact
"""
from __future__ import annotations

import argparse
import json
import math
import re
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
try:
    from run_analysis import extract_contract, load_json, deep_get  # noqa: E402
except Exception:  # pragma: no cover
    extract_contract = None

CREDENTIAL_PATTERNS = [r"asp_[A-Za-z0-9]{16,}", r"gh[pousr]_[A-Za-z0-9]{20,}", r"sk-[A-Za-z0-9]{20,}", r"Bearer\s+[A-Za-z0-9._-]{16,}", r"(?i)api[_-]?key\s*[:=]\s*\S{8,}", r"PLAYGROUND_TOKEN\s*=\s*\S+"]
TEXT_EXT = {".json", ".md", ".txt", ".csv", ".log", ".py", ".yaml", ".yml", ".sql", ".tsv"}
NUM_RE = re.compile(r"(?<![\w.])-?\d+(?:\.\d+)?(?:[eE][+-]?\d+)?")


def floats_in_text(text):
    out = set()
    for m in NUM_RE.finditer(text):
        tok = m.group(0)
        if "." not in tok and len(tok.lstrip("-")) < 4:
            continue
        try:
            out.add(float(tok))
        except ValueError:
            pass
    return out


def close(a, b, rel=1e-2, abs_tol=1e-9):
    return math.isclose(a, b, rel_tol=rel, abs_tol=abs_tol)


def main(argv=None):
    ap = argparse.ArgumentParser(description="self-check for multistep-scientific-data-analysis outputs")
    ap.add_argument("--case", help="case.json used for the run (optional)")
    ap.add_argument("--out", required=True, help="output directory containing result.json")
    ap.add_argument("--allow-failed", action="store_true")
    ap.add_argument("--json", action="store_true", help="print the full check list as JSON")
    args = ap.parse_args(argv)
    out = Path(args.out)
    checks = []

    def add(cid, ok, severity, detail):
        checks.append({"id": cid, "pass": bool(ok), "severity": severity, "detail": str(detail)})

    result = None
    rp = out / "result.json"
    try:
        result = load_json(rp) if load_json else json.loads(rp.read_text(encoding="utf-8"))
        add("C1_result_json", True, "critical", f"result.json parsed ({rp.stat().st_size} bytes)")
    except Exception as e:
        add("C1_result_json", False, "critical", f"cannot read result.json: {e}")
        finish(checks, out, args)
        return 1
    # C2 case id
    cid = result.get("case_id")
    expected = None
    if args.case and Path(args.case).exists():
        try:
            case = load_json(args.case) if load_json else json.loads(Path(args.case).read_text(encoding="utf-8"))
            expected = deep_get(case, ["case_id", "caseId", "id", "case"]) if isinstance(case, dict) else None
            expected = str(expected) if expected else None
        except Exception:
            expected = None
    add("C2_case_id", bool(cid) and (expected is None or str(cid) == expected), "critical", f"case_id={cid!r}" + (f", expected {expected!r}" if expected else ""))
    # C3 contract fields (strict-schema runs keep the bookkeeping in result_full.json)
    full = {}
    fp = out / "result_full.json"
    if fp.exists():
        try:
            full = json.loads(fp.read_text(encoding="utf-8"))
        except Exception:
            full = {}
    contract = result.get("_contract") or full.get("_contract") or {}
    fields = contract.get("required_fields") or []
    if not fields and args.case and extract_contract and Path(args.case).exists():
        try:
            fields = extract_contract(load_json(args.case)).get("fields", [])
        except Exception:
            fields = []
    missing = [f for f in fields if f not in result]
    undetermined = [f for f in fields if isinstance(result.get(f), dict) and result.get(f, {}).get("status") == "undetermined"]
    add("C3_contract_fields", not missing, "critical", f"{len(fields)} contract fields; missing={missing}")
    add("C3b_contract_undetermined", not undetermined, "warning", f"undetermined fields: {undetermined}")
    # C4 status
    status = result.get("status")
    ok_status = status in ("complete", "partial", "failed") and (status != "failed" or args.allow_failed)
    add("C4_status", ok_status, "critical", f"status={status!r}")
    # C5 conservation
    res = result.get("results") or full.get("results") or {}
    n_raw, n_clean, n_removed = res.get("n_rows_raw"), res.get("n_rows_clean"), res.get("n_rows_removed")
    ledger = result.get("change_records") or full.get("change_records") or []
    ledger_removed = sum(int(s.get("rows_removed") or 0) for s in ledger if isinstance(s, dict))
    cons_ok = all(isinstance(x, int) for x in (n_raw, n_clean, n_removed)) and n_raw == n_clean + n_removed and ledger_removed == n_removed
    add("C5_conservation", cons_ok, "critical", f"raw={n_raw}, clean={n_clean}, removed={n_removed}, ledger_removed={ledger_removed}")
    cp = out / str(res.get("cleaned_table") or "cleaned.csv")
    if cp.exists():
        with open(cp, "rb") as f:
            data = f.read()
        text = data.decode("utf-8", errors="replace")
        lines = [ln for ln in text.splitlines() if ln.strip()]
        # count records robustly (quoted newlines are rare in scientific tables)
        n_file = max(len(lines) - 1, 0)
        add("C5b_cleaned_rows", n_file == n_clean, "critical", f"cleaned.csv records={n_file}, result.n_rows_clean={n_clean}")
    else:
        add("C5b_cleaned_rows", not res.get("cleaned_table"), "critical", f"cleaned table missing: {cp}")
    # C6 statistics
    st = res.get("statistics") or {}
    pvals = []
    for key in ("stats", "tests", "posthoc", "correlations", "descriptive"):
        rel = st.get(key)
        if not rel:
            continue
        p = out / str(rel)
        if not p.exists():
            add(f"C6_{key}_exists", False, "critical", f"listed file missing: {rel}")
            continue
        add(f"C6_{key}_exists", True, "critical", f"{rel} present")
        if p.suffix == ".json":
            txt = p.read_text(encoding="utf-8")
        else:
            txt = p.read_text(encoding="utf-8", errors="replace")
        for m in re.finditer(r'"(p|pvalue|p_raw|p_holm|pearson_p|spearman_p|pearson_p_holm|paired_t_p|pearson_p)"\s*:\s*([-0-9.eE]+)', txt):
            try:
                pvals.append(float(m.group(2)))
            except ValueError:
                pass
        if p.suffix == ".csv":
            hdr = txt.splitlines()[0].split(",") if txt else []
            for col in ("p", "p_raw", "p_holm", "pearson_p", "spearman_p", "pearson_p_holm", "paired_t_p"):
                if col in hdr:
                    i = hdr.index(col)
                    for ln in txt.splitlines()[1:]:
                        cells = ln.split(",")
                        if i < len(cells):
                            try:
                                pvals.append(float(cells[i]))
                            except ValueError:
                                pass
    bad_p = [p for p in pvals if not (0.0 <= p <= 1.0) and not math.isnan(p)]
    add("C6_pvalues_in_range", not bad_p, "critical", f"{len(pvals)} p-values checked; out of range: {bad_p[:5]}")
    # C7 figures
    figs = res.get("figures") or []
    missing_fig = [f.get("png") for f in figs if isinstance(f, dict) and not (out / str(f.get("png"))).exists()]
    add("C7_figures_exist", not missing_fig, "critical", f"{len(figs)} figures listed; missing: {missing_fig}")
    # C8 report numbers traceable
    rep = out / str(res.get("report") or "report.md")
    if res.get("report") and rep.exists():
        rep_txt = rep.read_text(encoding="utf-8")
        src = set()
        for name in ("stats.json", "cleaning_ledger.json", "descriptive.csv", "descriptive_by_group.csv", "tests.csv", "posthoc.csv", "correlations.csv", "report_numbers.json", "missing_values.csv"):
            p = out / name
            if p.exists():
                src |= floats_in_text(p.read_text(encoding="utf-8", errors="replace"))
        nums = floats_in_text(rep_txt)
        matched = [n for n in nums if any(close(n, s) for s in src)]
        cov = len(matched) / len(nums) if nums else 1.0
        add("C8_report_numbers_traceable", cov >= 0.8, "warning", f"{len(matched)}/{len(nums)} report numbers traced to result files (coverage={cov:.2f})")
    else:
        add("C8_report_exists", not res.get("report"), "critical", f"report listed but missing: {rep}")
    # C9 anomalies
    anoms = result.get("anomalies") or full.get("anomalies") or []
    bad = [a for a in anoms if not all(k in a and a[k] not in (None, "") for k in ("type", "scope", "detail", "action"))]
    add("C9_anomalies_wellformed", not bad, "warning", f"{len(anoms)} anomalies; malformed: {len(bad)}")
    # C10 credentials
    hits = []
    for p in out.rglob("*"):
        if p.is_file() and p.suffix.lower() in TEXT_EXT and p.name != "selfcheck.json":
            try:
                t = p.read_text(encoding="utf-8", errors="replace")
            except Exception:
                continue
            for pat in CREDENTIAL_PATTERNS:
                if re.search(pat, t):
                    hits.append(str(p.relative_to(out)))
                    break
    add("C10_no_credentials", not hits, "critical", f"files with credential-like strings: {hits}")
    return finish(checks, out, args)


def finish(checks, out, args):
    crit = [c for c in checks if not c["pass"] and c["severity"] == "critical"]
    warn = [c for c in checks if not c["pass"] and c["severity"] == "warning"]
    report = {"passed": not crit, "critical_failures": len(crit), "warnings": len(warn), "checks": checks}
    try:
        (out / "selfcheck.json").write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8")
    except Exception as e:  # pragma: no cover
        report["write_error"] = str(e)
    if args.json:
        print(json.dumps(report, ensure_ascii=False, indent=2))
    else:
        for c in checks:
            print(f"[{'PASS' if c['pass'] else 'FAIL'}] {c['id']} ({c['severity']}): {c['detail']}")
        print(f"SELFCHECK {'PASSED' if not crit else 'FAILED'} critical_failures={len(crit)} warnings={len(warn)}")
    return 0 if not crit else 1


if __name__ == "__main__":
    sys.exit(main())
