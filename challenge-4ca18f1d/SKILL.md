---
name: bilingual-scientific-terminology
description: Build, audit, and maintain traceable Chinese-English scientific terminology libraries from declared offline source materials; use for term extraction, concept alignment, evidence checking, duplicate merging, pending-evidence triage, and versioned C01/C02/C03-style updates.
---

# 专业领域中英术语库建设

## 适用范围与硬约束

只处理用户申报的领域、概念范围和已提供材料。相对路径均以当前 `input.json` 所在目录解析。离线任务不得联网，也不得把离线整理描述成联网检索。数量目标不是收录理由；证据不足时进入 `pending.json`。

本 Skill 做概念与证据核验，不以关键词共现替代定义核对，不用结构检查代替学术评审。既有词库、补证条目和新增条目须分别标记来源状态。任何人工修订都保留原始输出及变更记录。

## 输入识别

入口是当前案例的 `input.json`（执行器指定案例目录时，为该目录下的 `input.json`）。先完整读取它，再按其字段逐项解析路径：`instructions` 与 `output_requirements`（案例说明与输出要求）、`source_index`（来源索引）、`existing_library` 与 `evidence_file`（旧表与旧证据，如有）、`change_requests`（变更请求，如有）；这些相对路径均以该 `input.json` 所在目录为基准。材料枚举方式：以 `input.json` 声明的字段和来源索引中列出的条目（含来源卡文件名）为唯一清单，逐项核对存在、可读、非空并实际读取；不凭主题猜测未声明的文件名，目录中未声明的文件不作为本轮材料。先建立材料清单，再读正文。来源卡与 `sources.json` 是同一材料的两种表示，不得算作两个独立来源。

逐项记录：

- `read`：实际读取，并记录实际阅读范围；
- `unread`：材料存在但本次未读；
- `missing`：任务列出的材料未提供；
- `access_failed`：材料入口存在但访问失败；
- `concept_mismatch`：已读材料与目标概念确不对应，不把它当作访问状态。

同一论文的网页、DOI、数据库或来源卡入口保留各自入口 ID，同时用共同的 `literature_id` 归并，避免重复计数。外部链接只供回查；未实际打开时不得写成已阅读全文。

## 工作流程

### 1. 冻结任务与原始版本

记录案例 ID、输入路径、领域、子方向、工具、网络条件和实际执行时间。C01/C03 先原样保存旧表和旧证据；稳定 `term_id` 不因词形调整而重编号。保留未完成事项，不为“完整”而补写未知字段。

### 2. 建立候选，不急于定名

从原文定义、方法描述、图表说明及中英文对应语境提取候选。分别保存中文词形、英文词形、别名、子方向和候选来源。翻译者自行推定的对应必须显式标为待核对，不能伪装成原文对应。

### 3. 逐条读取证据

每条证据至少关联一个来源，并保存：

- 文献标识与入口 ID；
- **逐字、适度截取的原文短引文**，不改写、不拼接成一句；
- 可定位位置（页码、章节、段落、图表、行号或来源卡锚点，以材料实际可用者为准）；
- 实际阅读范围、引文语言和关联条目；
- 该引文支持的是定义、中文用法、英文用法、中英对应还是使用边界。

全文未取得时明确阅读范围；摘要或来源卡只能支持其实际包含的内容。`missing`、`unread`、`access_failed` 来源不能提供已读引文。不要创造 DOI、标题、页码或引文。

### 4. 核对概念与边界

分别核对：概念是否同一、词性/层级是否一致、中英文是否指同一测量或对象、定义是否由引文支持、适用范围和易混概念是否明确。英文和中文分别出现在不同来源时，需要足够的桥接证据；仅凭字面互译不能确认专业对应。

每条正式术语在 `concept_audit.direction` 分别记录 ZH→EN 与 EN→ZH 的所指核对，避免把“孔宽/孔径”“吸附量/孔容”等不同量仅因字面相近而合并。数值边界必须记录量名、原单位、上下端点及开闭区间；孔宽与孔径不可擅自互换，体积、质量、摩尔和相对压力等单位/量纲不可混写。换算只改变表示，不能成为定义或边界的证据；保留原值、原单位和换算式。来源采用特定分类惯例时注明其适用范围，不把一种惯例无条件推广到所有材料。

只有定义、术语用法、中英对应和基本使用边界均有可回查依据时才标 `status: "collected"`，并覆盖 `term_usage`、`definition`、`bilingual_mapping` 三类证据。评审状态可另存 `review_status`，不得把整理者收录写成评审已通过。其余条目写入 `pending.json`，给出具体原因、已有证据、缺口和下一步动作。

### 5. 归并重复与维护版本

只有概念相同且语境证据支持时才合并。保留一个稳定主 ID，在 `changes.json` 记录被合并 ID、去向、修改前后值、理由和证据。别名进入 `aliases`，不要静默删除旧词形。概念不同但词形相近者不得合并。

C03 逐条响应公开变更请求，每条 `request_id` 至少有一条处理记录；访问失败时保留旧条目并标待补证。逐处修改填写 `field`，`before`/`after` 使用真实旧值和新值；文本字段必须是可逐句对照的原句和改后稿，不得用“已优化”代替。无法修改或核对后无需修改时也要记录请求处理状态、真实原值和原因。

### 6. 输出并回查

每个运行案例输出以下七个文件：

