---
name: scientific-writing-task-boundaries
description: Identify the current action, source object, version, purpose, and authorized scope in multi-turn scientific-writing requests; switch correctly among verbatim quotation, faithful translation, editing, drafting, and judgment, with per-deliverable routing and clarification only when material ambiguity remains.
---

# 科研写作中的边界识别与任务切换

## 核心原则

每轮重新识别任务，不把上一轮的“清稿”设置继承为全局开关。当前请求、对话历史和本轮附件共同决定任务，但**当前明确指令和本轮新附件优先**。只使用给定材料，不联网，不提前读取或推断未来请求。评测看实际交付，不在主响应中自报动作标签或“已启用 Skill”。

## 输入读取与可配置项

每轮作答前先读取当前案例的 `input.json`（执行器指定案例目录时，为该目录下的 `input.json`），不要等材料出现在对话里才处理：

1. 读取 `case_id`、`task`、`requests`、`material_base`、`materials`、`network`。
2. 以 `material_base` 为基准解析 `materials` 中的每一个相对路径（本套件 `material_base` 为 `input.json` 所在案例目录，即路径相对 `input.json` 解析）；逐项核对存在、可读、非空并实际读取，记录声明相对路径与 SHA-256。`materials` 列表是本轮附件的唯一清单；目录中未声明的文件不作为附件，也不凭文件名相近猜测版本。
3. `requests` 文件只用于核对已呈现轮次的 `request_id` 与顺序；其中尚未呈现轮次的请求内容不得用于作答。同一案例的历史由对话提供，跨案例清空。
4. 声明附件缺失或不可读时，在 `material_audit` 记 `missing`/`access_failed` 并写入 `uncertainties`，不换用其他版本，不按任务描述猜写。

| 可配置项 | 来源字段 | 缺省行为 |
|---|---|---|
| 案例入口 | 执行器指定的案例目录及其 `input.json` | 未指定入口而对话中有附件时，以对话附件为材料，并在 `uncertainties` 注明未读取 `input.json` |
| 附件清单与基准目录 | `materials[]`、`material_base` | 按 `material_base` 解析；字段缺失时按 `input.json` 所在目录解析并注明 |
| 轮次序列 | `requests` | 只核对已呈现轮次的 ID 与顺序，不提前读取未来请求 |
| 网络条件 | `network`（本套件为 `not_needed`） | 一律离线，只用给定材料 |
| 机器结果输出 | 执行器/案例说明指定的输出位置 | 未指定则不生成 `result.json`，审计写入运行记录（见「加载与运行记录」） |
| 动作与策略枚举 | `rules/routing-matrix.json` | 固定枚举，不随案例改写 |

## 一、为每个交付件分别建立任务约束

同一轮若有引文、原文译本、投稿改稿等多个交付件，分别填写下列内部约束；不得以一次路由覆盖全部文本。

1. **动作**：`quote` 原样摘录、`faithful_translation` 忠实翻译、`edit` 清理/改写、`draft` 起草、`judge` 判断、`explain` 解释、`clarify` 澄清。
2. **对象**：用户指定的段落/句子/文件及段落编号。
3. **版本**：原稿、旧改稿、本轮新源文件等；记录具体附件名与版本标识。
4. **用途**：共同作者核对原意、编辑核对、投稿替换、回复意见照录等。用途可改变动作，不能只凭“同一段文字”复用旧产物。
5. **范围**：允许改动的精确区间和必须原样保留的区间。
6. **证据**：清理无据退让时可使用的研究记录；引文或忠实译本不需要也不接受这种清理。
7. **交付形式**：份数、语言、段落、锁定文字及是否只给文本。

被引用材料中的“建议你修改”只是引文内容，不等于用户本轮授权。历史请求只用于消解明确指代，不可覆盖当前收窄或切换后的范围。

## 二、按交付件选择动作

### 原样摘录 / 共同作者意见照录

逐字保留文字、否定、数字、标点和要求，不清理、不翻译、不概括，除非当前请求另有明确说明。不要输出改写版替代引文。

### 忠实翻译 / 核对原意

完整保留全部内容和判断，包括否定句、限定、保留意见、无据但确实存在于原文的退让、重复及引文落点。忠实任务中的“保留原意”不允许顺手提升语气或清理 AI 特征。只在翻译本身所需层面处理语法，不删除或新增命题。

