# -*- coding: utf-8 -*-
"""Generate SYNTHETIC fixtures shaped like the official cases (UCI Concrete / Iris / Wine).

These are NOT the official case data; they only mimic structure (row counts, column names,
SQLite layout) plus deliberate defects (missing values, duplicates, outliers, sentinels,
thousands separators, GBK encoding) so the Skill can be tested locally.
"""
import json
import sqlite3
from pathlib import Path

import numpy as np
import pandas as pd

HERE = Path(__file__).resolve().parent
FIX = HERE / "fixtures"
FIX.mkdir(parents=True, exist_ok=True)
rng = np.random.default_rng(42)

# ---------------------------------------------------------------- Concrete-like (1030 rows)
n = 1030
cement = rng.uniform(102, 540, n)
slag = rng.uniform(0, 360, n)
ash = rng.uniform(0, 200, n)
water = rng.uniform(120, 250, n)
plast = rng.uniform(0, 32, n)
coarse = rng.uniform(800, 1150, n)
fine = rng.uniform(580, 1000, n)
age = rng.choice([1, 3, 7, 14, 28, 56, 90, 180, 365], n, p=[0.1, 0.1, 0.15, 0.1, 0.25, 0.08, 0.08, 0.07, 0.07])
strength = 0.05 * cement + 0.03 * slag - 0.08 * water + 0.4 * plast + 0.01 * age + rng.normal(0, 5, n) + 10
conc = pd.DataFrame({"Cement (kg/m3)": cement.round(1), "Blast Furnace Slag (kg/m3)": slag.round(1), "Fly Ash (kg/m3)": ash.round(1), "Water (kg/m3)": water.round(1), "Superplasticizer (kg/m3)": plast.round(1), "Coarse Aggregate (kg/m3)": coarse.round(1), "Fine Aggregate (kg/m3)": fine.round(1), "Age (day)": age.astype(int), "Concrete compressive strength (MPa)": strength.round(2)})
conc["Age (day)"] = conc["Age (day)"].astype(object)
conc["Cement (kg/m3)"] = conc["Cement (kg/m3)"].astype(object)
conc.loc[rng.choice(n, 20, replace=False), "Water (kg/m3)"] = np.nan
conc.loc[rng.choice(n, 5, replace=False), "Age (day)"] = "NA"
conc.loc[rng.choice(n, 10, replace=False), "Cement (kg/m3)"] = [f"{v:,.1f}" for v in rng.uniform(1000, 1500, 10)]
conc.loc[rng.choice(n, 8, replace=False), "Concrete compressive strength (MPa)"] = rng.uniform(300, 400, 8)
conc = pd.concat([conc, conc.iloc[rng.choice(n, 15, replace=False)]], ignore_index=True)
with open(FIX / "concrete_like.csv", "w", encoding="utf-8", newline="") as f:
    f.write("# SYNTHETIC fixture shaped like UCI Concrete (not real data)\n")
    conc.to_csv(f, index=False)

# ---------------------------------------------------------------- Iris-like (150 rows) + GBK variant
iris = pd.read_csv("https://archive.ics.uci.edu/ml/machine-learning-databases/iris/iris.data", header=None, names=["SepalLengthCm", "SepalWidthCm", "PetalLengthCm", "PetalWidthCm", "Species"]) if False else None
n = 150
spec = np.repeat(["Iris-setosa", "Iris-versicolor", "Iris-virginica"], 50)
sl = np.select([spec == "Iris-setosa", spec == "Iris-versicolor"], [rng.normal(5.0, 0.35, n), rng.normal(5.9, 0.5, n)], default=rng.normal(6.5, 0.6, n))
sw = np.select([spec == "Iris-setosa", spec == "Iris-versicolor"], [rng.normal(3.4, 0.4, n), rng.normal(2.8, 0.3, n)], default=rng.normal(3.0, 0.3, n))
pl = np.select([spec == "Iris-setosa", spec == "Iris-versicolor"], [rng.normal(1.5, 0.2, n), rng.normal(4.3, 0.45, n)], default=rng.normal(5.5, 0.5, n))
pw = np.select([spec == "Iris-setosa", spec == "Iris-versicolor"], [rng.normal(0.25, 0.1, n), rng.normal(1.3, 0.2, n)], default=rng.normal(2.0, 0.25, n))
iris = pd.DataFrame({"Id": np.arange(1, n + 1), "SepalLengthCm": sl.round(1), "SepalWidthCm": sw.round(1), "PetalLengthCm": pl.round(1), "PetalWidthCm": pw.round(1), "Species": spec})
iris["SepalWidthCm"] = iris["SepalWidthCm"].astype(object)
iris.loc[rng.choice(n, 6, replace=False), "SepalWidthCm"] = np.nan
iris = pd.concat([iris, iris.iloc[[3, 7, 9]]], ignore_index=True)
iris.to_csv(FIX / "iris_like.csv", index=False, encoding="utf-8")
gbk = iris.rename(columns={"SepalLengthCm": "花萼长度(cm)", "Species": "种类"}).drop(columns=["Id"])
gbk.to_csv(FIX / "iris_like_gbk.csv", index=False, encoding="gbk")

