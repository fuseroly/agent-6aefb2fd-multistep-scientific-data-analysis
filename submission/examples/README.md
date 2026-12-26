# 最小调用示例（SYNTHETIC，仅演示接口）

本目录中的数据与输出全部由**合成数据**生成，用于说明调用方式与产物形态；**不是**平台正式案例，也不是正式测试结果。

## 输入

- `case.example.json`：案例文件示例，含 `case_id`、`task`、`data`（指向 `data/treatment_example_synthetic.csv`）、`data_dictionary`、`output_contract`。
- `data/treatment_example_synthetic.csv`：36 行 + 2 行重复，`yield_g` 有 2 个缺失，`ph` 有 1 个文本哨兵 `NA`。
- `plan.example.json`：Agent 写的计划（显式指定 `target`/`group`/`id` 与报告回答）。

## 调用

```bash
python <skill>/scripts/run_analysis.py --case examples/case.example.json --config examples/plan.example.json --out /tmp/example_out --work /tmp/example_work
python <skill>/scripts/selfcheck.py --case examples/case.example.json --out /tmp/example_out
```

引擎最后一行输出（示例，数字来自上述合成数据）：

```
SUMMARY {"status": "complete", "case_id": "example-treatment", "rows_raw": 38, "rows_clean": 34, "rows_removed": 4, "target": "yield_g", "group": "treatment", "primary_test": "one-way ANOVA", "contract": {"fields": ["case_id","status","answer","cleaned_table","test_results","figures","evidence","anomalies"], "unmapped": []}, ...}
```

## 示例输出（`example_output/`，已标注为示例）

| 文件 | 内容 |
|---|---|
| `result.json` | 按 `output_contract` 的 8 个字段组织：`answer`（主结论）、`cleaned_table`、`test_results`（统计文件与前提检验）、`figures`、`evidence`（来源哈希、环境、命令）、`anomalies` 等 |
| `report.md` | 中文报告：任务、字段对齐、清洗台账、前提检验、结果表、图表、异常与不确定性、回答、复现说明 |
| `cleaned.csv` / `cleaning_ledger.json` / `missing_values.csv` / `column_map.json` | 清洗表、台账（重复行 2 → 删除；目标缺失 2 → 删除；`ph` 的 NA → 置缺失后中位数插补）、缺失明细、字段映射与类型转换 |
| `stats.json` / `descriptive*.csv` / `tests.csv` / `posthoc.csv` / `correlations.csv` | 检验选择理由、Shapiro/Levene 结果、ANOVA 与 Kruskal–Wallis、Tukey 两两比较、相关矩阵 |
| `figures.json` | 6 张图的规格（类型、x/y、聚合层级、误差表示、n）；PNG/PDF 为二进制，未放入本文本提交包，运行后生成于 `figures/` |
| `report_numbers.json` / `environment.json` | 报告数字来源表；运行环境版本 |

`environment.json` 与 `result.json` 中的本机绝对路径已替换为 `<repo>`；真实运行时会写入实际路径。
