# XRD Figure Repair

一个可直接运行的、保守的 XRD 双面板图稿修复 Skill。

## 调用

```bash
python -X utf8 fix_figure.py PACKAGE_DIR OUTPUT_DIR
```

`PACKAGE_DIR` 需要包含：

- `figure.svg`：符合题面 id 约定的源矢量图；
- `figure.png`：源位图，用于检查原分辨率和物理尺寸；
- `data.json`：题面规定字段；
- 可选 `tools/svg2png.py`：组织方参考转换器。

`OUTPUT_DIR` 中生成：

- `figure.svg`：保留画布、id、曲线几何的修复结果；
- `figure.png`：从最终 SVG 真实渲染的 300 dpi PNG；
- `issues.json`：逐项实际问题与修复记录；
- `result.json`：运行状态、问题数和实际导出器。

## 依赖与设计

XML 处理使用 Python 标准库。PNG 检查和元数据处理使用 Pillow；参考转换器不可用时使用预装 PyMuPDF。无网络访问，无凭证，无运行时包安装。

实现只改 `data.json` 或题面排版规则能证明的错误。它不根据猜测移动曲线、不重算 XRD 数据、不识别物相。版面检查（文字压线、重叠、出画布）只移动峰标签、样品名和卡片名，位移取能避开全部冲突的最小值。无法恢复的严重输入/运行错误使用非零退出状态，诊断写入 `result.json` 和标准错误，`issues.json` 保持空数组，不伪造成功或虚构 SVG 元素问题。

`example/` 目录是用公开 `示例图稿包/` 实际运行本脚本得到的 `figure.svg` 与 `issues.json`（平台提交包不允许放入 PNG，位图请在本地运行生成）。

详细规则和边界见 `SKILL.md`，实际合成验证见 `SUBMISSION.md`。
