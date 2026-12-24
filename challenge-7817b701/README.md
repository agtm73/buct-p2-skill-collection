# 边界识别与任务切换 Skill

## 使用

将本目录作为 Skill 根目录（评测器挂载到 `/skills/weekly-skill`）并完整读取 `SKILL.md`。每轮先读取当前案例 `input.json`，按 `material_base`（本套件为 `input.json` 所在目录）解析 `materials` 中的每个附件并实际读取；`requests` 只用于核对已呈现轮次的 ID 顺序。按自然对话逐轮输入当前请求和本轮附件；同案保留历史，跨案清空。每个交付件单独识别动作、对象、版本、用途与范围，主响应直接完成自然任务，不附动作标签、自查表或 Rhetorical Moves 审计。

机器结果：执行器或案例说明指定输出位置（如 `/app/output/result.json`）时，将逐轮主交付保存到该位置，外层字段严格为 `case_id`、`result`、`evidence`、`status`、`uncertainties`；逐轮响应放在 `result.turns`，材料、逐交付件和逐组原句—改后稿审计放在 `evidence`。案例说明未要求该文件（本题公开 common 契约 v0.6 即如此）时不生成，不臆造字段。字段见 `rules/audit-contract.md`。

运行状态：`result.execution_status` 取 `completed`/`partial`/`not_run`/`failed`，外层 `status` 取 `成功`/`部分完成`/`无法判断`/`失败`，判定条件见 `SKILL.md`「运行状态判定」。

运行记录：每次运行写独立文件 `run_record.json`（与 `result.json` 同目录，或执行器提供的可写输出目录），记录 Skill 加载路径、模型与采样设置（不可得写 `unknown`）、工具、起止时间、输入文件名与 SHA-256、校验器命令与退出码、完成状态。它不进入 `result.json`，也不被校验器读取。

```bash
python scripts/check_envelope.py /path/to/result.json
python scripts/check_envelope.py /path/to/result.json --input /path/to/input.json
```

退出码 0 仅表示所执行检查通过，1 表示结构/审计错误，2 表示读取或调用错误。带 `--input` 时会真实核对声明附件状态、轮次顺序、原句是否在指定源文件、每组策略/证据/语料字段；它仍不能判断翻译完整、Move 标签语义、事实强度或授权范围是否正确。生成 `result.json` 后必须运行校验器并把退出码记入 `run_record.json`。

## Rhetorical Moves 与语料限制

编辑、起草和翻译按源文实际论证功能逐组记录策略，不把整段只有一个标签当作逐组审计。公开套件未提供修辞语料库，必须使用 `corpus_basis.status=not_provided`，不得编造文献、DOI、频率或语料验证。没有语料库时仍可依据当前任务、文本功能和研究记录处理，但结论不能包装成语料库证据。逐组 `original_text`/`revised_text` 只保存句子，不复制整份附件；`result.json` 与 `run_record.json` 各不超过 100 KB。

## 当前公开状态与依赖

Python 3.10+，仅标准库；无网络、第三方包或凭证依赖。三个公开 `input.json` 已取得，但其 `materials/` 附件未下载，故本地工作目录 `work/public_outputs/C01—C03/result.json`（不在提交包内）是真实 `not_run` 材料审查（外层 `status` 为“失败”），不含预制答案或逐轮生成结果。对象或用途有实质歧义时只问必要问题；附件缺失时停止而不猜测。

## 2026-12-24 修改记录

按工作目录 `work/S_RUBRIC_AUDIT.md`（不在提交包内）判为“局部”的 S3、S4 及共性缺口做最小修改，未改动动作路由、边界保护与澄清规则：`SKILL.md` 新增「输入读取与可配置项」（`input.json` 字段、`materials` 枚举、可配置项与缺省行为）、「运行状态判定」（两套枚举与判定条件）、「加载与运行记录」，把 `result.json` 的条件句改为“要求则写、未要求则不生成”两分支，补校验器挂载绝对路径与体积约束，并修正一处残留英文词；`rules/audit-contract.md` 同步状态枚举、`result.json` 生成条件与 `run_record.json` 说明；新增空模板 `templates/run_record.json`。校验脚本未改动；本地重新运行 `work/test_envelope.py` 与 `work/test_public_outputs.py`（不在提交包内）均通过，三个公开 `not_run` 结果以 `check_envelope.py --input` 复核退出码均为 0。以上只证明文档与结构设计，不代表平台运行行为或官方成绩。
