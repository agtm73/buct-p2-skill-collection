# G04 Scientific Label & Bilingual Layout

本包供运行时 Agent 调用真实生图/编辑工具完成文字修正与中英双语排版，不是预生成图片或静态导出脚本。

## 文件职责

- `SKILL.md`：逐字审计、字体测量、真实编辑、双语排版与验收流程。
- `templates/label_audit.json`：权威目标文本、语言、Unicode 码点和显式换行。
- `templates/layout_config.json`：各要求语言版本的标签框、字体、字号和行高。
- `templates/review.json`：工具轨迹和八项真实图面检查。
- `scripts/check_run.py`：G04 文本/布局/契约检查。
- `scripts/contract_utils.py`、`scripts/check_package.py`：通用运行与文本包检查。

先按 `SKILL.md` 处理真实 `/input/case.json`，再生成图稿。正式校验命令见入口；其他契约产物逐个使用 `--artifact`，未识别表示法的必填结果字段逐个使用 `--required`。脚本只使用 Python 标准库。

`--structure-only` 只用于合成结构测试。文本码点、OCR 或边界框一致都不能替代实际看图；不得将期望值复制为观察值后自称通过。无工具或缺字形时诚实部分完成。

本次未认证下载公开样例、未生成质量样图；GitHub 链接未推送或验证公开访问。包内无图片或凭证。
