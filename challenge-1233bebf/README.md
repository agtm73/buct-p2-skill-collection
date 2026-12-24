# G02 Graph Arrow & Layout Repair

本包指导运行中的 Agent 使用真实生图/编辑工具修正关系图，不包含预生成答案，也不依赖静态导出脚本。

## 内容

- `SKILL.md`：节点—边清单优先的执行流程与完成门槛。
- `templates/graph_plan.json`：拓扑、逐字标签和布局坐标的骨架。
- `templates/review.json`：真实工具轨迹与七项渲染检查骨架。
- `scripts/check_run.py`：G02 结构、契约、文件与正式证据检查。
- `scripts/contract_utils.py`：标准库通用辅助。
- `scripts/check_package.py`：提交包合法性检查。

## 运行

先按 `SKILL.md` 读取真实 `/input/case.json`、确认输入文件及实际工具，再生成图稿。正式校验命令见入口文档；每个契约要求的图稿/说明文件都传入 `--artifact`。对未识别表示法中的必填结果字段逐项传 `--required`。脚本只使用 Python 标准库。

边界框检查、JSON 字段检查和文件签名检查不能替代沿线追踪箭头或目检遮挡。`--structure-only` 只用于合成结构测试。工具不可用时诚实输出部分结果，不能把计划当图稿。

本次没有认证下载公开样例或生成质量样图；GitHub 链接未推送、未做公开访问验证。包内无图片或凭证。
