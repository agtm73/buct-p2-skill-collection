---
name: research-aggregate-cleaning
description: 字典和清洗工单优先的科研公开聚合表转录清洗。用于缺失/ND/低于检出限/真0区分、异常QC、真实主键与近似重复、编码与单位可逆转换、字段级日志、质量报告及case.json output_contract结果交付；禁止总体推断和均值等插补。
---

# 科研聚合表清洗：先证据，后转换，再对账

## 0. 不可突破的边界

- 本 Skill 处理**已发表聚合表的转录及其显式存储/编码故障**，不是原始个体实验。不得由聚合值推断总体统计、显著性、代表性或实验结论。
- **先读实际数据字典、字段语义、每指标单位/QC 规则和清洗工单，再读值并决定动作。**不依据文件名、领域标签或“常见做法”猜规则。
- 不用均值、中位数、0、LOD/2、邻近值或模型填补缺失/无效源值。`未检测`、`低于检出限`、`录入缺失`、真 `0` 必须分开。
- 不假定存在 `quality-gold.md`；存在与否都不是完成清洗的前提。不寻找隐藏答案，不把示例配置当作正式案例规则。
- 实际输入、原论文/原表和工单是事实依据。材料缺失、无法判断、运行失败分别记录；保留诚实部分结果，不编造科学数据、软件状态或测评分数。

## 1. 启动与证据清单（按顺序）

1. 完整读取 `/input/case.json` 和实际 `task.md`，记录原样 `case_id`、`output_contract`、任务要求及材料列表。实际路径不同时，以案例给出的路径为准，不虚构文件。
2. 在 `/app/work` 工作，最终真实结果与可编辑产物放 `/app/output`。先确保 `/app/output/result.json` 有诚实状态；部分结果也必须含 `case_id`、来源、状态、不确定性和变更记录。
3. 列出实际输入并识别：原表/出版物、转录表、数据字典、工单、每指标单位/QC 表。PDF 用实际 PDF 文本/OCR/渲染工具读取，不能把标签当内容。记录文件名、SHA-256、出版物/表号/行列或页码等来源定位。
4. **完整阅读字典与工单后才配置清洗。**把每个要求映射到输出契约字段与验收检查。模板只用于登记未知，不得补造缺失语义。
5. 若为多表，保留表间来源与键关系；每张表独立运行，禁止未经字典确认的跨表拼接。

可先输出最小骨架，但不得在运行后仍保留占位符：

```powershell
python /skills/weekly-skill/scripts/result_contract.py template --case /input/case.json --output /app/work/result.template.json
```

该命令只生成待填工作模板，不生成科学结果。

## 2. 把字典和工单变成当案规则

复制 `config/cleaning_rules.example.json` 到 `/app/work/<table>.rules.json`，按实际字段改写。其 `schema_version` 为 `1.0`，结构见 `schemas/cleaning_rules.schema.json`。规则须能定位回字典/工单，不得为追求“干净”而新增规则。

### 2.1 缺失与异常

- 在 `fields.<name>.sentinels` 中逐个登记**原文 token**及含义。只有字典明确说明时，才把 `-999` 等映射为 `entry_missing`。
- `ND` 用 `not_detected`；`<0.01` 等用 `below_detection_limit` 并在 `lod` 保存阈值；空白按字典配置 `blank_state`，未知用 `unclassified_missing`。
- 数值 `0` 不配置为 sentinel，引擎标为 `true_zero` 并保留数值 0。上述其他状态及非法数值/单位均输出空单元格，原值仍在快照和 `<field>__raw` 中；绝不插补。
- `valid_min`/`valid_max` 是**目标单位下**的包含式上下限，可用 `min_inclusive`/`max_inclusive` 改为排除。默认 `out_of_range_action: flag` 保留真高值候选；只有工单明确时才用 `null` 或 `error`。不按 IQR/正态性擅自删除公开聚合值，不盖帽。
- 同一值列若各指标规则不同，使用 `row_overrides`：`when` 指定指标字段及原值，必要时用 `match_normalization`；`fields` 只覆盖该指标的 sentinel、单位、QC 等。不得把一个指标的检出限或范围套给全表。覆盖 ID 会进入字段日志和报告。

### 2.2 真实主键、重复与人工确认

