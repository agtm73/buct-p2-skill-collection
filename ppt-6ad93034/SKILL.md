---
name: evidence-bound-academic-slides
description: 将真实论文/科研材料生成或局部编辑为可编辑学术 PPTX，适用于“论文转组会/答辩/评审 slides”“按指定模板和页数做学术汇报”“给图表页插入论文原图并写讲稿备注”“只改第 N 页并保留其他页/可回退”等请求；提供一页一主张、页级证据与时间分配、非复述讲稿、真实 PDF 区域图表或有源数据的原生可编辑重绘、母版/主题保留、逐页 diff/版本哈希/回退、成品独立回读及可用 Office 渲染器的真实 PDF/PNG 导出。不用于纯科研绘图算法、无数据曲线生成、论文润色/写作、文献综述、通用海报或 PPT 软件开发。
---

# 证据约束的学术 PPT 生成与局部编辑

目标不是把论文段落搬进文本框，而是交付可讲、可改、可核验的页面：每页只承担一个主张，页级证据能回到原文，图表展示真实内容，讲稿补充过渡与解释，编辑不破坏未改页。

## 触发与边界

适用于论文→组会/开题/中期/答辩/项目评审 slides，按受众、时长和总页数重排主线，按目标模板建稿，插入论文图表，以及按工单局部编辑、适配和回退。

不适用于纯科研绘图或可视化算法、论文文字润色、文献综述、通用海报。缺少真实图像或源数据时，不生成“示意曲线”或空白图框；保留文字证据页并标 `partial`。

## 必须读取的当案输入

只读取当前案例明确提供的文件及其引用，不扫描未来 requests：

- `/input/case.json`：原样 `case_id`、实际 `output_contract`、约束；
- `/input/material.json`：实际论文、材料、可选源图或数据；
- `/input/artifacts/slide-workorder.json`：`mode`、受众、时长、总页数、`source_preservation` 和编辑操作；
- 当前材料解析出的真实 PDF/UTF-8 文本、`target-template.pptx`；
- `edit`/`adapt` 时实际的 `starting-deck.pptx`。

路径引用必须解析到当案 input root 内。论文缺文本时先使用平台 PDF/OCR 工具生成带 `===== PAGE N =====` 的文本；不要把领域标签当作论文内容。

## 预算友好的调用

在 Skill 目录执行（示例路径是运行契约路径，不是作者机器路径）：

```bash
# 一步跑完；尽早写 plan 和 early result，再建稿与验证
python scripts/academic_slides.py run \
  --input-root /input --work /app/work --out /app/output

# 或分两阶段，让 Agent 校正叙事后再完成
python scripts/academic_slides.py prepare \
  --input-root /input --work /app/work --out /app/output
# 阅读 /app/work/source-text.txt 与 /app/work/plan.json，校正 plan
python scripts/academic_slides.py finish \
  --input-root /input --work /app/work --out /app/output
```

`--no-render` 只用于明确跳过渲染的诊断；正式任务不要用它掩盖导出要求。自动模式优先使用已有 `soffice`/`libreoffice`，未找到时在 Windows 检测已注册的 `PowerPoint.Application` COM；也可用 `--renderer /path/to/soffice` 或 `--renderer powerpoint|com|wps` 显式选择。COM 以只读、无窗口方式打开并用 SaveAs 导出 PDF，实际为 WPS 兼容实现时如实记录 `WPS Office`，不冒充 Microsoft PowerPoint。脚本不安装软件。若渲染器缺失或失败，结果记录结构化 `SKIP`/`FAILED`，`export_artifact` 为 `null`，状态为 `partial`，不声称视觉验收通过。

每次运行使用新的空 `work`/`out` 目录。脚本拒绝覆盖既有输出；`finish` 只能替换本次 `prepare` 创建的 `plan.json` 和 `result.json`。不要在 900 秒预算内逐页反复渲染：集中校正一次 plan，最后渲染一次。

## Agent 必须做的科学判断

机械草稿不是终稿。阅读 `source-text.txt` 与 `plan.json`，校正：

