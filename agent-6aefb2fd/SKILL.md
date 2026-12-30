---
name: checkpointed-multistep-scientific-analysis
description: 多表/多来源科研数据的端到端导入、字段与单位对齐、清洗、统计、可视化及同源报告；适用于CSV/JSON/SQLite、可配置字段映射、五阶段SHA-256检查点恢复、失败部分结果和按实际case.json output_contract交付result.json。
---

# 多步骤科研分析：同一证据链贯穿数据、统计、图和报告

## 触发与边界

当任务要求**多表/多来源科研数据端到端分析、字段对齐、缺失/重复/异常清洗、与研究设计匹配的统计、图件、检查点恢复、同源报告或 output_contract**时使用本 Skill。它真正执行五阶段，不是仅给分析建议：

1. `ingest_align`：严格导入 CSV/JSON/SQLite，原字节快照，字段映射、十进制单位换算和显式验证的连接；
2. `clean`：按当案规则处理缺失、范围/IQR 异常、完全重复和冲突主键，保留隔离及字段/行变更证据；
3. `analyze`：描述统计、假设诊断、与设计匹配的可用推断、效应量和不确定性；
4. `visualize`：从落盘的结构化 `results.json` 绘图，图件绑定结构化数据哈希；
5. `report`：从同一 `results.json` 自动渲染正文数字、表格、图和图注，再保留实际 output_contract 全字段。

附近但**不触发**：只美化一张既有图而不分析来源数据；设计新实验/随机化/样本量方案；没有数据论证的论文写作、润色或排版。本 Skill 也不替代因果推断、领域判读、数据库权限治理或任意统计模型。不要用文件名或 Concrete/Iris/Wine 等领域标签猜字段、单位、答案或方法。

## 0. 启动：实际案例与诚实部分结果优先

1. 完整读取实际 `/input/case.json`、当案 `task.md`、材料清单、数据字典和 `environment/resources.yaml`。原样保留 `case_id` 与 `output_contract`；正式案例字段可能不同于合成示例。
2. 工作文件放 `/app/work`，最终输出放 `/app/output`。所有中间脚本、配置、日志都在同一真实 Python 环境运行，不得拼接未执行说明。
3. 把实际要求逐条映射到来源字段、清洗规则、分析设计、图和契约字段。缺字典、缺材料和无法判断分别记录，不能猜造科学语义。
4. `/app/output` 必须不存在或为空。引擎会尽早写入 provisional `result.json`；任何阶段失败均非零退出，保留已完成检查点、失败类别和诚实部分结果，不声称后续阶段成功。
5. 资源路径基于配置文件目录；`${SKILL_ROOT}` 仅指安装后的 Skill 根目录。不要写个人绝对路径，不自动安装依赖。

## 1. 从当案字典生成配置

复制 `schemas/pipeline_config.schema.json` 所述结构到 `/app/work/actual_config.json`。`examples/synthetic_config.json` 只演示接口，不能把合成字段或规则套到正式材料。

### 来源与字段

- `sources[]` 支持 `csv`、`json`（对象数组或 `{"records":[...]}`）和 `sqlite`。SQLite 必须给单只读 `query`，以 `mode=ro` 和 `PRAGMA query_only=ON` 打开。
- 每个原始列在 `fields` 中显式映射为 `name`、`type`。缺映射列、重复目标名、非键列碰撞和空连接键会失败；未映射列只留原快照，不静默进入分析。
- CSV 默认严格 `utf-8-sig`，JSON 默认严格 UTF-8。编码必须有材料依据，禁止 `errors=ignore` 或替换字符吞错。行列数不齐、重复表头、截断 JSON 均失败。
- 数字用 `Decimal` 解析，NaN/Infinity 等非有限输入在导入或分析入口以 `non_finite_numeric` 非零失败，不得转成 null 掩盖。`unit` 定义 `target=source*scale+offset`，保存转换值、参数和逆算值；零比例或不可精确逆算失败。清洗上下限使用**转换后的目标单位**。
- 多表必须按字典声明 `joins`、`on`、`how` 和 `validate`。连接顺序的 `left` 是首表或累计名（如 `measurements+metadata`）。不得为了行数擅自做多对多笛卡尔连接。

