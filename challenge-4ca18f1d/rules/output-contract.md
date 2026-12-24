# 输出字段约定（本作品的可校验实现）

本约定落实题面公开的七类产物；官方 `common/output-requirements` 未随当前材料提供，若后续官方字段更严格，以官方冻结契约为准并保留迁移记录。五个数据文件均为 JSON 数组，`run-log.json` 为对象，`summary.md` 为 UTF-8 Markdown。

## terms.json

每项必需：`term_id`、`zh`、`en`、`subfield`、`definition`、`usage_boundary`、`aliases`（数组）、`evidence_ids`（非空数组）、`collection_status`、`review_status`、`origin_status`。`collection_status` 使用 `collected`；`review_status` 独立记录 `unreviewed`/`reviewed` 等真实状态，不预设评审通过；`origin_status` 使用 `existing`、`supplemented` 或 `new`。

## pending.json

每项必需：`pending_id`、`zh`、`en`、`reason`、`missing_evidence`、`source_ids`、`evidence_ids`、`next_action`、`status`。无法知道的表达用空字符串并解释，不得填猜测译名。`status` 默认 `pending`。

## sources.json

每项必需：`source_id`、`literature_id`、`read_status`、`actual_reading_scope`、`concept_status`。`read_status` 为 `read`、`unread`、`missing`、`access_failed`；`concept_status` 为 `corresponding`、`concept_mismatch`、`undetermined`。可选 `title`、`version`、`local_path`、`external_locator`、`sha256`。未知字段省略或置 null 并解释，不虚构书目信息。相同 `literature_id` 的多个入口必须在运行摘要中只计一篇文献。

## evidence.json

每项必需：`evidence_id`、`source_id`、`related_ids`、`quote`、`locator`、`reading_scope`、`language`、`supports`。`related_ids` 关联 term/pending ID；`supports` 是定义、中文用法、英文用法、中英对应或边界等说明。引文必须逐字短引且可在该来源定位；非 `read` 来源不得挂接证据。

## changes.json

每项必需：`change_id`、`target_id`、`change_type`、`before`、`after`、`reason`、`evidence_ids`、`status`。合并另加 `merged_into`；未执行请求用 `status` 和 `reason` 说明，旧值不得被抹除。

## run-log.json

必需：`case_id`、`run_status`（`completed`/`partial`/`not_run`/`failed`）、`input_path`、`executed_at`、`network`、`tools`、`actual_steps`、`unfinished`。未执行时 `executed_at` 为 null，工具与实际步骤为空数组，并在 `unfinished` 说明材料缺口。未知模型或随机设置如实记 null/unknown，不补造。

## summary.md

至少写明案例、实际完成范围、正式/待补证数量、独立文献计数方式、来源读取限制、结构检查结果和未完成事项。合成样例必须与真实公开运行分开。
