---
name: multistep-scientific-data-analysis
description: "多步骤科研数据分析：对表格数据（CSV/TSV/SQLite/JSON/XLSX）完成导入与字段对齐、带台账的清洗（缺失值、重复记录、异常值）、统计与前提检验（t/ANOVA/Mann–Whitney/Kruskal、Holm 校正）、图表、同源数字报告，并按案例的 output_contract 生成 result.json（含 case_id、状态、证据、不确定性、异常说明）。Use when the task is a scientific data-analysis case with case.json/task.md plus data files, asks to clean/compare groups/test differences/plot/report a dataset, produce result.json or a reproducible analysis with evidence. 不适用于非表格数据或没有数据的纯写作任务。"
---

# 多步骤科研数据分析（multistep-scientific-data-analysis）

本 Skill 把"原始表 + 一句需求"推进到可复核的报告：**导入 → 字段对齐 → 清洗（台账）→ 统计（前提检验）→ 图表 → 报告 → result.json**。
引擎 `scripts/run_analysis.py` 是确定性的；Agent 负责读案例、写 `plan.json`、检查摘要与异常、补充案例特有要求、自检、收尾。所有路径中的 `<skill>` 指本 Skill 安装目录（评测环境为 `/skills/weekly-skill`）。

## 1. 适用与边界

- 适用：案例给出 `case.json`（或等价结构）与表格数据，要求清洗、分组比较、相关分析、作图、写报告、输出结构化结果。
- 不适用：数据不是表格（图像、纯文本语料）、案例无任何数据文件、任务要求领域专用模型（如结构方程、机器学习预测）。此时仍按下文原则做**逐步分析 + 台账**，并在 result.json 中写明 `undeterminable`/限制。
- 默认不删异常值、不静默改数；案例材料明确要求时才覆盖默认规则，并把偏离写入 `plan.revision_note`。

## 2. 核心原则

1. **先读案例再动手**：完整读取 `/input/case.json` 与 `task.md`，记录 `case_id`、数据路径、数据字典、输入约束、`output_contract` 字段。
2. **一次引擎运行，显式计划**：Agent 把判断写进 `plan.json`，引擎执行；重跑只在计划变更时进行，并记录原因。
3. **每步有台账**：行数前后、移除/修改的单元格数、规则与参数都写入 `cleaning_ledger.json`；原始行数 = 清洗后行数 + 移除行数必须成立。
4. **数字同源**：报告里的数字全部由结果文件渲染（`report_numbers.json` 给出每个数字的来源路径），Agent 补写的文字只能引用 `stats.json`/`descriptive*.csv`/`correlations.csv` 里的值。
5. **状态诚实**：`complete` / `partial` / `failed`；异常分四类 `missing_material`（材料缺失）/ `undeterminable`（无法判断）/ `run_failure`（运行失败）/ `data_quality`（数据质量问题），不静默修改或掩盖。
6. **预算意识**：评测预算有限（64 次模型请求 / 900 s）。不要把原始数据整表打印进上下文，只读引擎的 `SUMMARY` 与结果文件；先写出 `status=running` 的 result.json，再逐步完善。

## 3. 工作流程

```bash
# 0. 目录（评测环境固定）
mkdir -p /app/work /app/output

# 1. 读案例（不要跳过）
cat /input/case.json; cat /input/task.md 2>/dev/null || true

# 2. 解析计划（只打印解析结果，不运行）
python <skill>/scripts/run_analysis.py --case /input/case.json --plan-only --out /app/output --work /app/work

# 3. 写计划（按第 4 节字段），然后运行
python <skill>/scripts/run_analysis.py --case /input/case.json --config /app/work/plan.json --out /app/output --work /app/work

# 4. 自检
python <skill>/scripts/selfcheck.py --case /input/case.json --out /app/output
```

### Step 0 — 先落盘
运行引擎前 `result.json` 已由引擎写入 `status=running`（含 `case_id`）。若引擎不可用（如 pandas 缺失），手工写 `/app/output/result.json`：`{"case_id": <id>, "status": "failed", "anomalies": [{"type": "run_failure", "scope": "environment", "detail": "...", "action": "..."}], ...contract 字段}`。

### Step 1 — 读案例，提取五件事
`case_id`；数据文件路径与格式（CSV/SQLite/JSON/XLSX，多表时哪张是主表）；数据字典与输入约束（类型、单位、取值范围、主键）；任务问题（比较什么、目标变量、分组变量）；`output_contract` 字段清单。`--plan-only` 的输出会显示引擎自动解析到的数据、字典、合同字段与角色推断，用它校对自己的理解。