### 清洗优先级

引擎依次执行缺失、范围/IQR、重复；每一步都记录前后行数：

- `missing_tokens` 是精确单元格 token，不推断 `-999` 等哨兵。`missing_action` 为 `drop`、`flag` 或 `error`；必填默认 drop，但应由工单明确。
- `valid_min/max` 是包含式边界。`out_of_range_action` 默认 `flag`，只有明确规则才 `drop/null/error`。IQR 默认也只标记，不自动删除真极值。
- 完全重复可 `keep_first`；冲突主键默认 `error`，只有工单允许才 `quarantine_all` 或 `keep_first`。空键不互相归为重复。
- `cleaned.csv` 是统计和绘图唯一清洗数据入口；`quarantine.csv`、`issues.jsonl` 和 `cleaning_summary.json` 对账所有删除/标记。

### 统计与图形

- `analysis.design` 必须来自研究设计：`independent`、`paired` 或 `unknown`。`unknown` 不强行推断，只交付描述性部分结果。
- 两组独立数据：`auto` 根据样本量、Shapiro 诊断和 Levene 诊断选择 Student t、Welch t 或 Mann–Whitney，并给均值差或秩双列相关及可用区间。Student 区间必须用合并标准差 `sp*sqrt(1/na+1/nb)`；Welch 使用分别方差标准误和 Welch–Satterthwaite 自由度，二者不得混用。诊断不是独立性的证明，小样本检验能力有限。
- 三组及以上独立数据：支持普通单因素 ANOVA 或 Kruskal–Wallis；不满足前提时降级 Kruskal。可选 Holm 校正的两两比较。本版不伪装实现 Welch ANOVA。
- 两组配对：需要 `pair_id`、每对每组唯一观测及至少三个完整配对；按差值诊断选配对 t 或 Wilcoxon。多条件重复测量本版只给描述结果。
- 零方差、样本不足、无完整配对等无法计算时说明原因并降级。配置 `ratio` 时聚合分母为零为确定失败，不生成无穷或伪造值。
- `plot.kind:auto` 有组时画箱线图叠加全部清洗观测点，无组时画直方图。不使用隐藏聚合，不从 p 值推实际重要性。图轴和单位来自配置/字段语义。

## 2. 同一环境实际执行

安装环境由调用者按 `requirements.txt` 预先准备，脚本不安装包。正式运行：

```sh
python /skills/weekly-skill/scripts/pipeline.py \
  --config /app/work/actual_config.json \
  --case /input/case.json \
  --output /app/output
```

输出路径已有任何内容时拒绝覆盖；输入始终以只读/快照方式使用。控制台成功记录列出五个 executed stages。状态可以是 `success`、`success_with_limitations`、`partial` 或 `failed`；有待审异常或方法降级不得写成无限制成功。

每个 `checkpoints/*.json` 包含：阶段状态、规则签名、代码 SHA-256、逐项输入/输出相对路径与 SHA-256、行数前后变化、规则、摘要和累计不确定性来源。报告检查点另存根 `result.json`/`report.md` 哈希绑定，根结果保存排除根绑定字段的稳定内容摘要，最终 `manifest.json` 绑定报告检查点文件自身以避免循环哈希。`run_state.json` 记录最近有效阶段与失败阶段；`manifest.json` 汇总产物哈希和依赖版本。

## 3. 中断恢复，不覆盖旧运行

在新/空目录恢复：

```sh
python /skills/weekly-skill/scripts/pipeline.py \
  --config /app/work/actual_config.json \
  --case /input/case.json \
  --output /app/output_recovered \
  --resume-from /app/output
```

