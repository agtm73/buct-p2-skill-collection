# Checkpointed Multistep Scientific Analysis Skill

一个可独立运行的文本 Skill 工作副本：在同一 Python 进程链中完成 **导入+字段对齐 → 清洗 → 统计 → 可视化 → 报告**，以五个检查点保存输入/输出、SHA-256、行数、规则和状态。最终报告和图形都由同一结构化 `results.json` 驱动。

## 文件

- `SKILL.md`：Agent 触发、边界、执行与恢复规则。
- `scripts/pipeline.py`：确定性五阶段引擎。
- `scripts/result_contract.py`：实际 `case.json` 模板、嵌套契约字段与声明类型检查；成功结果的必填 null/占位值会失败，诚实 failed/partial 可保留空科学字段。
- `scripts/independent_check.py`：独立回读、统计与 Student/Welch 区间回算、根结果/报告绑定、检查点来源限制、报告和图一致性检查。
- `scripts/make_synthetic_sqlite.py`：仅从文本 CSV 创建合成 SQLite 测试库，不覆盖既有文件。
- `schemas/pipeline_config.schema.json`：配置接口和方法边界。
- `examples/`：最小合成三来源输入、配置和 output_contract 示例。
- `templates/`：实际数据字典与分析工单登记模板。
- `SUBMISSION.md`、`GITHUB_URL.txt`、`requirements.txt`。

## 环境与安装

需要 Python 3.10+（本地验证使用 3.12）及 `requirements.txt` 中依赖。由使用者在运行前安装，例如：

```sh
python -m pip install -r requirements.txt
```

**引擎和示例生成器均不会自动安装依赖，也不需要网络、账号或 API Key。** SQLite 使用 Python 标准库。Matplotlib 使用无界面的 Agg 后端。

## 最小合成端到端示例

以下是本地合成接口演示，不是正式案例结果。建议在新的工作目录复制文本示例，避免向已安装 Skill 写运行时数据库。

```sh
mkdir -p /app/work/synthetic
cp examples/synthetic_* /app/work/synthetic/
python scripts/make_synthetic_sqlite.py \
  --input /app/work/synthetic/synthetic_conditions.csv \
  --output /app/work/synthetic/synthetic.sqlite
python scripts/pipeline.py \
  --config /app/work/synthetic/synthetic_config.json \
  --case /app/work/synthetic/synthetic_case.json \
  --output /app/output
```

在 Windows 本地可将 `/app/work/synthetic` 和 `/app/output` 换成自己的新工作/输出目录；资源相对路径仍由配置文件目录解析。`/app/output` 可不存在或为空，但不得已有任何输出。

合成数据故意包含：原始字段名差异、mg/L→g/L 单位转换、空响应、一条完全重复、同一样本的冲突重复、一个保留并标记的范围外值，以及 CSV/JSON/SQLite 三来源连接。示例推断的独立性只是合成设计声明，不代表现实科研证据。

成功时控制台类似：

```json
{"status":"success_with_limitations","reused_stages":[],"executed_stages":["ingest_align","clean","analyze","visualize","report"]}
```

这只是状态示意，具体数字必须来自实际运行。随后执行：

```sh
python scripts/result_contract.py validate \
  --case /app/work/synthetic/synthetic_case.json \
  --result /app/output/result.json
python scripts/independent_check.py --run /app/output
```

## 输出目录

```text
output/
├── case.snapshot.json
├── config.snapshot.json
├── result.json                 # 实际 output_contract 全字段 + case_id
├── report.md                   # 自动渲染，不手工回填
├── manifest.json               # 依赖版本与产物 SHA-256
├── run_state.json
├── checkpoints/
│   ├── 01_ingest_align.json
│   ├── 02_clean.json
│   ├── 03_analyze.json
│   ├── 04_visualize.json
│   └── 05_report.json
└── stages/
    ├── 01_ingest_align/
    │   ├── snapshots/          # 三来源原字节
    │   ├── normalized_*.csv
    │   ├── aligned.csv
    │   ├── field_mapping.json
    │   ├── unit_conversions.json
    │   └── import_summary.json
    ├── 02_clean/
    │   ├── cleaned.csv
    │   ├── quarantine.csv
    │   ├── issues.jsonl
    │   └── cleaning_summary.json
    ├── 03_analyze/analysis.json
    ├── 04_visualize/
    │   ├── results.json         # 统计 + 绘图值 + 图件哈希
    │   ├── figure_1.svg
    │   └── figure_1.png
    └── 05_report/report.md
```

