# 好任务

本 Skill 面向从研究记录和带来源状态的讨论提纲起草完整科研讨论的场景，适用于需要同时保持发现清晰、限制有据和正文可直接续写的任务。输入包括研究事实、设计边界、阴性结果、待核实问题、未来建议以及文体和范围要求；输出仅为符合要求的讨论正文及执行器另行采集的机器结果。它不将待核实问题写成研究缺陷，不联网补证据，不按否定词数量清稿，也不处理没有材料支持的科学推断。该任务能减少作者逐句追查“多出来的疑虑”的返工，同时避免把必要限定一并删掉。

# 好作品

`SKILL.md` 先按 `input.json/material_base` 核验全部 `materials` 文件，再以内部“主张—来源”账本串联来源分类、起草、限定句回读和发现保真核对；`rules/claim-source-rules.json` 固定各类提纲信息的可用方式、材料门槛和内部记录字段；`templates/internal-review.md` 提供不随正文交付的 `review-matrix` 与 `revision-plan`，把原句、改后稿、理由和证据定位连起来，无实际修订时保留空数组。设计把待核实问题、真实限制和未来建议分开，并把无据退让预防放在起草前，而非成稿后机械删词。公共主响应保持自然正文；公开案例（`output_mode: natural_text`）不要求 `/app/output/result.json`，不生成、不臆造字段，只有执行器或案例说明明确要求机器结果并指定位置时才按其字段写出。运行状态 `status` 取 `completed`/`partial`/`failed`/`not_run`，判定条件写在 `SKILL.md`；执行器提供可写机器输出位置时，加载路径、模型与采样设置（不可得 `unknown`）、时间、输入文件名与 SHA-256、检查执行情况及内部矩阵/修订表写入独立文件 `run_record.json`。新案例只需替换研究记录、提纲和文体配置，不依赖固定答案、外部包或凭证。

# 好效果

原合成静态测试 `python work/test_static_example.py`（工作目录脚本，不在提交包内）已通过，检查待核实问题未变成缺陷、真实设计边界保留、正文无来源表，以及规则和 frontmatter 结构。已下载并校验公开 C01—C03 input 和公共要求，5/5 资源大小与 SHA-256 匹配；按当前 Skill 逐案解析并检查 materials，发现每案的 evidence.json、evidence.md、outline.md 均未随公开导出提供。三案已实际写入本地工作目录 `work/public_outputs/<case>/result.json`（不在提交包内）：均为 `failed`、`result=null`，review-matrix 只记录三条材料缺失，revision-plan、原句改后稿和研究证据映射为空，执行器独立字段为 `null`。没有从任务摘要生成正文，没有联网，没有伪造修订或词数，也没有运行官方 Harbor/A/B 或测量 R/V/S；这不代表官方案例完成或线上 evaluation_error 已恢复。证据见 `work/PUBLIC_CASE_REVIEW.md`（工作目录）。2026-12-24 按审计做文档修改后重新执行 `python work/test_static_example.py` 与 `python work/test_public_cases.py`，均通过；本包没有校验脚本，未声称任何自动校验。
