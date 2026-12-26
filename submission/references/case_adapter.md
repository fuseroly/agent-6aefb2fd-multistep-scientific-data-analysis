# 案例适配：读懂未知结构的 case.json 并写出 plan.json

评测时的 `case.json` 结构未公开固定格式；本文说明引擎的自动解析规则，以及 Agent 何时需要手动覆盖。

## 1. 引擎自动解析的键名

| 信息 | 候选键（大小写、驼峰/下划线不敏感，取第一个非空） |
|---|---|
| 案例编号 | `case_id`, `caseId`, `id`, `case`；都没有则取文件名 |
| 任务文字 | `task`, `instructions`, `instruction`, `prompt`, `description`, `task_description`, `question(s)`；为空时读同目录 `task.md` |
| 数据字典 | `data_dictionary`, `dataDictionary`, `field_dictionary`, `dictionary`, `variables`, `fields`, `columns`, `column_descriptions` |
| 输出合同 | 见 `output_contract.md` |
| 数据文件 | 上面未命中时，递归扫描 case.json 中所有像路径的字符串（扩展名 ∈ csv/tsv/txt/data/db/sqlite/sqlite3/json/xlsx），相对路径按 case.json 所在目录与 `/input` 解析；仍为空则扫描 case 目录与 `/input` |
| 内嵌记录 | `data`/`records`/`rows`/`table`/`samples` 为对象列表时，另存为 `work/inline_<key>.json` 作为 JSON 数据源 |

数据字典支持三种写法：`{字段: {type, unit, description, synonyms, min, max, allowed}}`、`[{name/column/variable: ..., ...}]`、每行 `字段: 说明` 的文本。

## 2. 字段对齐

列名与字典字段匹配顺序：完全相同（忽略大小写、括号内单位、非字母数字字符）→ 前缀匹配（`cement` ↔ `Cement (kg/m3)`）→ 相似度 ≥ 0.8 的模糊匹配。未匹配的字典字段记录为 `data_quality`（info）。字典中的 `synonyms`/`aliases` 也会尝试。

## 3. 角色推断（任务未指明时）

- 目标变量：名称含 target/label/class/strength/quality/outcome/result/score/response/yield/value 的数值列，否则最后一个数值列。
- 分组变量：名称含 group/class/species/type/category/label/variety/cultivar/region/treatment/condition/gender/sex/site/batch 的分类列，否则第一个分类列。整数列若唯一值 ≤ 20 且占比 < 0.5 视为分类（如 Wine 的 `class`）。
- 主键：名称为 id/no/index/sample_id/uuid/code 的列。

推断结果在 `SUMMARY.roles_inferred` 与 `input.roles_inferred` 中提示，并写入 `uncertainty`。

## 4. plan.json 示例

### 4.1 CSV + 分组比较（Iris 型）

```json
{
  "target": "PetalLengthCm", "group": "Species", "id": "Id",
  "clean": {"missing_threshold": 0.6, "outlier_policy": "flag"},
  "report": {"answers": ["三种鸢尾花的花瓣长度差异显著（单因素 ANOVA，p<0.001，η² 见 stats.json）。"], "language": "zh"},
  "revision_note": "按任务指定 PetalLengthCm 为目标、Species 为分组"
}
```

### 4.2 SQLite 多表 + SQL（Wine 型）

```json
{
  "data": [{"path": "/input/wine.db", "kind": "sqlite"}],
  "table": "wine",
  "target": "Alcohol", "group": "class",
  "constraints": {"class": {"allowed": [1, 2, 3]}},
  "contract": {"map": {"answer": "results.statistics.primary_findings", "cleaned_data": "results.cleaned_table", "test_results": "results.statistics", "plots": "results.figures", "caveats": "uncertainty"}}
}
```

需要自定义查询时把 `"query": "SELECT * FROM wine WHERE Proline > 500"` 写入 plan，或在 plan 之外用 `scripts/sql_query.py` 并把记录文件 `queries.json` 放到输出目录。

### 4.3 无分组的相关分析（Concrete 型）

```json
{"target": "Concrete compressive strength (MPa)", "stats": {"correlations": true, "pairs": [["Age (day)", "Cement (kg/m3)"]]}}
```

## 5. 何时必须手动覆盖

- 自动发现的数据文件多于一个且主表不是行数最多的那张 → 设置 `primary`。
- 字典字段与列名差异大（如中英混排）→ 在 `dictionary.<field>.synonyms` 给出候选，或用 `rename`。
- 合同字段命名特殊或引擎报告 `contract.unmapped` 非空 → 设置 `contract.map`。
- 案例规定了清洗规则、检验方法或图表类型 → 用对应参数或 `code/` 脚本落实，并写 `revision_note`。
