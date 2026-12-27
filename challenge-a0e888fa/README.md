# Research Aggregate Cleaning Skill

面向“公开聚合表转录 + 显式存储/编码故障”的可复跑清洗 Skill。核心不是替某个案例预写答案，而是让 Agent 先读实际数据字典与工单，再执行字段级、可逆、可对账的五类处理。

## 文件

- `SKILL.md`：Agent 运行流程、适用边界、异常处理与 output_contract 交付要求。
- `scripts/clean_table.py`：CSV/TSV/JSON 清洗引擎，Python 标准库实现。
- `scripts/result_contract.py`：按实际 `case.json` 生成工作骨架、检查结果字段和 `case_id`。
- `config/cleaning_rules.example.json`：明确标注的合成字段规则示例，不是官方案例规则。
- `schemas/cleaning_rules.schema.json`：JSON Schema 2020-12 配置结构；引擎另做必要运行时校验。
- `templates/`：数据字典与工单登记模板，只记录证据，不提供默认科学语义。
- `examples/`：脱敏（全合成）最小样例三件套——`synthetic_mini.csv`、`synthetic_mini_dictionary.md`、`synthetic_mini.rules.json`，演示“字典 → 规则 → 运行”的对应关系。
- `SUBMISSION.md`：任务、作品、效果三节说明。

## 安装与依赖

Python 3.9+，无第三方包、无网络、无凭证。`requirements.txt` 只有说明，无需 `pip install`。固定 UTC 偏移不依赖系统时区库；IANA 时区名称要求宿主有 zoneinfo 数据。

将整个目录安装为 `/skills/weekly-skill`。在本仓库可直接把 `deliverable` 当作 Skill 根目录。所有路径都可替换，无作者个人文件依赖。

## 最小调用示例（合成示意，非官方结果）

`examples/synthetic_mini.csv` 是一份两行的全合成表，`examples/synthetic_mini_dictionary.md` 是它对应的**合成字典**：空白为录入缺失、`-999` 为录入缺失、`ND` 为未检测、单位换算为 `1 mg/L = 1000 ug/L`、无时区来源：

```csv
sample_id,metric,observed_at,value,unit,note
S-01,synthetic_analyte,2024-01-01 08:00:00,1.25,mg/L,ok
S-02,synthetic_analyte,2024-01-01 08:00:00,ND,ug/L,
```

`examples/synthetic_mini.rules.json` 是仅由该合成字典支持的规则。运行：

```bash
python scripts/clean_table.py \
  --input examples/synthetic_mini.csv \
  --rules examples/synthetic_mini.rules.json \
  --output /app/output/mini_run \
  --case-id SYNTHETIC-MINI
```

示意输出（不是预先承诺的正式答案）：`mini_run/cleaned.csv` 第一行 `value` 为十进制 `1250.00`、`unit` 为 `ug/L`；第二行 `value` 为空、`value__qc` 为 `not_detected`，而不是 0。实际报告以运行生成的 `quality_report.json` 为准。输出目录必须全新，重复运行同一路径会拒绝覆盖。

正式 Agent 还需按实际契约构造并验证：

```bash
python scripts/result_contract.py validate \
  --case /input/case.json \
  --result /app/output/result.json
```

## 配置要点

- `fields`：字段类型、精确 sentinel、空白语义、字符串修复、格式、单位和范围。
- `primary_key`：真实业务主键；不可仅凭看起来相似来指定。
- `duplicates`：相同行策略、冲突行策略、仅供人工复核的近似键。
- `row_overrides`：按指标等字段精确匹配，覆盖该行的单位/QC/sentinel；条件标准化需显式配置。
- `source`：输入编码、格式和分隔符。默认严格 UTF-8 BOM 兼容解码。

完整字段见 schema 和 `SKILL.md`。配置的单位范围作用于转换后的目标单位；换算使用 `Decimal`，并检查 `(target-offset)/scale` 是否精确恢复源数值。`text_repairs` 是整格精确匹配（键为整个原始单元格）。