- `primary_key` 只能来自字典/工单的真实标识组合。字段的 `trim`、`unicode_nfkc`、`casefold` 等规范化必须可解释，原键保留。
- 完全相同的源行默认 `identical_policy: keep_first`，其余进隔离表并留组日志。
- 冲突主键默认 `conflicting_policy: review`，**不擅自选一条**。仅工单明确允许时才选 `keep_first`、`keep_most_complete`（有效非缺失字段数，平手取最早源行）或 `quarantine_all`。
- `near_key_fields` 仅生成 `near_candidate`，所有候选保留且 `__requires_review=True`；相似文本不是删除依据。主键缺失单列标记，不把空键归为同组。

### 2.3 编码、格式、日期和单位

- `source.encoding` 默认 `utf-8-sig`，严格解码，不用替换字符吞掉错误；其他编码必须有实际依据。分隔符可显式指定。
- 乱码只用字典/工单给出的 `text_repairs` 做**整格精确、可逆**映射（键为整个原始单元格）；不要凭视觉猜修整列。原字符串和修复动作均保留。未被修复但可按 UTF-8→cp1252/latin-1 误解码规律还原的文本，引擎只标 `suspected_mojibake`、原值不变并进入人工确认，不自动修复。
- 数值用十进制解析，不经二进制浮点；千分位/小数点规则须显式配置。日期只接受 `input_formats`。时区可用 `+08:00` 等固定偏移，或有 zoneinfo 数据时的 IANA 名称；无时区来源不得自行附加。
- `unit.aliases` 只登记字典认可的同义写法；`target=source*scale+offset`，逆式 `source=(target-offset)/scale`。保留 raw unit、canonical unit、scale/offset、转换前后十进制值和回算结果。
- 未登记单位是 `invalid_unit`，不转换；不能精确逆算时是 `conversion_not_reversible`，不发布转换值。引擎不静默四舍五入。若配置了单位列，成功转换后该列与 `<field>__unit` 同步为目标单位，原单位另存。

## 3. 执行五类处理

每个实际表运行一次；输出目录必须不存在。示例：

```powershell
python /skills/weekly-skill/scripts/clean_table.py `
  --input /app/work/actual_transcription.csv `
  --rules /app/work/actual_transcription.rules.json `
  --output /app/output/cleaning_run `
  --case-id <case.json中的原样case_id>
```

引擎一次覆盖：**缺失/异常分类、主键重复与近似候选、格式/编码/单位转换、字段级动作日志、由实际结果计算的质量报告**。输入以只读方式打开，严格解析；先写临时同级目录，一致性检查全部通过才原子改名。已有输出、缺列、非法配置、解码失败等均报错，不覆盖输入或既有输出。

任何失败都以退出码 1 结束，不发布输出目录，并在 stderr 给出两行：`CLEANING_FAILED: <异常类型>: <消息>` 和 `CLEANING_FAILURE_JSON: {...}`（status=failed、category、message、输入/规则路径与 SHA-256、output_published=false、hint）。加 `--failure-report <新文件路径>` 可把同一记录写成 JSON。类别与处置：

| category | 触发情况 | Agent 应做 |
|---|---|---|
| `encoding_error` | 字节与 `source.encoding` 不符 | 按出版物/工单确认真实编码后改配置重跑；不得用替换字符解码 |
| `input_corrupt` | 行列数不一致（缺列/多列）、截断 JSON、CSV 语法错误、BOM 与编码不符、二进制/非文本文件 | 说明文件损坏位置，重新转录/导出；不要绕过损坏行继续清洗 |
| `invalid_rules` | 规则结构非法 | 对照 `schemas/cleaning_rules.schema.json` 修正规则 |
| `input_not_found` / `permission_denied` | 输入或规则缺失 / 不可读 | 如实记录路径与错误，状态为失败；不编造替代表 |
| `output_exists` / `output_not_writable` | 输出目录已存在 / 父目录不可写 | 换新输出路径；既有结果不被覆盖 |
| `run_failed` | 其他异常（含 `out_of_range_action: error`） | 保留错误文本与输入哈希，状态为失败/部分完成 |

成功运行时状态为 `success`、`success_with_review` 或 `empty_input`；`success_with_review` 表示存在需人工确认或隔离的记录，交付时必须原样传入 result.json。

成功运行产生：

| 文件 | 用途 |
|---|---|
| `snapshot/` | 输入和当案规则的原字节快照 |
| `cleaned.csv` | 可编辑清洗表，含原值/QC/单位元数据与行状态 |
| `quarantine.csv` | 被显式规则隔离的重复或冲突行，不静默消失 |
| `field_actions.jsonl` | 每个配置字段×每个源记录的完整动作与规则定位 |
| `issues.csv` | 非 ok、非真0或发生变化的字段记录，含 applied_overrides |
| `duplicates.csv` | 真实主键组与近似候选，选择/保留/隔离依据 |
| `conversions.csv` | 单位正逆公式、参数、源/目标值和精确回算 |
| `quality_report.json` / `.md` | 从输出和日志对账的计数、字段比例、异常和不确定性 |
| `run_log.json` / `manifest.json` | 版本、依赖环境、输入/规则哈希及逐产物哈希 |

