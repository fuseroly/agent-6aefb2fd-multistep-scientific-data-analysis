# example-treatment · 多步骤数据分析报告

- 案例编号: `example-treatment`
- 运行状态: **complete** (完成)
- 生成时间: 2026-12-26T11:42:35+00:00
- 分析引擎: multistep-scientific-data-analysis v1.0.0

## 1. 任务与输入
比较三种处理 (treatment) 的产量 yield_g 是否有差异；说明缺失值与重复记录的处理方式，给出检验、图与结论。

| file | role | kind | table | rows | cols | encoding | sep |
|---|---|---|---|---|---|---|---|
| treatment_example_synthetic.csv | primary | csv |  | 38 | 4 | utf-8 | , |

## 2. 字段对齐与数据概况
原始数据 38 行 × 4 列；清洗后 34 行 × 4 列（含 _outlier_/_was_missing_ 标记列）。

目标变量=`yield_g`, 分组变量=`treatment`, 主键=`sample_id`

| field | column | match | type | unit |
|---|---|---|---|---|
| sample_id | sample_id | exact | identifier |  |
| treatment | treatment | exact | categorical |  |
| yield_g | yield_g | exact | numeric | g |
| ph | ph | exact | numeric |  |

## 3. 清洗规则与影响
行数守恒：原始数据 38 行 = 清洗后 34 行 + 移除 4 行。

| step | rule | rows_before | rows_after | rows_removed | cells_changed |
|---|---|---|---|---|---|
| drop_exact_duplicates | remove rows identical in all columns (keep first) | 38 | 36 | 2 |  |
| drop_missing_target | remove rows where the target 'yield_g' is missing | 36 | 34 | 2 |  |
| impute_missing | missing in 'ph' imputed with median = 6.48; indicator column _was_missing_ph added | 34 | 34 | 0 | 1 |
| flag_outliers | IQR rule (1.5×IQR outside Q1/Q3) or robust \|z\|>3.5 → flag column _outlier_<col>; rows kept | 34 | 34 | 0 |  |

缺失值明细见 `missing_values.csv`；被剔除的列：无；插补记录：1 列。异常值策略：`flag`（标记列 `_outlier_<col>`，默认不移除）。

## 4. 统计方法与前提检验
检验选择规则：对分组均值残差做正态性检验，对方差做 Levene 检验；残差正态且方差相等/样本均衡时用参数检验（t / ANOVA），否则用秩检验（Mann–Whitney U / Kruskal–Wallis）；两两比较用 Holm 校正。α = 0.05。

| test | stat | p | n | scope |
|---|---|---|---|---|
| Shapiro-Wilk | 0.9725 | 0.5349 | 34 | residuals of target after group means |
| Levene (Brown–Forsythe) | 1.08 | 0.3519 | NA | variance homogeneity across groups |

## 5. 结果
- 按 treatment 分组比较 yield_g：one-way ANOVA（F=9.303, p=6.846e-04, n=34, df=2,31），检出显著差异（α=0.05）；效应量 eta²=0.3751。
- 组 B: n=12, 均值=12.43, 标准差=1.376
- 组 C: n=12, 均值=10.47, 标准差=1.731
- 组 A: n=10, 均值=9.984, 标准差=1.044
- 多重比较（Holm 校正）后显著的两两对比 2/3 组
- 最强线性相关：yield_g 与 ph，Pearson r=-0.4536（p=0.007054, n=34）

**分组比较**

| comparison | test | stat_name | stat | p | effect | effect_value | is_primary |
|---|---|---|---|---|---|---|---|
| across 3 groups | one-way ANOVA | F | 9.303 | 6.846e-04 | eta² | 0.3751 | True |
| across 3 groups | Kruskal–Wallis | H | 13.17 | 0.001378 | epsilon² | 0.3605 | False |

**两两比较（Holm 校正）**

| group_a | group_b | test | mean_diff | p_raw | p_holm | significant_holm |
|---|---|---|---|---|---|---|
| A | B | Tukey HSD | -2.445 | 0.001073 | 0.003218 | True |
| A | C | Tukey HSD | -0.4885 | 0.7078 | 0.7078 | False |
| B | C | Tukey HSD | 1.957 | 0.005937 | 0.01187 | True |

**描述统计**

