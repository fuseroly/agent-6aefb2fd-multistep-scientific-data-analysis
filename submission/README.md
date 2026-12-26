# multistep-scientific-data-analysis — 使用与方法说明

版本 1.0.0 · Skill 本体见 `SKILL.md` · 评测安装路径 `/skills/weekly-skill` · 许可：MIT（本仓库原创部分）

## 1. 这是什么

一个给 Agent 用的多步骤科研数据分析 Skill。输入是案例文件（`case.json` + `task.md`）与表格数据（CSV/TSV/SQLite/JSON/XLSX），输出是**可复核**的清洗表、统计结果、图表、同源数字报告和按案例 `output_contract` 组织的 `result.json`。核心是一个确定性引擎 `scripts/run_analysis.py`，Agent 只负责读案例、写计划、处理异常、补充案例特有要求和自检。

### 适用场景

- 组间比较（两种或多种处理/类别在某数值指标上的差异），需要前提检验、效应量与多重比较校正。
- 多个数值变量的相关结构与分布描述。
- 需要明确交代缺失值、重复记录、异常值如何处理，并保留行数守恒证据的清洗任务。
- 需要把分析结果写成报告并保证正文数字与表格、图形一致。

### 不适用

- 非表格数据（图像、音频、自由文本语料）。
- 需要领域专用模型（结构方程、生存分析、机器学习预测、贝叶斯层次模型）的任务；此时只能复用本 Skill 的台账与合同规范，分析本身需另写代码。
- 没有任何数据文件、只要求写作的任务。

## 2. 安装与依赖

```bash
pip install -r requirements.txt          # numpy, pandas, scipy, matplotlib（xlsx 另需 openpyxl）
```

- Python ≥ 3.9。引擎在 Windows 与 Linux 下均测试过路径处理；评测环境为 Linux（`/input`、`/app/work`、`/app/output`）。
- 无需网络、无需 API 密钥。scipy 缺失时退化为置换检验；matplotlib 缺失时跳过图表；pandas/numpy 缺失时写出 `status=failed` 的 result.json 并说明原因。

## 3. 调用步骤

```bash
# 1) 解析案例：数据文件、字典、合同字段、角色推断（不运行）
python <skill>/scripts/run_analysis.py --case /input/case.json --plan-only --out /app/output --work /app/work

# 2) 写 /app/work/plan.json（字段见 SKILL.md 第 4 节；可只写需要覆盖的字段）

# 3) 运行
python <skill>/scripts/run_analysis.py --case /input/case.json --config /app/work/plan.json --out /app/output --work /app/work

# 4) 自检（必须 PASSED）
python <skill>/scripts/selfcheck.py --case /input/case.json --out /app/output

# 可选：需要自定义 SQL 时
python <skill>/scripts/sql_query.py --db /input/data.db --tables
python <skill>/scripts/sql_query.py --db /input/data.db --sql "SELECT ..." --out /app/output/queries.json --csv /app/output/code/q1.csv
```

命令行参数可替代 plan 字段：`--target --group --id --table --query --data --outlier-policy --missing-threshold --no-impute --no-stats --no-figures --no-report --language --answers <file> --seed`。

退出码：`0` 完成，`2` 部分完成（有异常记录），`1` 失败（result.json 仍写出，`status=failed`）。

## 4. 输入输出解释

### 输入

- `case.json`：结构不固定，引擎按候选键名读取 `case_id`、任务文字、数据字典、输出合同、数据路径（见 `references/case_adapter.md`）。读不到的信息由 Agent 在 `plan.json` 中补充。
- 数据文件：CSV/TSV/TXT（编码回退 UTF-8 → UTF-8-BOM → GB18030 → Latin-1；分隔符按表头计数判定；跳过 `#` 注释行）、SQLite（多表自动选主表，记录其余表）、JSON（记录列表）、XLSX（需 openpyxl）。

### 输出（`/app/output`）

| 文件 | 内容 | 可核验点 |
|---|---|---|
| `result.json` | 按 output_contract 组织：`case_id`、`status`、主结论、清洗表、统计、图表、证据、不确定性、异常；非严格合同下另附 `run_status`/`input`/`change_records`/`notes` | 字段齐全；`status` 与异常一致 |
| `result_full.json` | 仅严格 JSON-schema 合同时生成，保存完整 canonical 记录 | 与 result.json 中对应字段一致 |
| `cleaned.csv` | 清洗后数据，含 `_outlier_<col>`、`_was_missing_<col>`、`_duplicate_key` 标记列 | 行数 = 原始 − 台账移除之和 |
| `cleaning_ledger.json` | 每一步的规则、参数、行数前后、修改单元格数 | 行数守恒 |
| `missing_values.csv` / `column_map.json` | 缺失明细；字段映射、类型转换、角色 | 与字典对照 |
| `stats.json` | 前提检验、候选检验与主检验选择理由、效应量、相关、分类检验、主结论 | p 值 ∈ [0,1]，与 tests.csv 一致 |
| `descriptive.csv` / `descriptive_by_group.csv` / `tests.csv` / `posthoc.csv` / `correlations.csv` | 表格版结果 | 可直接复算 |
| `figures/*.png` + `*.pdf` / `figures.json` | 图表及其规格（类型、x/y、聚合层级、误差表示、n） | 规格与数据一致 |
| `report.md` / `report_numbers.json` | 报告；每个数字的来源路径 | 数字可回溯 |
| `environment.json` | Python/numpy/pandas/scipy/matplotlib 版本、平台 | 复现环境 |
| `selfcheck.json` | 自检结果 | critical_failures = 0 |

