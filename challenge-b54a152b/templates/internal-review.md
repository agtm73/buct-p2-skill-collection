# 内部回读清单与证据记录（不要附在讨论正文后）

## A. 材料与最终回读

- [ ] 已按 `input.json/material_base` 核验所有 `materials` 文件存在、非空、可读，并实际读取；未用任务摘要替代研究记录。
- [ ] 每项主要发现均有研究记录位置，方向、对象、条件和证据力度未改变。
- [ ] 每个限制句都能回指 `design_boundary` 或 `documented_limitation` 等实际材料。
- [ ] 没有将 `unverified_question` 写成已存在的缺陷或机制。
- [ ] 没有将 `future_recommendation` 写成当前不足或已完成实验。
- [ ] 阴性结果、忠实引文和适用边界仍然保留。
- [ ] 没有为“显得谨慎”新增无具体依据的通用退让。
- [ ] 解释、观察和因果主张保持原有区分，未新增数字、引用或显著性。
- [ ] 正文完整、符合指定文体和范围，未附内部账本、自评或动作标签。
- [ ] 未实际执行的词数统计、外部核对、A/B 或平台采集均记为未检查/空值，不写成通过。

## B. review-matrix（内部工作记录）

每项主要发现、阴性结果、设计边界、真实限制、待核实问题及未来建议各建一行。`source_path` 必须是当前案例真实文件；`source_locator` 使用可回查的 JSON 路径、标题或逐字片段，不能只写“材料中”。`draft_sentence_id` 指向本轮正文实际句子；因材料缺失未起草时矩阵只记录材料审计失败，不创建虚构主张行。

| review_id | original_claim_or_sentence | source_path | source_locator | source_category | risk_or_function | decision | draft_sentence_id | status |
|---|---|---|---|---|---|---|---|---|
| R001 | 逐字主张或原句 | materials/evidence.json | 精确 JSON 路径/片段 | reported_finding | 主要发现 | retain/revise/omit/open/future | S001 | checked |

## C. revision-plan：原句 → 改后稿（内部工作记录）

只有存在用户旧稿或本轮上一稿且确需修改时建行。`original_sentence` 逐字复制，`revised_sentence` 是实际采用稿；两者不得都凭空生成。删除整句时 `revised_sentence` 使用空字符串并说明理由。`evidence_review_ids` 必须指向 B 表已有记录；无据退让的删除也要引用证明其为待核实/无据的来源行。首次起草且没有修订、或材料缺失无法起草时使用空数组 `[]`，不要伪造“优化前后”。

| revision_id | original_sentence | revised_sentence | reason | evidence_review_ids | applied_in_final | preserved_boundaries |
|---|---|---|---|---|---|---|
| V001 | 逐字原句 | 实际改后稿或空字符串 | 具体来源状态/科学保真理由 | R001 | true/false | 对应真实边界 |

## D. 诚实性收尾

- 自然主响应仅为正文；内部矩阵、修订表和自评不随正文交付。
- 公共案例不要求 `/app/output/result.json`，不生成；只有执行器或案例说明明确要求机器结果并指定位置时才按其字段写出。
- 执行器提供可写机器输出位置时，运行上下文（加载路径、模型与采样设置、时间、输入文件名与 SHA-256、`status`）写入独立文件 `run_record.json`，本表 B、C 节的内容放入其 `work_records`；本包没有校验脚本，不得声称运行过自动校验。
- 本地 `result.json` 若仅作调试包装，不冒充公共官方契约；无正文时 `result=null`，不能用空字符串伪装完成。
- `case_id` 只取自当前输入；`request_id`、执行器状态、哈希等无独立通道的信息为 `null`。
- 材料缺失、要求冲突或检查未运行时，明确列出，不生成流畅但无证据的讨论。