### Step 2 — 写 `plan.json`
只写需要覆盖的内容（字段见第 4 节）。必须明确 `target`/`group`/`id`（若案例有）；SQLite 多表时明确 `table` 或 `query`；字典或合同字段命名特殊时给出 `contract.map`。`report.answers` 用一两句话直接回答案例问题，数字必须来自 `stats.json`。

### Step 3 — 运行并读摘要
只读 stdout 最后一行 `SUMMARY {...}`：`status`、`rows_raw/rows_clean/rows_removed`、`roles_inferred`（若引擎推断的角色与案例不符，改 plan 重跑）、`findings`、`anomalies` 计数、`contract.unmapped`。退出码：0 完成，2 部分完成，1 失败（result.json 仍写出）。

### Step 4 — 处理异常与"未定"
逐条看 `result.json` 的 `anomalies`：
- `missing_material`：文件/表/列缺失 → 看 case 是否给了替代路径或别的表；没有则保留记录。
- `undeterminable`：合同字段无映射、角色列不存在、组数过多等 → 能从案例材料判定的，写进 plan 重跑；不能的保留 `status=undetermined` 并写明原因。
- `data_quality`：缺失/重复/异常/类型问题 → 已在台账中计数；若案例规定了处理规则（如"删除缺失超过 30% 的列"），用 `clean.missing_threshold` 等参数落实后重跑。
- `run_failure`：读 `/app/work/run.log` 定位；修正后重跑；修不了则 `status=failed` 并写明失败步骤与已完成部分。

### Step 5 — 案例特有要求
引擎未覆盖的要求（特定 SQL、派生指标、指定表格）用 `scripts/sql_query.py` 或保存到 `/app/output/code/` 的小脚本完成，输出写入 `/app/output/`，并把"做了什么、产物在哪"追加到 `result.json.results.extra`（严格合同下写入 `result_full.json`）。禁止编造未能运行的结果。

### Step 6 — 报告与回答
打开 `report.md`：第 8 节应直接回答案例问题。需要修改时只改 `plan.report.answers/title/language` 后重跑（秒级、确定性），不要手工改报告数字。

### Step 7 — 自检与收尾
`selfcheck.py` 必须 `PASSED`（critical=0）。警告项逐条判断：`C8` 数字溯源覆盖率 < 0.8 通常意味着报告里有手写数字，改用引擎数字。最后确认 `result.json` 含 `case_id` 与全部合同字段，`status` 如实。

## 4. `plan.json` 字段速查

| 字段 | 作用 | 默认 |
|---|---|---|
| `target` / `group` / `id` | 目标变量、分组变量、主键列名 | 按列名关键词推断（`roles_inferred` 会提示） |
| `data` | `[{"path","kind","table","query"}]`，多文件时 `primary` 指定主表 | 自动从 case.json 引用与目录扫描发现 |
| `table` / `query` | SQLite 主表或 SQL | 选与字典/角色列重合最多、行数最多的表 |
| `dictionary` | `{字段: {type, unit, description, synonyms, min, max, allowed, role}}` | 从 case.json 的 data_dictionary 等键读取 |
| `constraints` | `{"列": {"min":..,"max":..,"allowed":[..]}}`，越界值置为缺失并计数 | 无 |
| `clean.missing_threshold` | 缺失比例超过阈值的列被删除（记录） | 0.6 |
| `clean.impute` | 数值列中位数、分类列众数插补，并加 `_was_missing_<col>` 指示列 | true |
| `clean.outlier_policy` | `flag`（默认，只标记）/ `drop_target` / `drop_any` | flag |
| `clean.drop_exact_duplicates` / `drop_key_duplicates` | 完全重复行删除；主键重复行默认只标记 `_duplicate_key` | true / false |
| `clean.numeric_sentinels` | 远离分布的数值哨兵（如 -999）置为缺失 | [-999, -9999] |
| `stats.alpha` / `stats.pairs` / `stats.correlations` | 显著性水平；成对数值列的配对检验；相关矩阵 | 0.05 / [] / true |
| `figures.max` / `figures.dpi` | 最多图数、分辨率 | 6 / 150 |
| `report.language` / `title` / `answers` | `auto`/`zh`/`en`；标题；对案例问题的直接回答 | auto |
| `contract.fields` / `contract.map` | 覆盖自动识别的合同字段；`{"合同字段": "canonical.path"}` | 自动 |
| `rename` / `revision_note` | 列重命名；本次计划修改的说明（写入台账） | — |

canonical 路径（用于 `contract.map`）：`case_id`、`status`、`run_status`、`input`、`results.cleaned_table`、`results.statistics`、`results.statistics.primary_findings`、`results.statistics.descriptive`、`results.figures`、`results.report`、`evidence`、`evidence.code`、`evidence.environment_versions`、`uncertainty`、`anomalies`、`change_records`。完整结构见 `references/output_contract.md`。

