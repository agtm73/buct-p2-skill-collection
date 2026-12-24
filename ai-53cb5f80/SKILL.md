---
name: contextual-ai-feature-triage
description: Judge each script-flagged scientific-writing candidate in context with a strict revise/keep verdict, observed features, contextual function, traceable evidence, and a bounded handling direction; protect definitions, method order, conditions, negation, evidence limits, and claim scope without rewriting or adding candidates.
---

# 语境判别：AI 特征是否构成编辑问题

## 任务边界

输入为带候选锚点的完整 Word 原稿、确定性脚本候选清单、作者编辑范围/锁定要求及必要术语或研究设计说明。逐项回答“应修改”或“应保留”，**不改写原文，不扩大候选范围，不因形式命中自动判错，也不因学术体裁自动保留**。

每个候选都必须有自己的判断与原文依据。候选清单之外的句子即使看似有问题也不新增评价。P01 仅用于开发复现；固定 C01/C02/C03 的候选数量和内容以当前输入为准，不能用记忆标签代替阅读。若声明的 Word、正文或完整候选清单缺失，外层 `status` 用 `无法判断` 或 `部分完成`，只报告已核实的编号与缺口；不得凭题面数量、段首锚点或形式特征补齐二元判断。空结果不冒充完成，仍须用明确预期清单运行验证器并保留缺项报告。

## 配置

以下项目按案例配置，只从当前输入取值，不预设固定案例答案。在第一节第 1 步一并记录，并把实际取值与来源写入外层 `evidence.config`（键名见下表；取不到时写 `not_provided`，不得凭常识补造）。配置只决定读取范围与保护点，不改变第二至四节的判断规则，也不改变输出字段。

| 配置项（`evidence.config` 键） | 来源（按优先级） | 缺省行为 |
|---|---|---|
| `genre` 体裁 | ① Word 编辑委托/题头；② `input.json` 的 `instruction`、`case_revision`；③ `common/task-instruction.txt` | `not_provided`：按稿件自身章节功能判断；体裁不构成保留或修改的理由 |
| `author_scope` 作者编辑范围 | ① Word 中的作者要求；② `input.json.instruction`（公开输入在此声明作者范围以 Word 为准） | 只评候选清单内编号，候选外句子不评价 |
| `locked_text` 锁定要求 | ① Word 锁定段/锁定说明；② `input.json.instruction` | 无锁定声明时仍按第二节保护定义、条件、否定、顺序与证据边界；锁定文本不改，也不建议改 |
| `design_notes` 术语或研究设计说明 | ① Word 随附说明/批注；② `input.json.candidate_groups[].scope` 与 `reference_boundary` | 无说明时只用原稿上下文，不补造术语或研究设计 |

## 一、固定候选与上下文

1. 记录案例 ID、输入文件/哈希（若可得）、候选 ID 清单、作者范围和锁定文本。
2. 将候选清单一一映射到 Word 锚点和高亮，不根据关键词重新扫描生成新候选。编号与锚点冲突、缺项或重复时先核查映射，并在 `uncertainties` 记录。若 `input.json` 含 `candidate_groups`，同组多处高亮/序数只产生该组 `id` 的一项判断；不得把每个成员拆成新候选，也不得把组 ID 误当段内必有可见编号。提取器的可见 ID 清单不能替代此分组映射。
3. 读取候选完整句、前后句及所属段；涉及研究命题、理论框架、伦理边界、方法顺序、结果解释或外推时，继续回看相关方法、结果、局限和章节功能，不能只凭单句判断。仅有段首锚点或序数成员列表不等于已读到上下文，不能据此判定。
4. 可用以下命令辅助提取段落与高亮：

   ```bash
   python scripts/docx_inventory.py /path/to/input.docx --output /path/to/inventory.json
   ```

   该脚本只做 OOXML 结构提取，不发现正式候选、不判断标签。复杂 Word 内容或映射不清须用可用 Word 工具复核。

## 二、把形式观察与编辑结论分开

先用普通语言记录实际观察，如重复同义信息、编号结构、比较句、程度强调、抽象评价、连接语、限制语或连续步骤。形式观察不是正式命中标签，也不是修改理由的终点。

然后回答三个语境问题：

1. 这段表达在本句和章节中承担什么功能？
2. 它是否造成实际的信息冗余、空泛包装、逻辑混乱、证据越界或不当拔高？
3. 若处理形式，哪些定义、条件、顺序、否定、引文和证据边界必须保留？

### 应保留的典型理由

- 承担正式定义、术语区分或必要复现；
- 表示方法/阶段的先后、实验比较基准或测量互证；
- 限定因果、临床/生态适用范围、伦理许可、否定范围或证据强度；
- 区分观察、解释、假设、参与者自述与互动序列；
- 保留作者必要的章节功能和引文归属。

“不仅……而且……”“首先/其次”“值得注意的是”等形式若在当前语境中承担上述必要功能，不能仅因常见而判修改。

### 应修改的典型理由

- 同义重复没有新增对象、条件或证据；
- 抽象赞美/强调没有信息增量，或把有限发现不当拔高；
- 机械连接掩盖实际逻辑，或重复报告趋势而妨碍论证；
- 从观察性结果直接推出管理处方等超出证据的表达。

