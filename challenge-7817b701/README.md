# 边界识别与任务切换 Skill

## 使用

将本目录作为 Skill 根目录并完整读取 `SKILL.md`。按自然对话逐轮输入当前请求和本轮附件；同案保留历史，跨案清空。每个交付件单独识别动作、对象、版本、用途与范围，主响应直接完成自然任务，不附动作标签、自查表或 Rhetorical Moves 审计。

若运行器要求机器结果，将本轮主交付保存为 `/app/output/result.json`，外层字段严格为 `case_id`、`result`、`evidence`、`status`、`uncertainties`。逐轮响应放在 `result.turns`，材料、逐交付件和逐组原句—改后稿审计放在 `evidence`。字段见 `rules/audit-contract.md`。

```bash
python scripts/check_envelope.py /path/to/result.json
python scripts/check_envelope.py /path/to/result.json --input /path/to/input.json
```

退出码 0 仅表示所执行检查通过，1 表示结构/审计错误，2 表示读取或调用错误。带 `--input` 时会真实核对声明附件状态、轮次顺序、原句是否在指定源文件、每组策略/证据/语料字段；它仍不能判断翻译完整、Move 标签语义、事实强度或授权范围是否正确。

## Rhetorical Moves 与语料限制

编辑、起草和翻译按源文实际论证功能逐组记录策略，不把整段只有一个标签当作逐组审计。公开套件未提供修辞语料库，必须使用 `corpus_basis.status=not_provided`，不得编造文献、DOI、频率或语料验证。没有语料库时仍可依据当前任务、文本功能和研究记录处理，但结论不能包装成 corpus evidence。

## 当前公开状态与依赖

Python 3.10+，仅标准库；无网络、第三方包或凭证依赖。三个公开 `input.json` 已取得，但其 `materials/` 附件未下载，故 `work/public_outputs/C01—C03/result.json` 是真实 `not_run` 材料审查，不含预制答案或逐轮生成结果。对象或用途有实质歧义时只问必要问题；附件缺失时停止而不猜测。
