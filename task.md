### 多步骤数据分析 Agent：科研数据分析：给出结果，也保留计算依据

#### 1. 题目介绍

你需要围绕“多步骤数据分析 Agent”制作一个可被 Agent 调用的 Skill，在组织方提供的 3 个固定科研案例上完成实际任务，并交付能够被复核的结果。  
对固定科研数据完成清洗、统计、可视化、代码执行、多步骤分析或数据库查询，输出可复核的结果和规则。

组织方为本题准备 3 个固定案例。每个案例包含任务说明、科研材料、必要的输入约束和评分所需的证据范围；案例会以相同内容分别交给基础 Agent 和加载参赛 Skill 的 Agent。你不需要自带正式测试案例，也不需要提交预先写好的答案。

1. 先读取数据字典、字段语义和约束。
2. 完成题目要求的数据处理或分析步骤。
3. 保留原始值、规则、结果、图表/代码和质量检查。
4. 对缺失、异常、查询失败和无法解释的结果明确说明。

科研人员交给 Agent 的往往不是一道干净的编程题，而是一批原始表格加一句需求：这份实验记录里缺失值和重复记录怎么处理，几个分组之间有没有差异，结果该画成什么图，最后能不能给我一份能放进组会材料的说明。这类任务的真实形态是多步骤编排——导入数据、核对字段、清洗、做统计、出图、写报告，每一步都依赖上一步的产物，任何一步口径走偏，后面的数字和图形就整体失真。

现有 AI Agent 或工具在这个链条上常见的问题是：任务边界不清，不知道要读到哪张表、算到哪一列；输入输出不固定，换一份同结构的数据就跑不动；过程不可复核，只剩下一个结论和一张截图；关键证据缺失，清洗掉了多少行、按什么规则筛的、异常值怎么定的都说不清；失败后无法定位或恢复，只能从头再来。结果是结果难以进入真实科研流程，科研人员仍然要自己重做一遍。

本课题聚焦数据导入、清洗、分析、可视化和报告生成的多步编排，要求把一个真实、高频、可检查的任务做成可复跑的 Benchmark，或做成可运行的 Skill、插件或轻量工作流。成果必须明确输入、输出、完成标准、适用边界和不适用情况；不要求覆盖整个领域，但必须在本课题场景中形成独立、可核验的新增价值。

题集原则上覆盖缺失值、异常值、重复记录、统计假设、图表选择、代码运行、数据库字段等检查点，并覆盖不同输入类型、任务难度和典型失败。涉及主观判断时，须写明参考答案、来源定位、可接受范围和不确定性；涉及数值、结构或操作结果时，须保留可复核的金标准、日志或版本记录。

可选择的突破方向：  
优先考虑以下五个方向，也允许提出其他具有明确科研价值的分析任务。

1. 数据导入与字段对齐： 处理多表、多来源、多版本数据的读入，识别字段名不一致、类型混淆、单位与量纲差异、跨表主键对不齐等问题，并输出可核对的字段映射。
2. 清洗与异常处理： 明确缺失值填补或删除、异常值判定、重复记录合并的规则与优先级，记录每一步对行数和分布的影响，避免静默丢数据。
3. 统计分析与假设校验： 根据数据结构选择合适的描述统计与推断方法，校验检验前提（分布、独立性、样本量、多重比较），并在报告中说明选择依据。
4. 可视化与图表选型： 按数据形态和结论意图选择图型，保证坐标轴、聚合层级、误差表示与底层数据一致，避免图形放大或掩盖差异。
5. 报告生成与数字回填： 把分析结果自动写入报告，保证正文数字、表格与图形同源，可回算、可更新，并保留版本与口径说明。

参赛者只需要选择一个明确问题，形成能够真实运行、独立验证、持续改进的最小成果。

平台固定运行 3 个案例，比较不加载 Skill 与加载参赛 Skill 时的实际结果。双方使用相同案例输入、任务要求和可比条件；需要相对比较的评分项使用组织方预先固定的白板。白板是对照结果，不是参赛者答案。