| variable | n | missing | mean | sd | median | q1 | q3 | min | max |
|---|---|---|---|---|---|---|---|---|---|
| yield_g | 34 | 0 | 11.02 | 1.756 | 10.86 | 9.812 | 11.98 | 7.95 | 15 |
| ph | 34 | 0 | 6.473 | 0.2548 | 6.48 | 6.325 | 6.647 | 5.86 | 6.93 |

## 6. 图表
![图1 各 treatment 组的 yield_g 分布（每点一个观测，箱体为四分位距，菱形为均值）](figures/fig1_group_comparison.png)

*图1 各 treatment 组的 yield_g 分布（每点一个观测，箱体为四分位距，菱形为均值）* — 类型：box+strip；x：treatment；y：yield_g；聚合：raw observations per group；误差表示：box=IQR, whiskers=1.5×IQR, mean marker；n=34。可编辑版本：`figures/fig1_group_comparison.pdf`

![图2 yield_g 的分布直方图（虚线均值，点线中位数）](figures/fig2_hist_yield_g.png)

*图2 yield_g 的分布直方图（虚线均值，点线中位数）* — 类型：histogram；x：yield_g；y：—；聚合：counts in 7 equal-width bins；误差表示：none；n=34。可编辑版本：`figures/fig2_hist_yield_g.pdf`

![图3 ph 的分布直方图（虚线均值，点线中位数）](figures/fig3_hist_ph.png)

*图3 ph 的分布直方图（虚线均值，点线中位数）* — 类型：histogram；x：ph；y：—；聚合：counts in 7 equal-width bins；误差表示：none；n=34。可编辑版本：`figures/fig3_hist_ph.pdf`

![图4 yield_g 与 ph 的散点图及最小二乘直线](figures/fig4_scatter.png)

*图4 yield_g 与 ph 的散点图及最小二乘直线* — 类型：scatter+OLS；x：yield_g；y：ph；聚合：raw observations；误差表示：none (OLS line drawn, no CI band)；n=34。可编辑版本：`figures/fig4_scatter.pdf`

![图5 数值变量 Pearson 相关矩阵](figures/fig5_correlation.png)

*图5 数值变量 Pearson 相关矩阵* — 类型：correlation heatmap；x：yield_g, ph；y：—；聚合：pairwise complete Pearson r；误差表示：none；n=34。可编辑版本：`figures/fig5_correlation.pdf`

![图6 各 treatment 组的样本量](figures/fig6_counts.png)

*图6 各 treatment 组的样本量* — 类型：bar (counts)；x：treatment；y：—；聚合：row counts per category；误差表示：none；n=34。可编辑版本：`figures/fig6_counts.pdf`

## 7. 异常与不确定性
未记录到异常。

- **multiple comparisons**：3 pairwise tests; Holm-adjusted p-values reported（影响：use p_holm for decisions）

## 8. 对任务问题的回答
1. 示例回答：三种处理的产量差异及效应量以 test_results 为准（本例为合成数据，仅演示接口）。

## 9. 复现说明
- 命令: `python <skill>/scripts/run_analysis.py --case <skill>/../submission\examples\case.example.json --config <plan.json> --out <skill>/../dev\runs\example_out --work <skill>/../dev\runs\example_work`
- 环境: Python 3.15.2; numpy 2.5.5; pandas 3.1.2; scipy 1.18.1; matplotlib 3.11.2
- 产物: cleaned.csv, cleaning_ledger.json, column_map.json, correlations.csv, descriptive.csv, descriptive_by_group.csv, environment.json, figures.json, figures/fig1_group_comparison.pdf, figures/fig1_group_comparison.png, figures/fig2_hist_yield_g.pdf, figures/fig2_hist_yield_g.png, figures/fig3_hist_ph.pdf, figures/fig3_hist_ph.png, figures/fig4_scatter.pdf, figures/fig4_scatter.png, figures/fig5_correlation.pdf, figures/fig5_correlation.png, figures/fig6_counts.pdf, figures/fig6_counts.png, missing_values.csv, posthoc.csv, result.json, stats.json, tests.csv
- 完整台账与日志: `cleaning_ledger.json`, `stats.json`, `figures.json`, `report_numbers.json`, `environment.json`, `../example_work/run.log`