# ---------------------------------------------------------------- Wine-like SQLite (178 rows) + a small second table
n = 178
cls = np.repeat([1, 2, 3], [59, 71, 48])
alcohol = np.select([cls == 1, cls == 2], [rng.normal(13.7, 0.5, n), rng.normal(12.3, 0.5, n)], default=rng.normal(13.2, 0.5, n))
malic = rng.gamma(2, 1.2, n)
ash = rng.normal(2.4, 0.3, n)
alca = rng.normal(19.5, 3.3, n)
mg = rng.normal(100, 14, n)
phen = rng.normal(2.3, 0.6, n)
flav = np.clip(0.6 * phen + rng.normal(0, 0.3, n), 0.1, None)
nonflav = rng.normal(0.36, 0.12, n)
proan = rng.normal(1.6, 0.6, n)
color = np.select([cls == 1, cls == 2], [rng.normal(1.0, 0.3, n), rng.normal(3.0, 0.6, n)], default=rng.normal(5.0, 1.0, n))
hue = np.select([cls == 1, cls == 2], [rng.normal(1.1, 0.1, n), rng.normal(0.8, 0.1, n)], default=rng.normal(0.6, 0.1, n))
od = rng.normal(2.6, 0.5, n)
proline = np.select([cls == 1, cls == 2], [rng.normal(1100, 200, n), rng.normal(500, 150, n)], default=rng.normal(600, 200, n))
wine = pd.DataFrame({"class": cls, "Alcohol": alcohol.round(2), "Malic acid": malic.round(2), "Ash": ash.round(2), "Alcalinity of ash": alca.round(1), "Magnesium": mg.round(0), "Total phenols": phen.round(2), "Flavanoids": flav.round(3), "Nonflavanoid phenols": nonflav.round(3), "Proanthocyanins": proan.round(2), "Color intensity": color.round(2), "Hue": hue.round(3), "OD280/OD315": od.round(3), "Proline": proline.round(0)})
wine["Flavanoids"] = wine["Flavanoids"].astype(object)
wine["Magnesium"] = wine["Magnesium"].astype(object)
wine.loc[rng.choice(n, 4, replace=False), "Flavanoids"] = np.nan
wine.loc[rng.choice(n, 3, replace=False), "Magnesium"] = -999
db = FIX / "wine_like.db"
if db.exists():
    db.unlink()
conn = sqlite3.connect(db)
wine.to_sql("wine", conn, index=False)
pd.DataFrame({"key": ["source", "units", "note"], "value": ["synthetic fixture", "g/L for wine-like variables", "not real data"]}).to_sql("metadata", conn, index=False)
conn.close()

# ---------------------------------------------------------------- case.json files
iris_case = {
    "case_id": "iris-synthetic",
    "task": "比较三种鸢尾花的花瓣长度是否存在显著差异；给出清洗规则、统计检验、图表和一份可复算的报告。",
    "data": {"file": "iris_like.csv", "format": "csv"},
    "data_dictionary": {"SepalLengthCm": {"type": "numeric", "unit": "cm"}, "SepalWidthCm": {"type": "numeric", "unit": "cm"}, "PetalLengthCm": {"type": "numeric", "unit": "cm"}, "PetalWidthCm": {"type": "numeric", "unit": "cm"}, "Species": {"type": "categorical", "role": "group"}},
    "input_constraints": {"id": "Id"},
    "output_contract": ["case_id", "status", "cleaned_table", "statistics", "figures", "report", "evidence", "uncertainty", "anomalies"],
}
(FIX / "case_iris.json").write_text(json.dumps(iris_case, ensure_ascii=False, indent=2), encoding="utf-8")
(FIX / "task_iris.md").write_text("# 案例：鸢尾花花瓣长度组间差异\n\n请比较三种鸢尾花的 PetalLengthCm 是否存在显著差异，并交付可复算的结果。\n", encoding="utf-8")

wine_case = {
    "caseId": "wine-synthetic",
    "instructions": "Using the SQLite database, test whether Alcohol differs across wine classes. Report the cleaned data, test assumptions, figures and a reproducible report. output result.json with the exact schema.",
    "resources": {"database": "wine_like.db", "main_table": "wine"},
    "output_contract": {"type": "object", "properties": {"case_id": {"type": "string"}, "status": {"type": "string"}, "answer": {"type": "string"}, "cleaned_data": {"type": "string"}, "test_results": {}, "plots": {"type": "array"}, "evidence": {}, "caveats": {"type": "array"}}, "required": ["case_id", "status", "answer", "cleaned_data", "test_results", "plots", "evidence", "caveats"], "additionalProperties": False},
}
(FIX / "case_wine.json").write_text(json.dumps(wine_case, ensure_ascii=False, indent=2), encoding="utf-8")

conc_case = {"case_id": "concrete-synthetic", "task": "Analyse which mix variables correlate most with compressive strength. Handle missing values and duplicates explicitly.", "data": ["concrete_like.csv"]}
(FIX / "case_concrete.json").write_text(json.dumps(conc_case, ensure_ascii=False, indent=2), encoding="utf-8")

gbk_case = {"case_id": "gbk-synthetic", "task": "按种类比较花萼长度，输出清洗与统计结果。", "data": {"path": "iris_like_gbk.csv"}}
(FIX / "case_gbk.json").write_text(json.dumps(gbk_case, ensure_ascii=False, indent=2), encoding="utf-8")

# ---------------------------------------------------------------- failure fixtures
(FIX / "empty.csv").write_text("a,b,c\n", encoding="utf-8")
(FIX / "missing_target.csv").write_text("x,y\n1,2\n3,4\n", encoding="utf-8")
(FIX / "bad.db").write_text("this is not a sqlite file", encoding="utf-8")
(FIX / "case_fail.json").write_text(json.dumps({"case_id": "fail-synthetic", "data": ["bad.db", "empty.csv", "does_not_exist.csv"], "output_contract": ["case_id", "status", "answer"]}), encoding="utf-8")
print("fixtures written to", FIX)
