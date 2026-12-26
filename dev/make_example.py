# -*- coding: utf-8 -*-
"""Build the minimal invocation example: a small SYNTHETIC csv, a plan, and its (text-only) outputs."""
import json
import shutil
import subprocess
import sys
from pathlib import Path

import numpy as np
import pandas as pd

ROOT = Path(__file__).resolve().parents[1]
EX = ROOT / "submission" / "examples"
(EX / "data").mkdir(parents=True, exist_ok=True)
(EX / "example_output" / "figures").mkdir(parents=True, exist_ok=True)
rng = np.random.default_rng(7)
n = 36
spec = np.repeat(["A", "B", "C"], 12)
val = np.select([spec == "A", spec == "B"], [rng.normal(10, 1.5, n), rng.normal(12, 1.5, n)], default=rng.normal(11, 1.5, n))
df = pd.DataFrame({"sample_id": np.arange(1, n + 1), "treatment": spec, "yield_g": val.round(2), "ph": rng.normal(6.5, 0.3, n).round(2)})
df.loc[[4, 9], "yield_g"] = np.nan
df["ph"] = df["ph"].astype(object)
df.loc[15, "ph"] = "NA"
df = pd.concat([df, df.iloc[[2, 2]]], ignore_index=True)
df.to_csv(EX / "data" / "treatment_example_synthetic.csv", index=False)

case = {
    "case_id": "example-treatment",
    "task": "比较三种处理 (treatment) 的产量 yield_g 是否有差异；说明缺失值与重复记录的处理方式，给出检验、图与结论。",
    "data": {"file": "data/treatment_example_synthetic.csv"},
    "data_dictionary": {"sample_id": {"type": "identifier"}, "treatment": {"type": "categorical", "role": "group"}, "yield_g": {"type": "numeric", "unit": "g", "role": "target"}, "ph": {"type": "numeric"}},
    "output_contract": ["case_id", "status", "answer", "cleaned_table", "test_results", "figures", "evidence", "anomalies"],
    "_notice": "SYNTHETIC example for documentation only; not an official case.",
}
(EX / "case.example.json").write_text(json.dumps(case, ensure_ascii=False, indent=2), encoding="utf-8")
plan = {"target": "yield_g", "group": "treatment", "id": "sample_id", "report": {"language": "zh", "answers": ["示例回答：三种处理的产量差异及效应量以 test_results 为准（本例为合成数据，仅演示接口）。"]}, "revision_note": "示例：显式指定角色列"}
(EX / "plan.example.json").write_text(json.dumps(plan, ensure_ascii=False, indent=2), encoding="utf-8")

run_dir = ROOT / "dev" / "runs" / "example_out"
work_dir = ROOT / "dev" / "runs" / "example_work"
shutil.rmtree(run_dir, ignore_errors=True)
shutil.rmtree(work_dir, ignore_errors=True)
r = subprocess.run([sys.executable, str(ROOT / "submission" / "scripts" / "run_analysis.py"), "--case", str(EX / "case.example.json"), "--config", str(EX / "plan.example.json"), "--out", str(run_dir), "--work", str(work_dir)], capture_output=True, text=True, encoding="utf-8", errors="replace")
print(r.stdout[-1500:], r.stderr[-1500:])
print("exit", r.returncode)
# copy text-only outputs
dst = EX / "example_output"
for p in run_dir.rglob("*"):
    if p.is_file() and p.suffix.lower() in {".json", ".md", ".csv"} and p.name != "selfcheck.json":
        rel = p.relative_to(run_dir)
        (dst / rel).parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(p, dst / rel)
shutil.copy2(EX / "case.example.json", dst / "case.example.json")
shutil.copy2(EX / "plan.example.json", dst / "plan.example.json")
# scrub machine-specific absolute paths from example outputs so the package stays portable
import re
for p in dst.rglob("*"):
    if p.is_file() and p.suffix.lower() in {".json", ".md"}:
        t = p.read_text(encoding="utf-8")
        t2 = re.sub(r"[A-Za-z]:\\\\[^\"\s]*?agent-6aefb2fd\\\\", "<skill>/../", t)
        t2 = re.sub(r"[A-Za-z]:\\[^\"\s]*?agent-6aefb2fd\\", "<skill>/../", t2)
        t2 = t2.replace(str(ROOT), "<repo>")
        if t2 != t:
            p.write_text(t2, encoding="utf-8")
print("example outputs:", sorted(str(q.relative_to(dst)) for q in dst.rglob("*") if q.is_file()))