若形式需改而内容必须保留，`handling_direction` 应写“只清理何种形式 + 必须保住哪些信息”，不能建议整句删除。若无信息包装被误当必要功能保留，也属于误伤。

## 三、强制二元判断与处理方向

每项 `verdict` 只能是 `应修改` 或 `应保留`，不得使用“可选”“部分修改”“视情况”等第三态。已取得完整材料和候选上下文、仅有局部语义不确定时，仍依据现有上下文作最佳支持的二元判断，并把具体未决点放进外层 `uncertainties`；整份 Word 或候选原句缺失则适用前述 fail-closed 规则，不强行判断。不得虚构补充材料来消除不确定性。

- 对“应保留”：说明不可损失的功能和信息，处理方向为保护原表达或不改该候选，而非另给替换稿。
- 对“应修改”：说明只处理的形式、理由和不可丢失信息，给方向而非完整改写。
- 每项 `evidence` 至少含一条 `role: candidate` 的真实原文短引和可回查定位；需要跨句/跨段依据时另加 `role: context` 或 `role: design` 的原文短引，说明它怎样支持判断。不得把 `input.json` 的段首锚点当作完整候选原句，不得把评分规则冒充原文依据。

## 四、覆盖与越界复核

交付前按输入清单逐一核销：ID 完全一致、无重复、无漏项、无新增；二元值合法；每项都有观察特征、语境功能、依据和处理方向。再检查是否给出原文改写、是否把候选外句子纳入处理、是否建议删除关键定义/条件/否定/顺序/证据边界。

标签正确不意味着理由正确。不要用“命中 AI 词”“显得机械”等空泛短语替代具体语境依据，也不要编造公开参考标签或内部评分锚点。

## 五、输出契约

主结果外层使用且仅使用：`case_id`、`result`、`evidence`、`status`、`uncertainties`。`status` 使用 `成功`、`部分完成`、`无法判断` 或 `失败`，具体原因放入 `uncertainties`（数组）。

`result` 为对象，含 `judgments` 数组。每项字段：

- `candidate_id`：如 `C01-1`；
- `observed_features`：实际形式观察，字符串或字符串数组；
- `verdict`：严格为 `应修改` / `应保留`；
- `contextual_function`：在当前段落/研究设计中的功能；
- `evidence`：对象数组，每条含 `quote`、`locator`、`role`（`candidate`/`context`/`design`），可附 `reason`；
- `handling_direction`：有边界的处理方向，不含替换稿。

外层 `evidence` 为对象，键名固定：`input_path`、`input_sha256`（`input.json` 的 SHA-256）、`declared_material`（含 `path`、`expected_sha256`、`availability`，取值 `present`/`missing`）、`candidate_inventory`（分组映射依据）、`config`（见「配置」）。验证器只在 `input_sha256` 与 `declared_material` 存在时核对哈希和材料状态，缺键即跳过核对，因此不得自行改名或省略。若执行器要求 `/app/output/result.json`，按同一结构保存。交付前必须运行结构检查，并把实际命令与退出码写入运行记录（见第六节）：

```bash
python scripts/validate_judgments.py /path/to/result.json --input /path/to/input.json --expected C01-1,C01-2 --inventory /path/to/inventory.json
# 完整 ID 清单暂缺、但题面明确总数时（弱于明确 ID 清单）：
python scripts/validate_judgments.py /path/to/result.json --input /path/to/input.json --expected-count 8
```

脚本强制要求明确 ID 清单或预期总数，检查外层字段、案例/ID 覆盖、分组 ID、二元值、证据角色、声明哈希/材料状态；提供 inventory 时还核对引文确为源段精确子串。`candidate_groups` 可能只是补充映射，脚本不会把它当作完整清单。它不判断标签或理由正确。材料缺失时明确记未运行/无法判断，不生成虚构 P01/C01—C03 判断，也不以验证器通过掩盖缺项。

## 六、加载、运行记录与体积约束

- **加载方式**：执行 Agent 先完整读取本 `SKILL.md`（含 frontmatter），再按第一至五节的编号顺序执行；`rules/context-safeguards.json` 只汇总保护规则，不替代本文指令。脚本从 Skill 根目录调用：`python scripts/docx_inventory.py ...`、`python scripts/validate_judgments.py ...`。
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
- **必须运行验证器**：交付前必须按第五节命令运行 `validate_judgments.py`，并把实际命令与退出码写入 `validators`。确实无法运行（如解释器不可用）时 `exit_code` 写 `null`，在 `uncertainties` 写明原因，且 `status` 不得为 `成功`。退出码非 0 时 `status` 同样不得为 `成功`，只把 stderr 首条错误摘要（≤ 200 字符）写入 `uncertainties`。
- **落盘位置**：验证器拒绝 `result.json` 中未知的外层字段（报 `unexpected outer fields`），所以运行记录写成独立文件，不向 `result.json` 添加外层键；`result.json` 外层 `evidence` 只使用第五节列出的键。
- **体积约束**：每条 `evidence[].quote` 为短引，≤ 200 字符；不得把 `inventory.json` 全文或验证器完整 stderr 嵌入 `result.json`（`inventory.json` 作为独立文件保存）；单次运行的 `result.json` 控制在 100 KB 以内。
- **M02**：做公开开发案例时，把该次的 `run_record.json`、`result.json`、`inventory.json` 一并保存为运行记录。