#### 2. 评分维度概要

原题满分 **100 分**。GitHub 公开作品链接为额外附加分，最高加 **5 分**。综合三个固定案例的实际表现和提交材料评分，各评分项只计一次；本节只展示评分维度、分值和考察内容，不展示内部详细分档。

| 评分维度 | 分值 | 评分点及分值 | 考察内容 |
|-|-|-|-|
| 实际效果 | 40 分 | 任务完成度 15 分；结果正确性 15 分；结果完整性 5 分；结果可核验性 5 分 | ** 评价是否把一条真实分析任务从原始表推进到可交回的报告，导入、清洗、分析、可视化、报告五段是否真的在同一环境里串通。**；** 评价数值、统计口径与图形是否算对，处理规则是否与实际执行一致。**；** 评价题目要求的字段、检查点与产物是否覆盖。**；** 评价证据链是否完整到可以重跑，而不是只能看结论。** |
| 使用增益 | 25 分 | 质量增益 15 分；效率增益 5 分；增益可验证性 5 分 | ** 评价相同输入、相同工具权限下，加载作品后相比基础 Agent 的分析质量是否稳定提升。**；** 评价是否减少人工改代码、补字段、重跑次数和端到端耗时。**；** 评价是否用公平对照证明质量或效率改善。** |
| 创新增益 | 15 分 | 新增能力 5 分；方法改进 5 分；创新证据 5 分 | ** 评价是否形成基础 Agent 或现有方案不具备、或难以稳定实现的能力。**；** 评价步骤编排、检查点设计、失败回退等方法是否带来实质改进。**；** 评价是否证明创新点相对已有方案的边界和价值。** |
| 可靠体验 | 10 分 | 调用与易用性 3 分；运行稳定性 4 分；异常处理 3 分 | ** 评价 Agent 是否能正确触发和调用，用户是否能按说明跑完一条完整分析链。**；** 评价在不同数据形态、不同数据规模和重复运行下能否持续产出可用结果。**；** 评价对空表、列缺失、类型不符、除零、编码错误、数据库连接失败、权限不足等情况的识别与处置能力。** |
| 生态贡献 | 10 分 | 文档完整性 3 分；资源可复用性 4 分；分享推广价值 3 分 | ** 评价使用说明、字段字典、环境依赖、示例、边界和维护信息是否齐全。**；** 评价脚本、题集、样例数据、字段字典、评分表等资源能否被他人直接部署和复跑。**；** 评价是否沉淀可迁移的分析流程、案例与真实应用价值。** |

质量与增益以平台固定案例、基础 Agent/Skill Agent 对照结果和可核验记录为依据；文字自述不能替代实际运行证据。

**GitHub 公开作品链接（5 分）**　提交本题作品的 GitHub 公开链接。评审无需登录即可打开链接并找到本次提交的作品，得 5 分。缺交或经核实链接无效，本项得 0 分，其他评分项按原规则计分。

#### 3. 交付要求

**提交材料**

参赛者只提交 Skill 及其必要资源；平台统一使用本题固定的 3 个案例运行 Skill。

| 材料 | 必需内容 | 交付标准 |
|-|-|-|
| Skill 本体 | `SKILL.md`，以及实际使用的提示、规则或处理流程；写清用途、适用条件、调用方式、输入输出和异常处理。 | 平台能据此加载并执行给定案例，不能用预制答案代替实际运行。 |
| 运行必需的脚本与资源 | 实际依赖的脚本、配置、模板、词表或其他资源；写清版本、安装方式、路径、来源和使用条件。 | 文件齐备、路径有效，不依赖作者未说明的个人文件或手工操作。 |
| 使用与方法说明 | 完整调用步骤、输入输出解释、关键方法、适用场景、限制、失败处理和自查方法。 | 其他人或 Agent 可按说明独立使用，说明与提交版本一致。 |
| 最小调用示例 | 至少一组输入、调用方式和示意输出；示意输出须标明为示例。 | 足以说明接口和完整使用流程，不冒充正式案例结果。 |

