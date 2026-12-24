# G03 Local Edit & Version Guard

这是供运行时 Agent 调用真实图像编辑工具的 Skill，不是静态图片导出项目。

## 文件职责

- `SKILL.md`：不可变版本、逐轮底图选择、局部保护和验收流程。
- `templates/version_ledger.json`：版本路径、哈希、父版本和创建轮次。
- `templates/edit_rounds.json`：每轮目标、蒙版、保护区、祖先继承、对照与日志。
- `templates/review.json`：工具轨迹和七项真实渲染检查。
- `scripts/check_run.py`：G03 哈希链和运行契约检查。
- `scripts/contract_utils.py`、`scripts/check_package.py`：通用运行与提交包检查。

先完整执行 `SKILL.md`，再按实际 `output_contract` 生成交付物。正式校验命令见入口；每个额外契约产物使用 `--artifact`，每个未被解析的必填字段使用 `--required`。所有脚本只依赖 Python 标准库。

`--structure-only` 只用于合成结构测试。哈希一致不等于视觉未漂移，脚本也无法证明工具轨迹或目检记录真实。工具不可用或版本来源不明时必须诚实部分完成，不得覆盖历史版本或声称生成成功。

本次未认证下载公开样例、未生成质量样图；GitHub 地址未推送或验证公开访问。包内没有图片、账号或凭证。