检查点签名包含代码、上游签名、当前阶段相关配置和来源内容哈希。修改统计配置不会使已匹配的导入/清洗失效；修改来源、字段映射或代码会保守地使相应阶段及下游失效。导入/清洗检查点还持久化累计不确定性，恢复后重新分析时继续写入 `results.json`、报告和根 `result.json`。报告检查点分别绑定根 `result.json` 与 `report.md` 的 SHA-256；为避免循环引用，根结果只保存排除两个根绑定字段的报告检查点规范内容摘要，最终检查点文件哈希由 `manifest.json` 绑定。

## 中断恢复

```sh
python scripts/pipeline.py \
  --config /app/work/synthetic/synthetic_config.json \
  --case /app/work/synthetic/synthetic_case.json \
  --output /app/output_recovered \
  --resume-from /app/output
```

新目录只接收旧运行的连续有效前缀；第一个缺失、签名不同或产物哈希不符的阶段及全部下游重新执行。旧目录不改动。`resume_manifest.json` 记录 reused stages 和首个失效点。完整成功恢复也核验根 `result.json` 与报告检查点的哈希绑定；若根结果被改动，则只复用前四阶段并重建报告和根结果，不会原样接受篡改。

## 真实案例配置步骤

1. 读取实际 case、task、数据字典、材料清单和 output_contract，不依据数据集名称选答案。
2. 用 `templates/data_dictionary.md` 登记原字段、语义、类型、单位、缺失 token、主键和表间关系；未知写未知。
3. 用 `templates/analysis_workorder.md` 登记研究设计、分析目的、异常处理授权、图形意图和契约映射。
4. 参考 `schemas/pipeline_config.schema.json` 创建新 JSON。示例的字段名和阈值不可直接复用。
5. 先运行到新输出，检查失败类别或审查项；修复配置后用新目录和 `--resume-from` 恢复。
6. 运行契约检查与独立检查，人工核对科学语义、假设、图轴、不确定性和变更日志。

## 方法边界

- 独立两组：Student/Welch t 或 Mann–Whitney；Student 均值差区间使用 `sp*sqrt(1/na+1/nb)` 和 `na+nb-2` 自由度，Welch 保留分别方差标准误及 Welch–Satterthwaite 自由度，独立检查器分别回算区间。独立多组：普通 ANOVA 或 Kruskal–Wallis，可选 Holm 两两比较。
- 配对仅支持两组、唯一完整配对；多条件重复测量、Welch ANOVA、复杂混杂/层级模型不会静默替代，交付描述性限制或配置失败。
- Shapiro/Levene 只是诊断，不能证明独立、因果或实际重要性。默认异常只标记，不自动删除。
- 绘图支持分组箱线+全部点和单变量直方图；不是通用图表美化器。
- JSON 不支持任意嵌套记录展开；SQLite 查询需调用者具有读权限。超大表未做流式优化，当前会将数据载入内存。
- output_contract 的通用字段自动映射真实产物，并按声明类型递归检查嵌套 descriptors。所有声明字段（含可选字段）都保留；成功结果的必填字段不得为 null 或占位符，因此无法映射的特殊必填字段会触发 `contract_error`，Agent 必须依据当案语义填入已有真实结果，不可编造。可选 null 必须符合声明类型；failed/partial 的必填科学字段可为空，但必须有真实失败或限制说明。

## 失败与非零退出

缺列、类型错误、NaN/Infinity 等非有限数值（`non_finite_numeric`）、严格编码错误、空表、坏连接、除零、数据库失败和权限错误均给出阶段化 `PIPELINE_FAILURE_JSON`。数值在严格导入和分析入口均检查，序列化不会把非有限值静默改成 null。能在上游保留的结果以 provisional `result.json` 和检查点交付；输出目录非空时直接拒绝且不修改它。不要以删除契约字段、吞异常或手写报告数字来“修复”失败。

本地合成验证的命令、实际结果、依赖版本和限制应记录在题目 `work/`，不纳入 Skill 运行时输入；这类验证不代表官方通过、官方分数或公平 A/B。