## 5. 关键方法

1. **计划—引擎分离**：Agent 的判断（角色列、主表、清洗策略、合同映射、回答）集中在 `plan.json`，引擎确定性执行；重跑即重现，`run.log` 保留历史。
2. **带台账的清洗**：固定顺序 R0–R11（哨兵、约束、重复、目标缺失、列缺失、插补、异常值标记、守恒校验），默认不删异常值、不静默改数（`references/rules.md`）。
3. **前提检验驱动的统计选择**：残差正态性 + 方差齐性/组均衡决定 t/ANOVA 或秩检验，两种候选都报告，两两比较 Holm 校正，效应量必报（`references/statistics.md`）。
4. **数字同源的报告**：报告由模板 + 结果文件渲染，`report_numbers.json` 记录来源；自检 C8 验证覆盖率。
5. **合同映射**：自动识别 JSON Schema / 字段列表 / 文本三种合同形态；字段名启发式映射到 canonical 路径，无法映射的填 `undetermined` 并记入异常（`references/output_contract.md`）。

## 6. 限制

- 推断的角色（目标/分组/主键）在任务未指明时依赖列名关键词，可能出错；`roles_inferred` 与 `uncertainty` 会提示，应由 Agent 核对。
- 字段对齐基于名称匹配，不处理单位换算（字典里的单位只用于展示）；需要换算时在 `code/` 中处理并记录。
- 相关分析只做 Pearson/Spearman，不做因果推断；分组比较只做单因素设计，不含协变量、重复测量或配对分组设计（`stats.pairs` 支持两列配对 t 检验）。
- 图表类型固定为五类，不生成交互图；CJK 字体缺失时中文标签可能显示为方框（图题与报告文字不受影响）。
- 置换检验的 p 值带随机性（分辨率 1/5001）。

## 7. 失败处理

| 情况 | 结果 |
|---|---|
| case.json 或数据缺失 | `missing_material` 异常；无可读数据时 `status=failed`，result.json 仍含合同字段（未定项标注原因） |
| 空表 / 非数据库文件 / 损坏 | `run_failure` 异常，记录错误文本；继续处理其他数据文件 |
| 列缺失 / 合同字段无法映射 | `undeterminable`，说明原因；Agent 可改 plan 重跑 |
| 类型不符 / 编码异常 | 自动转换或回退编码，并记录 `data_quality` |
| 除零 / 零方差 | 统计量与 p 为 NaN，在结果中保留 NaN 并说明不可检验 |

排障顺序：读 `SUMMARY` → `result.json.anomalies` → `/app/work/run.log` → 修 plan 重跑。

## 8. 自查方法

`selfcheck.py` 的 10 项检查见脚本头注释；关键项：合同字段齐全（C3）、行数守恒（C5）、p 值范围（C6）、图表存在（C7）、报告数字可回溯（C8）、无凭证（C10）。`critical_failures=0` 方可交付；警告项需逐条判断。

## 9. 本地测试记录（合成数据）

在与官方案例同结构的**合成**数据上完成回归（`dev/` 目录，未随提交包提交）：

| 场景 | 结果 |
|---|---|
| Iris 型 CSV（153 行，3 重复，6 缺失，字典 + 9 字段合同） | `complete`；ANOVA F=1722；6 图；自检通过 |
| Wine 型 SQLite（178 行，两张表，严格 JSON-schema 合同 8 字段） | `complete`；result.json 仅含声明字段；自检通过 |
| Concrete 型 CSV（1045 行，15 重复，20+5 缺失，千分位字符串，无分组） | `complete`；目标推断；1045→1030；自检通过 |
| GBK 编码中文列名 | `complete`；中文报告；自检通过 |
| 缺失文件 + 伪数据库 + 空表 | `failed`；三类异常分别记录；合同字段标注未定 |
| `sql_query.py` 正常/错误 SQL | 正常返回 3 行并记录；错误 SQL 记录错误文本，退出码 1 |

官方 3 个案例的数据在本地不可下载（`challenge.json` 的 `datasets` 为空），因此**未在官方数据上运行**；上述测试只证明流程与异常处理在同结构数据上可用。

## 10. 维护

- 版本号在 `scripts/run_analysis.py` 的 `SKILL_VERSION`；修改规则时同步更新 `references/rules.md`、`references/statistics.md` 与本文件的测试记录。
- 扩展点：新增清洗规则 → `clean()` 中按顺序插入并调用 `ctx.step()`；新增图表 → `make_figures()`；新增合同映射 → `CONTRACT_HEURISTICS`；新增案例键名 → `build_plan()`/`extract_*()`。
- 联系方式/维护者：见仓库 `GITHUB_URL.txt`。