只复制旧运行中**连续有效前缀**，且要求当前阶段签名和全部产物哈希匹配。首个失效/缺失阶段及所有下游阶段重新执行；已失效阶段绝不因文件仍存在而跳过。完整恢复也检查根结果哈希，篡改根 `result.json` 会使 report 失效并重建，而不是接受旧根结果。复用导入/清洗时从检查点恢复其累计不确定性，并传到后续统计、报告和根结果。`resume_manifest.json` 和运行日志列出 reused/executed。若需保留正式路径，应由调用者管理新目录，不让引擎覆盖旧证据。

仅修改统计配置会使 `analyze` 及下游失效，保留签名仍匹配的导入和清洗；修改来源或映射则从首阶段重跑。修改代码会使签名全部改变，这是有意的保守行为。

## 4. 同源结果与契约验收

- `stages/03_analyze/analysis.json` 是统计结构化产物。
- `stages/04_visualize/results.json` 加入每组原始绘图值、行 ID、统计引用、图件路径和 SHA-256；绘图程序重新读取此 JSON。
- `report.md` 再由上述 JSON 渲染，不允许手工回填任何正文数值、表格或图注。
- 最终 `/app/output/result.json` 从实际 case 动态构建，保留所有声明字段（包括可选字段）和原样 `case_id`，并含来源、状态、不确定性、变更记录、检查点和产物路径。契约检查递归支持声明类型和嵌套 descriptors；成功结果的必填 null/占位值会触发 `contract_error`，不得编造语义。可选 null 必须符合类型；failed/partial 可留空必填科学字段，但必须有真实 failure/error/uncertainty/limitations 说明。Agent 应按实际字段语义进一步映射已有真实产物。

执行：

```sh
python /skills/weekly-skill/scripts/result_contract.py validate \
  --case /input/case.json --result /app/output/result.json
python /skills/weekly-skill/scripts/independent_check.py --run /app/output
```

独立检查器重新读取 CSV、JSON、SQLite 快照和 SVG/PNG，回算描述统计及支持的推断检验、Student/Welch 均值差区间、十进制单位转换、行数对账、报告表格和图数据哈希，并验证根结果/报告哈希绑定及恢复的不确定性来源。它是内部一致性验证，不是官方评分器。

## 5. 故障定位与部分交付

| 类别 | 行为与恢复 |
|---|---|
| `empty_input` / `empty_join` | 默认非零失败；不伪造统计或空图。只有明确 `allow_empty` 才允许导入后继续降级。 |
| `missing_column` / `field_collision` / `join_validation_failed` | 指出来源、字段或连接；修正映射/关系后从最近有效检查点恢复。 |
| `type_error` / `encoding_error` / `input_corrupt` | 严格失败，指出字段/行列或解码错误；不静默 coercion、不忽略坏行。 |
| `non_finite_numeric` | NaN/Infinity 在导入或分析阶段明确非零失败；不把非有限值转为 null 冒充有效结果。 |
| `division_by_zero` | 统计阶段失败，保留导入和清洗检查点；修正分子/分母规则后恢复。 |
| `database_connection_failed` / `query_failed` | 记录 SQLite 打开或查询错误；不用其他表冒充查询结果。 |
| `permission_denied` / `output_exists` | 如实报告；换有权限的新路径，不提升权限、不覆盖证据。 |
| 设计不明、样本不足、零方差 | 能保留描述结果时降级为 `success_with_limitations`；不能安全执行的核心步骤仍失败。 |

stderr 两行以 `PIPELINE_FAILED:` 和 `PIPELINE_FAILURE_JSON:` 开头，含类别、阶段、消息、恢复提示和有效前缀。失败运行也有 `failure.json`、provisional `result.json` 和失败检查点。只有实际存在的产物才能写入最终来源/路径。

## 6. 最小合成示例与完成标准

`examples/` 提供明确标记的本地合成 CSV、JSON、SQLite 生成器输入、配置和 case；README 给出完整命令。它们不是正式案例、白板或预生成答案。

完成前逐项确认：五阶段均实际执行或有明确失败/降级；字段和单位可逆；行数对账；统计设计有依据；图和报告与结构化结果一致；恢复没有复用失效阶段；重复运行一致；契约全字段通过；限制和人工确认真实。最小示例、依赖版本和本地验证范围见 README 与 SUBMISSION。