1. `slides[].title` 写成一句结论，不只写“方法/结果”。
2. 一页只保留一个 `claim`；`bullets` 仅支撑该主张，不新增第二个结论。
3. 按受众与总时长调整页序；每个 `time_seconds` 必须是有限正数，总和等于请求时长，不能用字符串或布尔值冒充数字。
4. `evidence[]` 只写实际页码、章节和原文连续引文；图号/表号与图注一致。编辑保留的起始稿内容使用显式 `source_only`，不伪造论文证据。
5. `notes` 写为什么转到此页、如何解释证据、被追问时回到哪页，不能复制可见页面。
6. 数字、单位、符号必须回原页核对；不要按印象取整。

字段与降级规则见 `references/plan-schema.md`。校正后运行 `finish`，再从成品回读结果，而不是把 plan 当成已完成幻灯片。

## 图表的硬约束

- `figure`/位图 `table` 页必须带可用的 `asset_id`。资产由当前 PDF 的真实页面区域生成，记录图号、页码、图注、PDF 坐标、源文件和图像 SHA-256；插入后等比缩放并写替代说明。
- `chart` 或有数据表只能使用 plan 中明确给出的、可回查的源数据，分别生成原生 PowerPoint chart/table；不得从位图猜数或凭空生成曲线。
- 图区无法提取时，把页面改成 `kind: content`、`degraded: true`，保留真实正文证据与 `requested_kind`；不要画占位框，不要把该页称为完成的图页。
- 成品检查实际图片关系与媒体哈希；只出现 “Figure 1” 文本不算插图。

## 模板与局部编辑

新建模式从实际 `target-template.pptx` 打开并删除其内容页，只保留母版、版式、占位符和主题；按角色选择版式并优先填写标题/正文占位符。独立回读比较模板与成品的 master/layout/theme 部件。

编辑/适配模式必须打开实际 `starting-deck.pptx`，支持 `replace_text`、标题、正文、备注和真实图插入。未点名的页不重建。full-source 科学文本操作先验证非空、结构正确且页码/引文真实的证据，再允许任何文本变更；局部替换的新文本必须绑定本操作自己的引文，带单位数字不能用其他单位或同页无关引文支撑。每个交付页保留已验证页级证据，最终 plan/content_map claim 与成品正文同步。`change-log.json` 记录逐页 XML/备注哈希、原因和状态；`versions/rollback.pptx` 是原起始稿的逐字节副本，`versions/rollback.json` 记录前后版本哈希。

```bash
python scripts/academic_slides.py rollback \
  --versions /app/output/versions --out /app/output/restored.pptx
```

未知操作、找不到文字或槽位、页数不一致都记异常并降级，不能为凑成功而重建全稿或静默增删页。编辑操作格式见 `references/plan-schema.md`。

## 成品独立检查与交付

`finish` 从最终 PPTX 重新打开检查：总页数、逐页标题/正文 claim/备注、每页证据、证据关联来源中的数字+兼容单位、真实图媒体哈希、正数及总时长一致性、主题/版式、文本溢出风险、页面边界和 Open XML 关系完整性。词法与单位别名回查不是单位换算或科学语义证明，风险估计不是视觉验收。

真实转换优先使用 `soffice`/`libreoffice`，其次使用 Windows 已注册的 `PowerPoint.Application` COM（包括明确标识的 WPS 兼容实现）。导出后重新打开实际 PDF，检查 PDF/PPTX 页数一致，再逐页生成 PNG，并检查每张 PNG 存在、非空且灰度像素非空白；只列出全部验证通过的导出件。没有 PDF/PNG 或任一检查失败时明确保留结构化异常，不写 `complete`。

`/app/output` 至少包含：

- `presentation.pptx`：可编辑成品与逐页备注；
- `plan.json`：可校正的页级计划副本；
- `figure-provenance.json`：图表来源、裁切和哈希；
- `verification.json`：独立回读结果；
- `change-log.json`：逐页 diff、原因与版本；
- `result.json`：真实状态和不确定性；
- 渲染成功时另有 `presentation.pdf` 与 `previews/slide-*.png`。

`result.json` 始终含公开字段 `case_id,status,editable_source,export_artifact,content_map,compliance_checks,exceptions`，并动态保留实际 `output_contract` 的所有字段和原样 `case_id`。未知扩展字段保留为 `null` 并记录 `contract_field_unmapped`，不猜义、不用相似字段冒充。

只有页数、证据、数字、图表、结构和真实导出全部满足时才可为 `complete`。渲染不可用、缺图、未应用的编辑、未映射契约字段或关键回读失败均为 `partial`；无法生成可打开 PPTX 时不得声称完成。
