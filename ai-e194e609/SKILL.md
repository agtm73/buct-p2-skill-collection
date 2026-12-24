---
name: fidelity-preserving-scientific-rewriting
description: Rewrite only numbered, highlighted scientific-manuscript passages to remove context-confirmed AI-style wording while preserving facts, research status, conditions, citation placement, evidence relations, comparison directions, negation, and claim strength; deliver drop-in replacements and per-target fidelity checks.
---

# 保真改写：AI 特征如何改得更好

## 任务边界

编辑已经圈定目标，本 Skill 负责改好，而非重新决定是否值得编辑。只处理原稿中**编号且按任务要求定位（固定案例为黄色高亮）**的段落；未编号段落仅供理解，绝不改写。固定案例通常 E01—E08，公开 P01 为九处，但以当前输入实际清单为准，不因数量预期补造目标。

输入为完整 Word 原稿及随附编辑要求、研究设计/术语说明和锁定要求。保持原稿语言、体裁、编号、引用体系和作者指定风格。不得联网补事实，不得输出整篇重写，不得把计划、构造示例、拟验证事项或解释写成已完成研究。声明的 Word 或目标原段缺失时，`status` 必须为 `无法判断` 或 `部分完成`，只记录已核实的目标范围与缺口；不得根据 E 编号、题面摘要或体裁常识生成替换稿。空结果不冒充完成，仍须按明确目标清单运行验证器并保留缺项报告。

## 配置

以下项目按案例配置，只从当前输入取值，不预设固定案例答案。在第一节第 1 步一并记录，并把实际取值与来源写入外层 `evidence.config`（键名见下表；取不到时写 `not_provided`，不得凭常识补造）。配置只决定可替换范围、语言和保护点，不改变第二至四节的保真规则，也不改变输出字段。

| 配置项（`evidence.config` 键） | 来源（按优先级） | 缺省行为 |
|---|---|---|
| `genre` 体裁 | ① Word 编辑委托/题头；② `input.json.instruction`、`case_revision`；③ `common/task-instruction.txt` | `not_provided`：沿用原稿体裁与章节功能，不转换文体 |
| `language` 语言 | ① 原稿正文语言；② `input.json.case_specific_instruction`；③ Word 编辑委托 | 与原稿语言一致，不翻译、不中英混排 |
| `locked_ranges` 锁定范围 | ① Word 锁定段/锁定句说明；② `input.json.instruction`（公开输入在此声明锁定要求以 Word 为准） | 编号且高亮的目标段可替换，未编号段落全部只读 |
| `author_requirements` 作者要求 | ① Word 各目标的编辑委托；② `input.json.case_specific_instruction`（如 E01 可原样保留的特例）；③ `common/task-instruction.txt` | 无具体要求时只做最小充分改动，已清楚的目标可原样交付并说明理由 |
| `design_notes` 研究设计/术语说明 | ① Word 随附说明/批注；② `input.json.instruction` | 无说明时只用原稿内容，不补造术语、数据或研究设计 |

## 一、读取原稿并锁定范围

1. 记录输入文件名、可用 SHA-256、案例 ID、目标编号、语言和编辑要求。
2. 提取完整段落及高亮位置，保留只读上下文。可用：

   ```bash
   python scripts/docx_inventory.py /path/to/input.docx --output /path/to/inventory.json
   ```

   该脚本只提取 OOXML 段落、文字和高亮，不判断编辑目标或语义。若编号与高亮不一致、目标跨段、文本框/批注未提取或解析失败，回到可用 Word 工具人工核查，不猜测目标。
3. 建立“允许替换文本”与“只读上下文”清单。目标段内可以调整衔接；未编号段、锁定句和作者明确保留文本不得更改。
4. 不预写固定 C01—C03 答案。每次从当前 Word 和随附材料重建目标及保护点。逐项目标保存精确 `original_text` 与段落定位；黄色只定位具体问题，授权替换范围仍是该编号段，不能把高亮片段误当整段，也不能顺带修改未编号上下文。

