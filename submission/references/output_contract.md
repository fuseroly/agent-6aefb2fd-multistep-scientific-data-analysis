# result.json 规范与 output_contract 映射

## 1. 规范结构（canonical）

```json
{
  "case_id": "iris-synthetic",
  "status": "complete | partial | failed",
  "run_status": {"state": "complete", "engine": "multistep-scientific-data-analysis v1.0.0", "started_at": "...", "finished_at": "...", "duration_s": 3.2},
  "input": {
    "case_json": "/input/case.json", "task_md": "/input/task.md",
    "data_files": [{"path": "...", "kind": "csv|sqlite|json|xlsx", "table": "wine", "rows": 178, "columns": [...], "encoding": "utf-8", "separator": ",", "sha256": "...", "bytes": 1234, "role": "primary|secondary", "tables": {...}}],
    "dictionary_fields": [...], "target": "...", "group": "...", "id": "...", "roles_inferred": ["target=..."]
  },
  "results": {
    "cleaned_table": "cleaned.csv", "n_rows_raw": 153, "n_rows_clean": 150, "n_rows_removed": 3, "columns_clean": [...],
    "cleaning_ledger": "cleaning_ledger.json", "column_map": "column_map.json", "missing_values": "missing_values.csv",
    "statistics": {"stats": "stats.json", "descriptive": "descriptive.csv", "descriptive_by_group": "descriptive_by_group.csv", "tests": "tests.csv", "posthoc": "posthoc.csv", "correlations": "correlations.csv", "primary_findings": [{"claim": "...", "source": "stats.json#/tests", "numbers": {...}}], "assumptions": [...], "group_comparison": {...}, "alpha": 0.05},
    "figures": [{"png": "figures/fig1_group_comparison.png", "pdf": "figures/fig1_group_comparison.pdf", "type": "box+strip", "x": "...", "y": "...", "aggregation": "...", "error_representation": "...", "n": 150, "caption": "..."}],
    "report": "report.md", "report_numbers": "report_numbers.json",
    "extra": []
  },
  "evidence": {"sources": [...], "code": [...], "environment": "environment.json", "environment_versions": {...}, "log": "../work/run.log", "command": "...", "artifacts": [...]},
  "uncertainty": [{"scope": "...", "detail": "...", "impact": "..."}],
  "anomalies": [{"type": "missing_material|undeterminable|run_failure|data_quality", "scope": "...", "detail": "...", "action": "...", "severity": "info|warning|error", "at": "..."}],
  "change_records": [ ...cleaning ledger... ],
  "notes": [...]
}
```

状态语义：
- `complete`：导入、清洗、统计、图表、报告全部产出，无 error 级异常、无未定合同字段。
- `partial`：有 error 级异常或未定项，但核心产物（清洗表、统计）存在；报告与 result.json 写明限制。
- `failed`：没有可分析的数据（文件缺失、空表、不可读），仍写出 result.json 与异常说明。

## 2. 合同（output_contract）的识别与映射

案例对合同的写法不固定，引擎按下列顺序识别：

1. 键名候选：`output_contract`、`outputContract`、`contract`、`output_schema`、`outputSchema`、`required_outputs`、`expected_outputs`、`outputs`。
2. 形态：
   - JSON Schema（含 `properties`/`required`）→ `mode=schema`，字段 = required ∪ properties，`additionalProperties=false` 时 result.json **只含**声明字段（完整记录写到 `result_full.json`）。
   - 字段名列表或 `{字段: 说明}` → `mode=fields`，result.json 顶层放合同字段，其后附带 canonical 其余键。
   - 一段文字 → `mode=text`，Agent 需在 `plan.contract.fields` 中列出字段名。

字段名到 canonical 路径的映射先查 `plan.contract.map`，再按关键词启发式（大小写不敏感，先精确后模糊）：

| 合同字段名含 | canonical 路径 |
|---|---|
| case_id / id | `case_id` |
| run_status / state | `run_status` |
| status | `status` |
| uncertain / limitation / caveat | `uncertainty` |
| anomal / issue / exception / warning / error / quality / missing | `anomalies` |
| change_record / version / history | `change_records` |
| environment / runtime / reproduc | `evidence.environment_versions` |
| code / script / query / sql | `evidence.code` |
| evidence / source / provenance / citation | `evidence` |
| clean | `results.cleaned_table` |
| figure / plot / chart / visual | `results.figures` |
| report | `results.report` |
| finding / conclusion / answer / summary / interpretation | `results.statistics.primary_findings` |
| descriptive | `results.statistics.descriptive` |
| statistic / test / inference / p_value | `results.statistics` |
| table / dataset / data | `results.cleaned_table` |
| input / input_id | `input` |
| result / output / main | `results` |

无法映射或映射值为空（字符串/对象为空；空列表视为"明确无记录"，不算空）的字段，值为 `{"status": "undetermined", "reason": "..."}`，并写入 `anomalies`（类型 `undeterminable`）。Agent 应优先用 `plan.contract.map` 给出正确路径。

## 3. 报告数字回溯

`report_numbers.json` 记录报告中每个自动渲染数字的 `key`、`value` 与 `source`（如 `stats.json#/tests`、`descriptive_by_group.csv`）。`selfcheck.py` 的 C8 检查报告中的数字能否在结果文件中找到（相对误差 1%），覆盖率低于 0.8 给出警告。