`issues.csv` 的“issue”包含合法转换等变更，不全是错误。字段比例仅是**源表记录比例**，不是总体估计。空表产生表头和 `empty_input`，不伪造内容质量结论；全缺失表正常输出，不插补。未配置列只复制并明确标为未验证。

## 4. 按 output_contract 交付，而非只给通用报告

1. 从真实运行产物构造 `/app/output/result.json`：**保留 output_contract 的所有原始字段及原样 case_id**，按字段语义填相对/绝对产物路径、实际状态、来源定位、不确定性与变更记录。不得仅输出引擎自定的摘要替代契约。
2. 清洗表路径指向真实 `cleaned.csv`；质量证据包含报告、日志、规则、快照和哈希。变更记录来自 `field_actions.jsonl`/`issues.csv` 与 `duplicates.csv`，不要手写估计数。
3. 任务要求的描述性汇总只能从适用清洗记录实算，写明分母及 ND/BDL/缺失/隔离行口径；若与“不得推断总体统计”冲突，仅给源表事实并说明限制。
4. 若契约要求 Office、幻灯片、图表或示意图，生成真实可编辑文件，并使用环境工具渲染真实 PDF/PNG 预览后检查；不得只改扩展名。CSV/JSON/Markdown 本身可编辑，不额外伪造 Office 预览。
5. 运行契约检查：

```powershell
python /skills/weekly-skill/scripts/result_contract.py validate --case /input/case.json --result /app/output/result.json
```

再独立重读 CSV/JSON：核对 `input_rows = cleaned_rows + quarantined_rows`、字段 QC 计数、重复组、转换条数、报告问题数、manifest 哈希和 result 中的数字。任何不一致都修正产物后重跑校验，而非修改叙述掩盖。

## 5. 异常与完成标准

- **材料缺失**：说明缺哪份字典/工单/表及受影响字段；可输出未验证转录，但状态为部分完成，不猜语义。
- **无法判断**：原值保留，标 `unclassified_missing`、`invalid_*` 或人工确认项，列出记录 ID/源行、字段和原因。
- **运行失败**：保留 `CLEANING_FAILURE_JSON` 的类别、消息、输入哈希与 hint，状态为失败/部分完成；引擎不会覆盖原文件。不得以成功状态交付空结果，不得通过改编码为“忽略错误”、跳过损坏行或删除报告字段来“修好”运行。
- **编码乱码**：无法按声明编码解码 → 失败并说明；可解码但疑似乱码 → `suspected_mojibake` 标记、原值保留、人工确认；只有字典给出的整格 `text_repairs` 才修复。
- **文件损坏 / 单位不明 / 主键冲突**：行列不齐、截断 JSON、BOM 错配、二进制文件均直接失败并给出位置；未登记单位标 `invalid_unit` 不换算；主键冲突按工单策略或保留待审，空主键标 `key_missing`。
- **空表/全缺失**：如实报告零记录或全缺失，不做内容质量背书。
- **主键冲突/近似重复**：无明确工单依据时保留待审，不为了行数漂亮而删除。
- 完成必须同时满足：规则可追溯到实际字典/工单；五类处理有实际日志；原始值可恢复；报告由结果实算且对账通过；契约字段完整；状态、不确定性和人工确认真实。

适用边界：标准库引擎直接支持 CSV/TSV/JSON 对象数组；PDF/Office/数据库须先用实际工具忠实转录并保留来源。它不解决统计建模、假设检验、数据库权限治理、实验设计或出版排版。

## 6. 在新表上复用

1. 用 `templates/data_dictionary.md` 登记实际字典（没有的材料写“未知”），用 `templates/cleaning_workorder.md` 登记工单要求。
2. 复制 `examples/synthetic_mini.rules.json` 的结构（仅结构，不含其合成语义），按字典逐字段填写 `fields`、`primary_key`、`duplicates`、`row_overrides`，用 `schemas/cleaning_rules.schema.json` 核对。
3. 先用 `examples/synthetic_mini.csv` + `examples/synthetic_mini_dictionary.md` 跑通一次最小流程（命令见 README），再换成实际表；输出目录必须是新路径。
4. 用 `examples/` 中的三份文件作为脱敏样例向他人说明规则如何从字典推导；不要把示例语义套到新表上。
