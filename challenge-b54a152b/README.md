# 讨论起草 Skill

## 使用

1. 将本目录挂载为 Skill（评测器安装到 `/skills/weekly-skill`），完整读取 `SKILL.md`。
2. 提供本轮研究记录、带来源状态的讨论提纲，以及语言、文体、字数和范围要求。
3. 先按 `input.json/material_base` 核验 `materials` 中每个文件真实存在且可读，记录相对路径与 SHA-256，再按 `rules/claim-source-rules.json` 分类命题、起草并回读；输入清单和任务摘要不能替代研究材料。
4. Agent 内部以 `review-matrix` 映射主张/限定句证据，以 `revision-plan` 保存真实原句、改后稿、理由和证据；无旧稿或无修订时对应数组为空。
5. 自然主响应只给完整讨论正文，不附账本或自评。公共案例（`output_mode: natural_text`）不要求 `/app/output/result.json`，不生成；只有执行器或案例说明明确要求机器结果并指定位置时，才按其说明的字段保存同一正文，独立采集字段没有通道时保持 `null`。
6. 运行状态 `status` 取 `completed`/`partial`/`failed`/`not_run`，判定条件见 `SKILL.md`「运行状态判定」；执行器提供可写机器输出位置时，运行上下文写入独立文件 `run_record.json`（加载路径、模型与采样设置、时间、输入文件名与 SHA-256、检查执行情况、内部矩阵与修订表），不附进正文。

无需 Python 包、网络、模型 API 或凭证。`requirements.txt` 仅说明无第三方依赖。本包没有校验脚本，不声称任何自动校验。

## 失败处理与复用

材料缺失、附件不可读或要求冲突时，不补造事实；在运行记录说明状态和未完成项。准确原稿可保持，必要限定、阴性结果和忠实翻译不因形式特征被删除。复用到新案例时重新读取所有来源状态，不能沿用旧案例的内部账本。

## 当前验证范围与缺口

已下载 C01—C03 的 `input.json` 和公共要求，但其引用的 `materials/evidence.json`、`evidence.md`、`outline.md` 均未随公开导出提供。已按 Skill 对三案逐一做路径审计并写入本地工作目录 `work/public_outputs/<case>/result.json`（不在提交包内）；三案均为诚实 `failed`、`result=null`，没有生成讨论、原句改后稿或证据主张。公开清单完整性、缺失材料、review-matrix/revision-plan 空数组和执行器字段 `null` 的检查见 `work/PUBLIC_CASE_REVIEW.md`（工作目录）。这不等于官方运行或 A/B，平台 M02 留待材料齐全的正式运行采集。

## 2026-12-24 修改记录

按工作目录 `work/S_RUBRIC_AUDIT.md`（不在提交包内）判为“局部”的 S4 及共性缺口做最小修改，未改动材料门槛、来源分类与起草规则：`SKILL.md` 把 `result.json` 的条件句改为“公开案例不生成、执行器要求才按其字段写出”两分支，材料文件名改为按 `materials` 列表泛化并记录 SHA-256，新增「运行状态判定」（四值与条件）和「加载与运行记录」（加载方式、无依赖、必记字段、无校验器不得声称校验、落盘为独立 `run_record.json`、体积上限）；`templates/internal-review.md` D 节同步；新增空模板 `templates/run_record.json`。本地重新运行 `work/test_static_example.py` 与 `work/test_public_cases.py`（不在提交包内）均通过。以上只证明文档与结构设计，不代表平台运行行为或官方成绩。
