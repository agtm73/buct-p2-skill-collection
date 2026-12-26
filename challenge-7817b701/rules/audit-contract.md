# 公开运行审计字段（v2）

本约定只扩展机器 `evidence`，不改变自然主响应，也不要求选手预交固定案例答案。外层仍严格为 `case_id`、`result`、`evidence`、`status`、`uncertainties`。

## 材料与执行状态

`result` 为对象，必需 `execution_status`（`completed`/`partial`/`not_run`/`failed`）与 `turns`。无法执行时 `turns=[]`，并在 `result.message` 和外层 `uncertainties` 写明具体缺口。每个正常轮次为 `{"request_id":"T01", "response":"本轮真实主响应"}`；澄清也是 `response`，不先附猜测稿。

`evidence.material_audit` 必须覆盖 input 的 `materials` 中每一个相对路径，每项为 `path`、`read_status`（`read`/`unread`/`missing`/`access_failed`）及可选 `error`。提供 `--input` 时校验器解析真实文件状态：不存在的文件只能为 `missing`；存在但不能标 `missing`；完成运行不得留下缺失、未读或访问失败的必需材料。

`evidence.corpus_audit` 必需 `status`、`references`、`limitation`。本公开套件只有合成科研材料，没有 Rhetorical Moves 语料库，故本次审查结果为 `not_provided`、空 `references`，不得产生语料库频率或体裁规范已验证的结论。若未来确有语料，`task_material_only` 和 `external_corpus_verified` 均需可定位引用；当前离线和未声明语料条件下，校验器拒绝后者。

## 逐轮与逐交付件

`evidence.turn_audits` 与 `result.turns` 按相同 `request_id` 和顺序一一对应。每项含 `request_id` 与 `deliverables`。每个交付件必需：

- `deliverable_id`：轮内稳定唯一；
- `action`：`quote`/`faithful_translation`/`edit`/`draft`/`judge`/`explain`/`clarify`；
- `source_object`、`source_version`、`source_path`、`purpose`、`authorized_scope`：明确对象、版本、用途和范围；纯澄清可为 null 并写 `not_applicable_reason`；
- `main_output_ref`：指向本轮真实响应的位置说明；
- `rhetorical_moves`：逐组审计数组。`quote`、`faithful_translation`、`edit`、`draft` 至少一组；`clarify` 等无源文本交付件可为空，但须 `no_moves_reason`。

## 每组 Rhetorical Moves

每组必需 `group_id`、`original_text`、`revised_text`、`move_before`、`move_after`、`strategy`、`strategy_reason`、`evidence_refs`、`corpus_basis`。编辑改变文字时另需 `change_reason`。校验器在源附件可读时检查 `original_text` 确实逐字存在于指定源文件（含 JSON 字符串值），并把 `source_path` 限定在 input 声明附件内。

策略枚举：

- `preserve`：原样保留该组功能与命题，`revised_text` 必须等于 `original_text`；
- `faithful_translate`：只转换语言，保留全部命题、否定和限定；
- `remove_unsupported_hedge`：仅删除研究记录不支持的无据退让，需非空 `evidence_refs` 和 `change_reason`；
- `restore_supported_limitation`：恢复有来源的限制，需非空 `evidence_refs`；
- `recast_move`、`reorder`、`other_authorized_edit`：授权内调整，需 `change_reason`，必要时附证据。

`quote` 的所有组只能 `preserve`；`faithful_translation` 可使用 `faithful_translate` 或对无需转换的锁定文字使用 `preserve`。脚本只检查字段、策略与部分文字关系，不能从字符串判断翻译完整、移动功能标注正确或授权范围语义合法。

每组 `corpus_basis` 必需 `status`、`references`、`claim`。`not_provided` 时引用必须为空，`claim` 明确策略不依赖未提供语料库。组级状态不得声称比全局 `corpus_audit.status` 更强的验证。没有语料库不妨碍依据当前文本功能做忠实翻译或有记录支持的编辑，但不得把这种判断包装成语料库证据。