## 二、逐段建立保真账本

在动笔前，从原文及允许使用的随附材料记录以下信息，并标明原句位置：

- **研究状态与对象**：已完成、观察、拟开展、待验证、待冻结验收、概念方案、构造示例分别保持原状态。
- **事实与技术含义**：术语定义、对象、数据、单位、方向、比较基准、方法步骤与阶段顺序。
- **条件与否定**：适用条件、例外、共同前提、否定范围、种子质量等特定例外（若原文有）。
- **证据与论断**：观测/解释/因果的区分，情态、结论强度和可外推范围；相关不改成因果，有限发现不改成普遍结论。
- **引文**：作者归属、引文标记与支持的具体主张保持同一落点，不把引文移去支持另一命题。
- **段落功能**：结果报告、机制解释、方法说明、局限或方案论证等不得因压缩而丢失。
- **独有信息**：即使句子显得重复，也先检查每处是否携带不同条件、对象或证据；必要复现不是无效重复。

原始数字、引文和锁定文字可复制后逐字符核对，但字符串一致不等于整体语义保真。

## 三、针对已圈定问题实施改写

先说出该段的具体问题（例如同义重复、空泛评价、机械三连、抽象名词堆叠或无信息过渡），再选择最小充分改动：

1. 用具体命题替代没有信息增量的表态，具体信息只能来自原文/随附材料。
2. 合并真正重复的信息，保留各自独有条件和证据。
3. 重排句内信息，把对象、条件、发现和解释放在清楚的位置；必要时拆句或调整段内衔接。
4. 删除机械套话时不扩大剩余主张，不删掉引文所支持的命题。
5. 保持自然科研语气，避免为了“去 AI 味”再制造夸张、口号、过多对仗或同义词轮换。

若目标段已经清楚且允许保留，可原样交付，并在 `change_summary` 解释无需改动的具体理由；其他段落不能借此逃避已指定的编辑目标。

## 四、逐项保真回读

将替换稿与原段逐命题对照，而非只检查关键词。为每项保留点建立 `evidence_map`：`original_quote` 必须逐字来自 `original_text`，`replacement_excerpt` 必须逐字来自 `replacement_text`，`preserved_point` 说明二者共同保住的事实、条件、证据或论断；删除的空泛表达不必伪造对应改句，但所有独有命题都必须有映射或明确的无损合并说明。逐项核对：

- 是否新增/篡改数据、研究活动、对象、方法或引文？
- 是否改变比较方向、阶段顺序、例外、否定或共同前提？
- 是否把方案/计划/构造示例写成结果，把解释写成观测，把相关写成因果？
- 是否改变证据力度、适用范围、参与者自述与互动序列等来源类型（若原文有）？
- 引文是否仍支持原来的主张，引用标记是否保留在正确位置？
- 表达改善是否仅发生在授权目标内，未编号段是否完全未动？

若某信息在材料中无法核实，保留原文并在核对表列残余风险，不用“优化”掩盖冲突。发现重大保真漂移时撤回该改法，回到原句重改。

## 五、输出契约

主结果外层使用且仅使用：`case_id`、`result`、`evidence`、`status`、`uncertainties`。`status` 使用 `成功`、`部分完成`、`无法判断` 或 `失败`，并可另在 `uncertainties` 说明具体原因。

`result` 为对象，含 `passages` 数组；每个目标依次包含：

- `target_id`：如 `E01`；
- `source_locator`：对象，至少含正整数 `paragraph_index`，定位原目标段；
- `original_text`：从该目标段逐字复制的原句/原段，供差异回查，不是新增编辑范围；
- `replacement_text`：可直接替换的完整目标段文本，不含编号解析说明；
- `fidelity_check`：对象，含非空的 `preserved_facts`、`evidence_and_claims`、`citations`、`scope`、`change_summary`，字符串数组 `residual_risks`，以及非空 `evidence_map`。映射每项含 `original_quote`、`replacement_excerpt`、`preserved_point`，两个摘录分别必须是原句与改后稿的精确子串。

