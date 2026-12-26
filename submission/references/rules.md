# 清洗规则、优先级与台账格式

引擎按固定顺序执行下列规则。每条规则执行前后的行数、修改的单元格数、参数与示例值都写入 `cleaning_ledger.json`，报告第 3 节直接渲染该台账。案例材料明确规定时，通过 `plan.json` 覆盖默认值，并在 `revision_note` 说明。

## 执行顺序

| 序号 | 规则 | 默认行为 | 可配置项 | 记录内容 |
|---|---|---|---|---|
| R0 | 去除空列/空行 | 删除 `Unnamed:` 或全空列；删除全空行 | — | 列名、行数 |
| R1 | 文本哨兵 → 缺失 | `na, n/a, nan, null, none, missing, unknown, -, --, ?, "", #n/a, #value!, #div/0!`（不区分大小写）视为缺失 | `clean.sentinels` | 每列命中数、示例 |
| R2 | 数值哨兵 → 缺失 | `-999/-9999` 仅当其远离分布（\|哨兵 − 中位数\| > 3×IQR）时置为缺失；落在数据范围内则保留并记录 | `clean.numeric_sentinels` | 列、命中数 |
| R3 | 约束越界 → 缺失 | 按 `constraints` 的 min/max/allowed 判定，越界值置缺失 | `constraints` | 列、数量、示例 |
| R4 | 完全重复行 | 所有列相同即删除，保留首次出现 | `clean.drop_exact_duplicates` | 删除行数 |
| R5 | 主键重复 | 若指定 `id`，重复键行加 `_duplicate_key=1` 标记，默认不删 | `clean.drop_key_duplicates` | 标记行数 |
| R6 | 目标变量缺失 | 删除目标变量缺失的行 | — | 删除行数 |
| R7 | 列缺失比例过高 | 缺失比例 > `missing_threshold`（默认 60%）的列整列删除 | `clean.missing_threshold` | 列名、缺失数 |
| R8 | 插补 | 数值列用中位数，分类列用众数；同时生成 `_was_missing_<col>` 指示列；`impute=false` 时保留缺失 | `clean.impute` | 方法、填充值、数量 |
| R9 | 分组变量缺失 | 删除分组变量缺失的行（否则无法分组） | — | 删除行数 |
| R10 | 异常值 | 每个数值列计算 IQR 界（Q1−1.5IQR, Q3+1.5IQR）与稳健 z（0.6745·(x−median)/MAD，\|z\|>3.5），生成 `_outlier_<col>` 标记列；默认不移除 | `clean.outlier_policy` = `flag` / `drop_target` / `drop_any` | 每列两种规则的命中数、边界 |
| R11 | 行数守恒校验 | 原始行数 − 清洗后行数 必须等于台账中所有移除行数之和，否则记录 `run_failure` | — | 校验结果 |

## 为什么这样排序

1. 哨兵与约束先把"伪数值"变成真正的缺失，后续缺失统计才准确。
2. 完全重复行在插补前删除，避免同一观测被重复计入中位数。
3. 目标变量缺失的行无法参与比较，删除比插补更诚实；特征列缺失才插补，并保留指示列以免抹去"缺失"这一信息。
4. 异常值最后处理：先在干净数据上估计四分位与 MAD，再决定标记或移除。

## 台账字段

```json
{
  "step": "impute_missing",
  "rule": "missing in 'Water (kg/m3)' imputed with median = 184.3; indicator column _was_missing_Water (kg/m3) added",
  "columns": ["Water (kg/m3)"],
  "rows_before": 1030, "rows_after": 1030, "rows_removed": 0,
  "cells_changed": 20,
  "status": "done",
  "details": {"column": "Water (kg/m3)", "n": 20, "fill": 184.3},
  "at": "2026-12-26T11:36:00+00:00"
}
```

## 常见案例要求的落实方式

| 案例要求 | 配置 |
|---|---|
| "删除缺失超过 30% 的列，其余用均值填充" | `clean.missing_threshold=0.3`；均值填充需在 `code/` 中用小脚本完成并记录到 `results.extra`（引擎默认中位数，理由：对偏态更稳健；如案例坚持均值，以案例为准） |
| "重复记录只保留一条" | `clean.drop_exact_duplicates=true`（默认） |
| "同一编号多条记录视为重复并删除" | 设置 `id` 并 `clean.drop_key_duplicates=true` |
| "剔除 3σ 以外的异常值" | `clean.outlier_policy=drop_any`，并在回答中说明移除行数（引擎同时给出 IQR 与稳健 z 标记，3σ 可由 `_outlier_` 列复核） |
| "不要修改原始数据" | `clean.impute=false`，`outlier_policy=flag`，所有处理只产生标记列 |
