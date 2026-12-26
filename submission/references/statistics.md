# 统计方法：检验选择、前提检验、效应量与多重比较

所有结果写入 `stats.json`，表格版本写入 `descriptive.csv`、`descriptive_by_group.csv`、`tests.csv`、`posthoc.csv`、`correlations.csv`。报告第 4–5 节只渲染这些文件。

## 1. 决策树（分组比较）

```
目标变量数值、分组变量 k 组（2 ≤ k ≤ max_groups，默认 20）
├─ 残差正态性：对 "目标 − 组均值" 做 Shapiro–Wilk（3 ≤ n ≤ 5000）或 D'Agostino–Pearson（n > 5000）
├─ 方差齐性：Levene（Brown–Forsythe，center=median），各组 n ≥ 3 时计算
├─ k = 2
│   ├─ 残差正态 且 方差齐 → Student t（主检验）；同时报告 Welch t 与 Mann–Whitney U
│   ├─ 残差正态 且 方差不齐 → Welch t（主检验）；同时报告 Student t 与 Mann–Whitney U
│   └─ 残差非正态 → Mann–Whitney U（主检验）；同时报告两种 t 检验
└─ k ≥ 3
    ├─ 残差正态 且（方差齐 或 最大/最小组样本量比 ≥ 0.75）→ 单因素 ANOVA（主检验）+ Tukey HSD 两两比较
    └─ 否则 → Kruskal–Wallis（主检验）+ 两两 Mann–Whitney U（Holm 校正）
```

- 两种候选检验都写入 `tests.csv`，`is_primary` 标出主检验；`stats.json#/group_comparison/primary/selection_reason` 写明选择理由。
- 任一组 n < 5 时在 `uncertainty` 中提示功效不足；k 超过 `max_groups` 时只做描述统计并记录 `undeterminable`。
- scipy 不可用时，用置换检验（5000 次重排，`seed=0`）给出 p 值，并在 `uncertainty` 中说明。

## 2. 效应量

| 检验 | 效应量 | 计算 |
|---|---|---|
| Student t | Cohen's d | (m₁ − m₂) / 合并标准差 |
| Welch t | Hedges' g | d × (1 − 3/(4(n₁+n₂) − 9)) |
| Mann–Whitney U | 秩双列相关 r | 2U/(n₁n₂) − 1（U 为第一组相对第二组的统计量，正值表示第一组偏大） |
| 单因素 ANOVA | η² | SS_between / SS_total |
| Kruskal–Wallis | ε² | (H − k + 1) / (n − k) |

## 3. 多重比较

- 两两比较的 p 值统一做 Holm 校正（`p_holm`），显著性判断以 `p_holm < α` 为准。
- 相关矩阵的 Pearson p 值也做 Holm 校正（`pearson_p_holm`）。
- 报告与 `primary_findings` 只对"显著/不显著"下结论时引用校正后的 p 值数量。

## 4. 相关与分类关联

- 数值列两两计算 Pearson r 与 Spearman ρ（成对完整观测，n ≥ 3），按 \|r\| 排序写入 `correlations.csv`。
- 分组变量与其他分类列（唯一值 ≤ 50 且占比 ≤ 0.7）做卡方检验并给出 Cramér's V（最多 3 列）。
- `stats.pairs` 中指定的数值列对做配对 t 检验与 Pearson 相关。

## 5. 解释边界

- p 值只描述"在零假设下观察到当前或更极端数据的概率"，不等于效应大小；结论必须同时给出效应量。
- 残差非正态但样本量大时，参数检验通常仍近似有效；本 Skill 选择秩检验是为了保守，并在 `uncertainty` 中写明前提未满足。
- 置换检验的 p 值带随机性（分辨率 1/5001）；不同 seed 会略有差异。
