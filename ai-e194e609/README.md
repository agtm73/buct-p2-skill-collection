# 保真改写 Skill

## 环境与使用

Python 3.10+，脚本仅使用标准库，无凭证和第三方依赖。完整读取 `SKILL.md` 后，对当前 Word 先生成只读段落清单：

```bash
python scripts/docx_inventory.py /path/to/input.docx --output /path/to/inventory.json
```

逐目标改写并保存 `/app/output/result.json`（若执行器如此要求），外层为 `case_id`、`result`、`evidence`、`status`、`uncertainties`。`result.passages[]` 含 `target_id`、`source_locator.paragraph_index`、精确 `original_text`、`replacement_text`、`fidelity_check`。核对表须有非空保护说明和 `evidence_map[]`，每项以 `original_quote`、`replacement_excerpt`、`preserved_point` 映射原句、改后稿与保留点。完成后检查：

```bash
python scripts/validate_rewrite.py /path/to/result.json --input /path/to/input.json --expected-count 8
# 或用明确清单并核对原句来源
python scripts/validate_rewrite.py /path/to/result.json --input /path/to/input.json --expected E01,E02,E03 --inventory /path/to/inventory.json
```

必须显式给 `--expected` 或 `--expected-count`。退出码 0 仅表示结构、覆盖、原句定位及摘录映射合规，1 为结构/覆盖错误，2 为读取/调用错误。复杂 Word 内容、引文归属、科学含义和语言改善仍需语义复核；材料缺失时不得生成替换稿或用空结果冒充成功。

## 配置

复用到新案例时，按 `SKILL.md`「配置」节从当前输入取五项：体裁、语言、锁定范围（Word 编辑委托/锁定说明或 `input.json.instruction`）、作者要求（Word 各目标委托/`input.json.case_specific_instruction`/`common/task-instruction.txt`）、研究设计/术语说明（Word 随附说明）。取不到的项记 `not_provided`，不凭常识补造；实际取值与来源写入外层 `evidence.config`。配置不改变保真规则与输出字段。

## 运行记录

执行 Agent 完整读取 `SKILL.md` 后按第一至五节执行，依赖 Python 3.10+ 标准库。每次运行必须运行验证器，并写出与 `result.json` 同目录的 `run_record.json`：`case_id`、`model_id`（不可得写 `unknown`）、`random_settings`（不可得写 `unknown`，不得编造）、`python_version`、`run_timestamp`、`inputs[]`（文件名与 SHA-256）、`validators[]`（实际命令与退出码）、`completion_status`。验证器拒绝 `result.json` 的未知外层字段，因此运行记录是独立文件，不向 `result.json` 加外层键。`evidence_map` 摘录每条 ≤ 200 字符，不把 `inventory.json` 全文或验证器完整 stderr 嵌入 `result.json`，单次 `result.json` ≤ 100 KB。

## 公开开发材料状态

`m02/P01-NOT-RUN.json` 只是缺失标记，**不是合格的 P01 成果或 M02 运行记录**。当前没有 P01 Word，未生成九段替换稿。取得材料后应真实运行、保存输入配置/过程/输出/异常，再替换该状态文件。不要把 `work/` 合成例当作公开案例结果。
