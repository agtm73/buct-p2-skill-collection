# 输出字段约定（v2，对齐公开 common/output-requirements.md）

本约定落实公开七类产物。`terms.json`、`pending.json`、`sources.json`、`evidence.json`、`changes.json` 均为带固定顶层键的 JSON 对象，不再使用 v1 的顶层数组；`run-log.json` 为对象，`summary.md` 为 UTF-8 Markdown。校验器暂时兼容 v1 以复跑旧合成测试，新运行必须使用本版官方包装结构。

工作审查用的单个 `result.json` 采用 `case_id`、`status`、`input_path`、`artifacts` 四个外层字段；`artifacts` 的键为上述七个文件名，值与独立文件内容相同（`summary.md` 为字符串）。这只是工作封装，不替代正式运行时的七个文件；只在执行器或案例说明要求 `/app/output/result.json`（或其他指定位置）时生成，公开 `input.json` 未要求时不生成、不臆造字段。

## terms.json / pending.json

顶层分别为 `{"library_version": "...", "terms": []}` 与 `{"terms": []}`。每项必需：`term_id`、`zh`、`en`、`subfield`、`definition`、`usage_boundary`、`aliases`（数组）、`evidence_ids`（数组）、`status`、`status_reason`。正式表为 `status=collected`，待补证表为 `status=pending`；待补证的 `status_reason` 必须具体说明缺失证据或冲突，未知表达用空字符串且不得猜译。`review_status`、`origin_status` 可作为附加字段，不能取代官方 `status`。

每条 `collected` 另需 `concept_audit`，用于保留概念方向和边界核验：

- `direction.zh_to_en`、`direction.en_to_zh`：分别写明中文所指与英文所指，以及反向核对结论；不能只写“字面互译”。`direction.same_referent` 必须为 `true`。
- `mapping_evidence_ids`：支持中英对应的证据 ID，至少一个，且必须是本条 `evidence_ids` 的子集。
- `boundary.kind`：`numeric`、`categorical` 或 `not_established`。正式收录不得用 `not_established` 代替边界核验。
- 数值边界另填 `quantity`、`unit`、`lower`、`upper`、`lower_inclusive`、`upper_inclusive`、`source_evidence_ids`。至少一个端点有值，单位非空，下端点不得大于上端点。孔宽、孔径、孔容、压力等量纲不得混写；区间端点是否包含按来源记录。
- 类别边界另填 `quantity`、`categories`、`source_evidence_ids`。单位换算不是定义证据；如做规范化，另填 `normalization.original_text`、`original_unit`、`conversion_formula`、`normalized_unit`，同时保留来源原单位，不得凭惯例改变边界。

## sources.json

顶层为 `{"sources": []}`。每项必需：`source_id`、`work_id`、`language`、`read_status`、`actual_reading_scope`、`excerpts`。`read_status` 为 `read`、`unread`、`missing`、`access_failed`。可选 `title`、`version`、`local_path`、`external_locator`、`sha256`、`concept_status`；未知书目信息省略或置 null，不虚构。

`excerpts` 每项必需 `excerpt_id`、`quote`、`locator`，只保存实际读到的有限逐字原文。同一论文的多个入口保留不同 `source_id`，以相同 `work_id` 归并；来源卡与来源索引不重复计文献。非 `read` 来源不得提供摘录。

## evidence.json

顶层为 `{"evidence": []}`。每项必需：`evidence_id`、`term_id`、`source_id`、`excerpt_id`、`quote`、`locator`、`support_type`、`concept_note`。`term_id` 可关联正式或待补证条目，条目也必须反向列出该 `evidence_id`。

`support_type` 只能为 `term_usage`、`definition`、`bilingual_mapping`。正式条目三类证据均须覆盖；中文和英文分别来自不同材料时，`concept_note` 说明桥接关系。`quote` 与 `locator` 必须和对应来源的 `excerpt_id` 完全一致；提供 `--input` 且来源索引可读时，还须与该索引中的有限摘录一致。编者转述只能写入 `concept_note`，不能放入 `quote`。

## changes.json

顶层为 `{"changes": []}`；C02 建新表可为空。每项必需：`change_id`、`target_id`、`change_type`、`before`、`after`、`reason`、`evidence_ids`、`status`、`actor`。`actor` 为 `agent` 或 `human`；人工修订另保留自动原始输出到 `raw/`。

逐处修改必须另填 `field`，`before`/`after` 保存该字段的真实旧值和新值，文本修改就是原句与改后句，不得只写“已优化”。`status=applied` 的 `modify` 要求前后值不同。合并另填 `merged_into`，保留旧 ID 去向与别名；转待补证不得静默删旧值。C03 每项公开请求必须由至少一条带相同 `request_id` 的记录响应，包括未执行/无需修改；未执行时用 `status` 和 `reason` 说明。提供旧表时，校验器会核对修改的 `before` 与旧表字段，并核对仍存续条目的 `after` 与新表字段。

## run-log.json

必需：`case_id`、`run_status`（`completed`/`partial`/`not_run`/`failed`，判定条件见 `SKILL.md`「运行状态判定」）、`input_path`、`model`、`tools`、`mode`、`network`、`started_at`、`ended_at`、`human_revision`、`actual_steps`、`unfinished`、`known_limitations`、`material_audit`。模型未暴露的版本记 `unknown`，不补造参数。

## run_record.json（独立运行记录，不属于七个契约文件）

每次运行另写 `run_record.json`，与七个文件同目录，保存 `skill`（加载路径、`SKILL.md` 是否完整读取及其 SHA-256）、`dependencies`、`run_context`（`model`、`sampling`、`tools`、`network`、`started_at`、`ended_at`）、`inputs[]`（声明相对路径、`read_status`、`sha256`）、`validator`（`command`、`run`、`exit_code`）和 `status`。模型标识、采样设置（temperature/top_p/seed）不可得时写 `unknown`，校验器未运行时 `run=false`、`exit_code=null`。该文件不被 `scripts/validate_library.py` 读取，也不得把它的键并入 `run-log.json` 或 `result.json`；空结构见 `templates/run_record.json`。

`material_audit` 逐项含 `path`、`read_status`，路径与 input 中声明的相对路径一致，可附 `error`。任务声明的 `source_index`、`existing_library`、`evidence_file`、`change_requests`、`instructions`、`output_requirements`（非 null）均须审计。缺失材料不得记为已读；存在但未读记 `unread`。`not_run` 不得含正式术语、证据或变更，`completed` 不得仍有未读的必需材料。

## summary.md

至少写明案例、实际完成范围、正式/待补证数量、独立文献计数方式、来源读取限制、关键逐处修订、结构检查结果和未完成事项。材料缺失导致未运行时明确写“未形成术语成果”，不能用空表冒充完成。合成样例与真实公开运行分开；结构检查通过不等于学术核验通过。