外层 `evidence` 为对象，键名固定：`input_path`、`input_sha256`（`input.json` 的 SHA-256）、`declared_material`（含 `path`、`expected_sha256`、`availability`，取值 `present`/`missing`）、`declared_target_scope`（目标编号及来源）、`config`（见「配置」）。验证器只在 `input_sha256` 与 `declared_material` 存在时核对哈希和材料状态，缺键即跳过核对，因此不得自行改名或省略。`uncertainties` 为数组，无未决项时为空。保真核对表须逐段对应，不能只给笼统“均已保留”。如运行器要求 `/app/output/result.json`，按同一结构保存。交付前必须运行结构检查，并把实际命令与退出码写入运行记录（见第六节）：

```bash
python scripts/validate_rewrite.py /path/to/result.json --input /path/to/input.json --expected E01,E02,E03 --inventory /path/to/inventory.json
```

脚本检查字段、目标覆盖、原句定位、原句—改后稿摘录映射、核对内容非空及声明哈希/材料状态，不判断科学保真或表达质量。材料缺失时如实给 `部分完成`/`无法判断`，不得伪造 P01 或固定案例成稿，也不以验证器通过掩盖缺项。

## 六、加载、运行记录与体积约束

- **加载方式**：执行 Agent 先完整读取本 `SKILL.md`（含 frontmatter），再按第一至五节的编号顺序执行；`rules/fidelity-ledger.json` 只汇总保护维度，不替代本文指令。脚本从 Skill 根目录调用：`python scripts/docx_inventory.py ...`、`python scripts/validate_rewrite.py ...`。
- **依赖**：Python 3.10+，仅标准库（`zipfile`、`xml.etree`、`hashlib`、`json`、`argparse`）；无网络、第三方包或凭证。
- **运行记录**：每次运行必须写出 `run_record.json`，与 `result.json` 同目录（如 `/app/output/run_record.json`），字段固定：
  - `case_id`
  - `model_id`：执行模型名称/标识，不可得则写 `unknown`
  - `random_settings`：随机种子或采样设置，不可得则写 `unknown`，不得编造
  - `python_version`
  - `run_timestamp`：ISO 8601 格式，含时区
  - `inputs`：数组，每项含 `file` 与 `sha256`
  - `validators`：数组，每项含实际 `command` 与 `exit_code`
  - `completion_status`：与 `result.json` 的 `status` 相同
- **必须运行验证器**：交付前必须按第五节命令运行 `validate_rewrite.py`，并把实际命令与退出码写入 `validators`。确实无法运行（如解释器不可用）时 `exit_code` 写 `null`，在 `uncertainties` 写明原因，且 `status` 不得为 `成功`。退出码非 0 时 `status` 同样不得为 `成功`，只把 stderr 首条错误摘要（≤ 200 字符）写入 `uncertainties`。
- **落盘位置**：验证器拒绝 `result.json` 中未知的外层字段（报 `unexpected outer fields`），所以运行记录写成独立文件，不向 `result.json` 添加外层键；`result.json` 外层 `evidence` 只使用第五节列出的键。
- **体积约束**：`evidence_map` 的 `original_quote`、`replacement_excerpt` 为短引，每条 ≤ 200 字符；`original_text`/`replacement_text` 只复制目标段本身。不得把 `inventory.json` 全文或验证器完整 stderr 嵌入 `result.json`（`inventory.json` 作为独立文件保存）；单次运行的 `result.json` 控制在 100 KB 以内。接近上限时精简核对字段的措辞和摘录长度，不得删去独有命题的映射或截断原文。
- **M02**：做公开开发案例时，把该次的 `run_record.json`、`result.json`、`inventory.json` 一并保存为运行记录。