## 在新表上使用

1. 先读实际的字典、字段语义、单位/QC 规则和工单；材料缺失的部分在 `templates/data_dictionary.md` 中登记为“未知”，不要猜。
2. 以 `examples/synthetic_mini.rules.json` 为**结构**模板（不是语义模板），按字典填写 `fields`（类型、哨兵原文、空白语义、格式、单位别名与换算、范围）、真实 `primary_key`、`duplicates` 策略和必要的 `row_overrides`；每条规则都能定位回字典/工单。
3. 用 `templates/cleaning_workorder.md` 把工单条目映射到输出契约字段和验收检查。
4. 用 `--output` 指向全新目录运行一次，核对 `quality_report.json` 的 `consistency.passed` 为 true，再按 `SKILL.md` 第 4 节构造 `result.json` 并运行契约检查。
5. 把规则文件、字典定位、运行目录一起保留，他人可用相同输入 + 规则重跑并比对 manifest 哈希。

## 异常与失败处理

| 情况 | 行为 | 退出码 |
|---|---|---|
| 空表（仅表头或 0 字节） | 状态 `empty_input`，报告说明“无记录，不作内容结论” | 0 |
| 全列缺失 / 全部 ND | 正常输出空值与各自 QC 状态，缺失比例 1.0，不插补 | 0 |
| 单位不明（未登记或空白单位） | `invalid_unit`，不换算、保留原单位、进入人工确认 | 0 |
| 主键冲突 / 空主键 | 按工单策略或全部保留待审（`duplicate_conflict` / `key_missing`） | 0 |
| 可解码但疑似乱码且无字典修复 | `suspected_mojibake` 标记，原值不变 | 0 |
| 字节与声明编码不符 | `encoding_error`，不发布输出 | 1 |
| 行列数不一致、截断 JSON、BOM 错配、二进制文件 | `input_corrupt`，给出源行号或字节位置 | 1 |
| 输入/规则缺失或不可读 | `input_not_found` / `permission_denied` | 1 |
| 输出目录已存在、父目录不可写 | `output_exists` / `output_not_writable`，既有结果不变 | 1 |
| 规则结构非法 | `invalid_rules` | 1 |

失败时 stderr 固定两行：`CLEANING_FAILED: ...` 和 `CLEANING_FAILURE_JSON: {...}`；可加 `--failure-report <新文件>` 保存同一记录。引擎不改权限、不解码替换字符、不跳过损坏行、不覆盖任何已有文件。

## 输出与复核

每次运行输出原始输入/规则快照、清洗表、隔离表、全量字段动作 JSONL、问题清单、重复与转换日志、JSON/Markdown 质量报告、运行日志和 SHA-256 manifest。

复核至少包括：

1. 输入快照哈希等于当前源文件，源文件未被写入。
2. `input_rows = cleaned_rows + quarantined_rows`。
3. 报告每字段 QC 数与 `cleaned.csv + quarantine.csv` 一致。
4. `issues.csv` 可从 `field_actions.jsonl` 重新筛选得到；报告数字不是叙述性估计。
5. 每条单位转换按日志参数正逆复算；非法/不可逆转换值未发布。
6. 主键重复选择符合当案工单，近似候选仍在人工确认队列。
7. `result.json` 含原样 `case_id` 和 output_contract 所有字段，状态与不确定性真实。
8. 失败运行时，`CLEANING_FAILURE_JSON` / `--failure-report` 文件中的 `input_sha256` 与实际输入一致，且输出目录未被创建。

## 适用与限制

适合有明确字典和工单的小型/中型聚合表、CSV/TSV/JSON 对象数组。PDF、Office 和数据库须先由实际工具忠实转录/导出并保留定位。引擎不做总体推断、假设检验、均值插补、自动乱码猜测、未经确认的相似记录合并或数据库运维。超大表逐字段 JSONL 会随“行数×配置字段数”增长，必要时分表运行并保留源行映射。

本包不包含正式 3 案例、隐藏白板、官方质量金标准或预写答案。