## 5. 决策规则

- **案例要求优先**：案例规定的清洗规则、检验方法、图表类型优先于默认；在 `revision_note` 写明"案例要求 X，覆盖默认 Y"。
- **目标/分组变量**：以任务文字为准；任务未指明时取引擎推断并在 `uncertainty` 中已有记录。
- **异常值**：默认只标记不移除；案例要求移除时用 `drop_target`，并在回答中报告移除行数。
- **检验选择**：残差正态（Shapiro，n≤5000）且方差齐性/组均衡 → t/ANOVA；否则 Mann–Whitney U/Kruskal–Wallis；两两比较 Holm 校正。细节与公式见 `references/statistics.md`。
- **图表**：分组比较用箱线+散点；分布用直方图（标注均值/中位数）；两数值变量用散点+OLS；多数值变量用相关热图；分类用计数柱状图。图题写明 x/y、聚合层级、误差表示与 n。
- **SQLite 多表**：优先案例指定的表；否则按列名重合度选择，其余表记录在 `input.data_files[].tables`，需要时用 `sql_query.py`。
- **编码**：UTF-8 → UTF-8-BOM → GB18030 → Latin-1 顺序尝试，编码与分隔符写入 `input.data_files[].encoding/separator`。
- **重跑**：仅在计划变更或修正错误时重跑；每次重跑在 `revision_note` 写原因，台账与结果整体以最后一次运行为准（`run.log` 保留全部历史）。

## 6. 异常处理

| 情形 | 引擎行为 | Agent 动作 |
|---|---|---|
| case.json 或数据文件缺失 | `missing_material`，若无可读数据则 `failed` | 查案例是否有替代路径；无则如实保留 |
| 空表 / 无非空行 | `run_failure`，`failed` | 报告"材料为空"，不生成伪造结果 |
| 列缺失（目标/分组/字典字段） | `undeterminable`/`data_quality`，角色置空 | 从案例确认正确列名后重跑，或保留说明 |
| 类型不符（数值列含文字） | 自动解析（千分位、%、单位后缀），无法解析置缺失并计数 | 检查 `column_map.json` 的 coercions，必要时用 `constraints` |
| 除零 / 零方差 | 统计量为 NaN，p 为 NaN，记录说明 | 不解释 NaN 结果；在回答中说明不可检验 |
| 编码错误 | 回退编码链，必要时替换字符并记录 `data_quality` | 核对关键列取值是否可读 |
| 数据库连接/查询失败 | 记录错误文本，文件跳过或 `failed` | 用 `sql_query.py --tables/--schema` 核查表名与列名 |
| 权限不足 | `run_failure` 含系统错误 | 在 result.json 写明受限路径与影响范围 |
| 合同字段无法填充 | `undetermined`，值 `{"status":"undetermined","reason":...}` | 能从案例材料补的补上；不能的保留 |
| 预算不足 | 先保证 result.json、cleaned.csv、stats.json 存在 | 停止美化，写 `partial` 与限制说明 |

## 7. 完成标准

- [ ] `result.json` 含 `case_id` 与全部 `output_contract` 字段；`status` 如实；`anomalies` 每条含 type/scope/detail/action。
- [ ] `cleaning_ledger.json` 行数守恒成立；缺失/重复/异常的处理规则与案例要求一致。
- [ ] `stats.json` 记录前提检验、主检验选择理由、效应量、多重比较校正。
- [ ] 图表存在且 `figures.json` 描述与数据一致（PNG + 可编辑 PDF）。
- [ ] `report.md` 第 8 节直接回答案例问题；数字可从 `report_numbers.json` 回溯。
- [ ] `selfcheck.py` 通过；输出目录无凭证、无二进制文档（提交包要求）。

## 8. 文件清单

```
SKILL.md                        本文件
scripts/run_analysis.py         确定性分析引擎（导入→清洗→统计→图表→报告→result.json）
scripts/selfcheck.py            输出完整性/守恒/合同/凭证自检
scripts/sql_query.py            可审计的 SQLite 查询助手
references/rules.md             清洗规则、优先级与台账格式
references/statistics.md        检验选择、前提检验、效应量、多重比较
references/output_contract.md   result.json 规范结构与合同映射规则
references/case_adapter.md      未知 case.json 结构的解析方法与 plan 示例
examples/                       合成示例（输入、调用、标注为示例的输出）
README.md                       使用与方法说明、限制、维护
requirements.txt                依赖与版本
```