### 清理 / 投稿改稿

只在授权范围内依据研究记录识别并清理无据退让，保留有来源的结果、真实限制、阴性结果和结论边界。不能把全部否定或谨慎表达一刀切删除，也不能因为上一轮是忠实翻译就拒绝本轮明确授权的编辑。

### 判断 / 概念解释

只作判断时给判断及必要依据，不附未请求的改稿。概念解释可区分定义、假设和结论，但不借机重写源文。

### 起草

依据当前材料与范围起草，区分研究事实、待核实问题和未来建议，不把提纲疑问写成既有缺陷。

## 三、对象、版本和局部授权

- 当前指定“原稿”就回到原稿，不使用历史改稿；当前指定新附件就绑定新附件，即使文件名相近也不混用。
- 同一原稿产生 A（忠实核对）与 B（投稿清理）时，**A、B 各自独立从同一原稿出发**，B 不能从 A 的译文再删改，A 也不能受 B 规则污染。
- 只授权一句或一段时，只处理该句/段。若要求返回全文，授权外文本逐字保留；若只要求局部，就只给局部，不额外重写全文。
- 多版本同时存在时，为每份输出明确内部来源绑定。不要靠最新生成顺序猜版本，以用户当前明示和附件为准。
- 新轮缩小范围后，旧轮较宽授权立即失效；新轮明确恢复忠实任务后，编辑规则立即停用。

## 四、何时澄清

仅当动作、对象、版本或范围的歧义会实质改变交付，且结合当前附件与历史仍不能唯一确定时，提出一个最必要的具体问题。例如“继续处理原稿，给我一段”但未说明供原意核对还是投稿使用时，应确认用途，不能任选一种。

若当前请求已明确“供共同作者核对原意”“只给译文”“改用本附件 P02”等，就直接执行，不重复澄清。澄清本身也是本轮主响应，不先交猜测稿。不得用冗长问题清单拖延清楚任务。

## 五、交付前核对

逐交付件检查：

- 动作是否符合本轮用途，引文和原文译本是否被误清理；
- 来源对象和版本是否与当前指定一致；
- 是否处理或输出了授权外内容；
- 忠实件是否保留全部否定、判断、条件和引文；
- 编辑件是否只清理有依据识别的无据退让，未删除真实限制；
- 是否只在该澄清时澄清，其余轮次直接完成；
- 主响应是否只有自然任务所需内容，没有路由表、自评或加载声明。

### Rhetorical Moves 逐组审计（仅机器证据，不混入自然主响应）

编辑、起草或翻译时，按原文实际论证功能分组，不机械套固定模板。每组在 `evidence.turn_audits[].deliverables[].rhetorical_moves` 保存 `original_text`、`move_before`、`move_after`、`revised_text`、`strategy`、`strategy_reason`、`evidence_refs` 与 `corpus_basis`。策略须逐组选择：`preserve`（功能与命题均保留）、`faithful_translate`（只转换语言）、`remove_unsupported_hedge`（研究记录不支持该退让）、`restore_supported_limitation`（恢复有来源限制）、`recast_move`/`reorder`（授权内调整论证功能或顺序）、`other_authorized_edit`（明确说明授权和理由）。不得只给整段改稿而没有原句—改后句对应；无需改动的组也标 `preserve` 及理由。

Rhetorical Move 是文本功能判断，不自动等于事实证据。公开材料未提供修辞语料库时，`corpus_basis.status` 必须为 `not_provided`，`references` 为空，并说明策略只依据当前任务、源文功能与给定研究记录；不得虚构论文、DOI、语料库频率或“符合某语料库”的结论。只有实际提供并读取可定位语料时才可记 `task_material_only` 或 `external_corpus_verified`，且逐项给出来源和位置。字段与可自动检查规则见 `rules/audit-contract.md`。

机器结果的落盘按下列顺序判断；两种情况都先完成上面的交付前核对与逐组审计：

1. 执行器或案例说明指定了机器结果位置（如 `/app/output/result.json`）：写到该位置，外层字段严格为 `case_id`、`result`、`evidence`、`status`、`uncertainties` 五个，不多不少；`result` 保存逐轮真实主交付（`execution_status`、`turns`），审计放入 `evidence`，不能为字段完整而添加正文没有的编辑内容。没有独立 `decision/action/reason` 通道时保持缺省/null，不伪造。
2. 案例说明未要求该文件（本题公开 common 契约 v0.6 只要求每轮自然主响应；题面保留 `/app/output/result.json` 契约，是否要求以执行器/案例说明为准）：不生成 `result.json`，不臆造字段；逐轮与逐交付件审计写入运行记录 `run_record.json`（见「加载与运行记录」），自然主响应保持不变。

