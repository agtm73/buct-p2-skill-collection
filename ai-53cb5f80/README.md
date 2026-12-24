# 语境判别 Skill

## 环境与使用

Python 3.10+，仅标准库，无网络、第三方包或凭证依赖。完整读取 `SKILL.md`，输入完整 Word、正式候选清单、锚点及作者范围。可先生成只读清单：

```bash
python scripts/docx_inventory.py /path/to/input.docx --output /path/to/inventory.json
```

逐候选给出严格二元判断，不输出改写稿。`candidate_groups` 的一组多成员只输出该组 ID 一次。机器结果外层为 `case_id`、`result`、`evidence`、`status`、`uncertainties`，`result.judgments[]` 含 `candidate_id`、`observed_features`、`verdict`、`contextual_function`、`evidence`、`handling_direction`；每条证据含精确 `quote`、`locator` 和 `candidate`/`context`/`design` 角色。

```bash
python scripts/validate_judgments.py /path/to/result.json --input /path/to/input.json --expected-count 8
python scripts/validate_judgments.py /path/to/result.json --input /path/to/input.json --expected C01-1,C01-2 --inventory /path/to/inventory.json
```

必须显式给 `--expected` 或 `--expected-count`；`candidate_groups` 不视为完整候选清单。退出码 0 仅表示结构、覆盖及可机检来源映射合规，1 为结构/覆盖错误，2 为读取/调用错误；不表示标签或理由正确。材料缺失时仍运行检查并保留缺项，不用空结果冒充成功。

## 配置

复用到新案例时，按 `SKILL.md`「配置」节从当前输入取四项：体裁（Word 编辑委托/`input.json.instruction`）、作者编辑范围（Word 作者要求）、锁定要求（Word 锁定说明）、术语或研究设计说明（Word 随附说明/`candidate_groups[].scope`）。取不到的项记 `not_provided`，不凭常识补造；实际取值与来源写入外层 `evidence.config`。配置不改变二元判断规则与输出字段。

## 运行记录

执行 Agent 完整读取 `SKILL.md` 后按第一至五节执行，依赖 Python 3.10+ 标准库。每次运行必须运行验证器，并写出与 `result.json` 同目录的 `run_record.json`：`case_id`、`model_id`（不可得写 `unknown`）、`random_settings`（不可得写 `unknown`，不得编造）、`python_version`、`run_timestamp`、`inputs[]`（文件名与 SHA-256）、`validators[]`（实际命令与退出码）、`completion_status`。验证器拒绝 `result.json` 的未知外层字段，因此运行记录是独立文件，不向 `result.json` 加外层键。每条引文 ≤ 200 字符，不把 `inventory.json` 全文或验证器完整 stderr 嵌入 `result.json`，单次 `result.json` ≤ 100 KB。

## 公开开发材料状态

`m02/P01-NOT-RUN.json` 只是数据缺口记录，**不是合格的 P01 判断结果或 M02 运行记录**。当前没有 P01 Word/候选清单，未生成公开参考判定。取得材料后须真实运行并保存输入配置、过程、输出和异常。`work/` 合成例不属于公开案例。