**Skill 运行后的输出要求**

每个案例返回一份结构化结果，保留输入标识、主结果、证据/来源定位、运行状态和不确定性。

| 内容 | 字段与要求 |
|-|-|
| 分析结果 | 清洗表、统计结果、图表、代码或查询结果；完成标准：结果与数据字典、规则和任务一致 |
| 质量与复现证据 | 原始快照、规则表、日志、代码和版本；完成标准：他人可复算，报告数字与结果一致 |
| 异常说明 | 缺失、异常、失败查询、无法解释和人工确认；完成标准：不静默修改或掩盖异常 |

正式测试案例、白板和测评结果由平台提供或生成，参赛者无须另交三个测试案例、白板或预先生成的正式答案。材料缺失、无法判断和运行失败要分别说明。

**本题作品的 GitHub 公开链接**　请在提交材料中填写作品所在的 GitHub 仓库、目录或文件链接。如一个仓库包含多个作品，请直接链接到本题作品所在位置，或在链接旁注明目录或文件名。提交前请用未登录 GitHub 的浏览器窗口打开一次，确认能看到作品。

请在提交目录根路径放置 `GITHUB_URL.txt`，第一行写 GitHub 链接。如需指定作品文件，可在第二行写本次提交目录中的相对文件路径。

## 提交说明

请在提交包根目录放置一个 `SUBMISSION.md`，用文本说明本次作品，至少写清三块内容：

- **好任务**：这道题解决什么真实问题，为什么值得做。
- **好作品**：方案或 Skill 怎么用，关键流程、输入输出和适用条件。
- **好效果**：有无对比（如与基础 Agent、原始方案对照），效果如何。

提交包只收文本类文件；提交 pdf、docx、pptx 等二进制文档按提交包不合法处理。`SUBMISSION.md` 及任何提交文件中不得写入账号凭证或 API Key。

## Harbor技术提交约定

# Runtime contract
This is a Skill authoring task. Create /app/submission/SKILL.md and any required text resources. Use valid name/description YAML frontmatter. Do not submit prepared answers or formal test outputs. The evaluator installs the actual Skill under /skills/weekly-skill, then runs official DeepSeek Harness on each fixed original case.

At execution time original input is /input/case.json and task.md. Material and artifacts are provided according to the topic; PDF parsing receives the actual PDF without a pre-extracted answer layer. Read actual files instead of assuming source content from labels. Work under /app/work; final actual results and editable artifacts belong under /app/output, including result.json with all original output_contract fields and case_id. Include honest status, sources, uncertainty and change records. Editable Office/slide/diagram outputs should also have real rendered PDF/PNG previews for inspection. A partial result must identify its limits. Do not fabricate missing software state or scientific data.

Model, source/case versions, runtime, budgets and actual native traces are recorded by the platform; do not invent benchmark scores. Execution budget: 64 model requests, 900 seconds, 16384 tokens per response including reasoning. Save honest partial deliverables early and improve incrementally. Three cases, three repetitions per condition; actual service failures are paused separately. The platform provides/generates any required comparison; participants do not provide hidden tests or whiteboards. Skill resources: at most 50 UTF-8 text files, 500KB each and 2MB total, no symlinks. Runtime artifacts may be binary and are retained independently of final JSON validity.

实际输入文件和原论文是事实依据；不依据错误的领域标签补造数据。


Provided resources and preinstalled tools are listed in `environment/resources.yaml`.


## Current concrete dataset cases
Organizer-authorized case repair: repeated three-row placeholders superseded by complete attributed UCI Concrete(1030), Iris(150, explicit bezdek source variant), Wine(178) snapshots and actual SQLite databases. Original task/16rubric unchanged; original paper cases and old baselines are not relabelled as this new dataset version. No claim that Lin approved these new cases is made.