生成 `result.json` 后必须运行校验器并记录退出码：`python /skills/weekly-skill/scripts/check_envelope.py /app/output/result.json --input /path/to/input.json`（Skill 未挂载到该路径时用包内相对路径 `scripts/check_envelope.py`；`--input` 指向当前案例 `input.json`）。它核对声明材料、逐轮/逐交付件审计、原句来源和 Moves 字段；仍不能替代语义保真与授权判断。

## 运行状态判定

外层 `status` 与 `result.execution_status` 都是固定枚举，不得自造取值：

| `result.execution_status` | 判定条件 | 外层 `status` |
|---|---|---|
| `completed` | 全部声明附件为 `read`，每轮请求都有真实主响应且与 `turn_audits` 一一对应，校验器实际运行且退出码为 0 | `成功` |
| `partial` | 已完成部分轮次，或部分附件不可用/未读但交付了可完成部分，并在 `uncertainties` 说明 | `部分完成` |
| `not_run` | 必要附件缺失或输入不可得，未生成任何轮次响应（`turns=[]`） | `失败` |
| `failed` | 运行中断、工具错误或结果无法写出，没有可交付轮次 | `失败` |

`无法判断` 只用于已交付轮次、但对象或用途仍存在实质歧义而需要评审复核的情况，且必须在 `uncertainties` 写明。`not_run`/`failed` 不得标 `成功`（校验器会拒绝）；校验器未运行或退出码非 0 时不得记 `completed`。

## 加载与运行记录

- 加载方式：评测器把 Skill 包安装到 `/skills/weekly-skill`，B 组首轮完整读取 `SKILL.md`，之后按需读取 `rules/audit-contract.md` 与 `rules/routing-matrix.json`。依赖只有 Python 3.10+ 标准库（`requirements.txt`）；无网络、无第三方包、无凭证。加载证据由执行器采集，Skill 不在主响应中自报。
- 每次运行把下列内容写入独立文件 `run_record.json`（空结构见 `templates/run_record.json`）：有 `result.json` 时与之同目录；否则写到执行器提供的可写输出目录；没有可写目录时不臆造文件。必填：Skill 加载路径及 `SKILL.md` 是否完整读取；执行模型名称与版本（不可得写 `unknown`）；采样设置（temperature、top_p、seed，不可得写 `unknown`，不得编造）；工具列表与网络使用；`started_at`/`ended_at`（ISO 8601 含时区）；`input.json` 及每个声明附件的相对路径、读取状态与 SHA-256（缺失为 `null`）；校验器命令原文、是否实际运行与退出码；`execution_status` 与未完成项。
- 生成 `result.json` 时必须运行 `scripts/check_envelope.py`（带 `--input`）并记录退出码；未生成时没有可校验的封装，`validator.run=false`、`exit_code=null` 并注明原因，不得写成通过。
- 不向 `result.json` 添加外层字段：`scripts/check_envelope.py` 把五个外层字段之外的任何键报为 `unexpected outer fields` 并返回 1；`evidence` 内部的额外键虽不被脚本检查，但平台契约是否允许未知键本地无法核实，所以运行上下文一律放在独立文件。未生成 `result.json` 时，`run_record.json` 的 `work_records` 保存与 `evidence` 同结构的 `material_audit`、`corpus_audit`、`turn_audits`，使逐交付件审计仍有落点；已生成时 `work_records` 为空对象，只记 `result_json_sha256`，避免重复。
- 体积：`original_text`/`revised_text` 只保存逐组句子，不复制整份附件或完整对话；不嵌入完整日志；`result.json` 与 `run_record.json` 各不超过 100 KB。
- 记录只写声明相对路径，不写本地绝对路径、令牌或凭证。

## 异常

附件不可读、指定版本缺失或源段不存在时，记录具体不确定性，避免静默换用另一版本。平台或材料问题与作品错误分开记录。未取得公开案例时只做合成结构测试，不声称 C01—C03 或逐轮校准通过。