| 文件 | 内容 |
|---|---|
| `terms.json` | 稳定 ID、中英文、子方向、定义、使用边界、别名、证据 ID、收录/评审状态、来源状态 |
| `pending.json` | 待补证 ID、现有表达、原因、缺口、关联来源/证据、下一步 |
| `sources.json` | 来源/文献标识、入口关系、版本、读取状态、实际范围、可用哈希 |
| `evidence.json` | 逐条真实短引文、具体位置、阅读范围、来源与条目关联、支持用途 |
| `changes.json` | 新增、修订、补证、合并及未执行请求的前后值和理由 |
| `run-log.json` | 输入、环境、工具、实际步骤、未完成项和运行状态 |
| `summary.md` | 实际范围、数量、限制、待办；不得把结构通过写成学术通过 |

输出位置：按 `input.json` 的 `output_directory`（相对该 `input.json` 所在目录，如 `outputs/C01`）写出七个文件；执行器或案例说明指定了其他输出位置时，以指定位置为准。不覆盖原始材料。

`/app/output/result.json`：只有执行器或案例说明要求该文件时才生成，并写到其指定的位置；外层字段保持 `case_id`、`status`、`input_path`、`artifacts` 四个不变（`status` 与 `run-log.json` 的 `run_status` 一致，`artifacts` 的键为七个文件名，值与独立文件相同）。公开 `input.json` 只给出 `output_directory`、未要求该文件时，不生成 `result.json`，也不臆造字段；七个独立文件始终是正式产物。

字段约定见 `rules/output-contract.md`，空结构见 `templates/`。五个数据文件采用公开契约的顶层对象包装，不再使用 v1 顶层数组。运行后必须执行校验器并记录退出码（脚本位于 Skill 包内 `scripts/validate_library.py`；Skill 按评测器约定挂载到 `/skills/weekly-skill` 时，绝对路径为 `/skills/weekly-skill/scripts/validate_library.py`；找不到脚本时如实记录为未运行，不得声称已校验）：

```bash
python scripts/validate_library.py /path/to/case-output --input /path/to/input.json
# 工作审查的单一封装也可直接检查：
python scripts/validate_library.py /path/to/result.json --input /path/to/input.json
```

校验器检查 JSON 可解析性、官方字段、ID 唯一性、双向证据关联、来源摘录一致性、声明材料状态、数值边界结构及可自动核对的逐处前后值。引文是否足以支撑学术概念、译名是否符合领域习惯仍需 Agent/人工判断。警告或错误必须如实保留；校验通过不代表术语概念正确。

体积约束：`quote` 必须是连续的逐字短引文，单条不超过 300 个字符；`sources.json.excerpts` 只保存实际读到的有限片段；不得把整份材料、整张来源卡或完整工具日志嵌入任何产物。单个 `result.json`（如生成）不超过 100 KB，超出时缩减重复的日志与摘录，不删证据关联。

## 运行状态判定

`run-log.json` 的 `run_status` 只取下列四值，按条件判定，并在 `summary.md` 写明依据：

| 取值 | 判定条件 |
|---|---|
| `completed` | `input.json` 声明的全部必需材料均为 `read`，七个文件齐全，`unfinished` 为空，校验器实际运行且退出码为 0 |
| `partial` | 已形成部分正式术语、证据或变更，但仍有未读/缺失的必需材料、未完成的请求或步骤；`unfinished` 逐项列明 |
| `not_run` | 必需材料缺失或未取得，未产生任何正式术语、证据或变更（三个表为空） |
| `failed` | 运行中断、工具错误或产物无法写出；已完成的中间结果原样保留并说明中断点 |

校验器未运行或退出码非 0 时不得记 `completed`。

## 加载与运行记录

- 加载方式：评测器把 Skill 包安装到 `/skills/weekly-skill`（或执行器指定的 Skill 根目录）后完整读取 `SKILL.md`，再按需读取 `rules/output-contract.md` 与 `templates/`。依赖只有 Python 3.10+ 标准库（见 `requirements.txt`）；无网络、无第三方包、无凭证。
- 每次运行必须把下列内容写入与七个文件同目录的独立文件 `run_record.json`（空结构见 `templates/run_record.json`）：Skill 加载路径及 `SKILL.md` 是否完整读取；执行模型名称与版本（不可得写 `unknown`）；采样设置（temperature、top_p、seed，不可得写 `unknown`，不得编造）；工具列表与网络使用；`started_at`/`ended_at`（ISO 8601 含时区）；`input.json` 及其声明的每个材料文件的相对路径、读取状态与 SHA-256（缺失文件为 `null`）；校验器命令原文、是否实际运行与退出码；完成状态（与 `run_status` 一致）及未完成项。
- 校验器必须实际运行并记录退出码；未运行时 `validator.run` 为 `false`、`exit_code` 为 `null`，不得写成通过。
- 运行上下文一律放在独立文件 `run_record.json`，不写进七个契约文件，也不向 `result.json` 添加未知键。依据：`scripts/validate_library.py` 只检查 `run-log.json` 的必需字段是否出现，不拒绝额外键，但平台契约是否允许未知键本地无法核实；校验器按目录检查时只读取七个固定文件名，按 `result.json` 检查时只读取 `artifacts` 内的固定键，因此不会误读该文件。
- 记录只写声明的相对路径，不写本地绝对路径、令牌或凭证。

## 异常与停止规则

- 材料不全：交付当前结果，运行状态用 `partial` 或 `not_run`，列明缺失和受影响条目。
- 无法确认中英对应：保留候选到待补证表，不猜测。
- 引文位置不清：证据不可用于正式收录，先补定位。
- 达到时限：保存已读范围、原始结果和待办，不声称完成剩余案例。
- 公开材料尚未取得：只可使用模板和合成结构测试，不声称 C01—C03 已运行或通过。
