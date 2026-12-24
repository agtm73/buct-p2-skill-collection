# SUBMISSION

## 好任务

论文转学术 PPT 的真实难点不是把段落切到多页，而是把连续论证重写成可讲、可核验、可编辑的页级表达：一页一个主张，每页能回到论文的页码、章节、图表或引文，数字与单位不被搬运过程改写，讲稿提供过渡和追问预案而不是朗读页面。成品还必须保留模板约束、能真实打开编辑，并在渲染器可用时提供可检查的 PDF/PNG；做不到的部分要明确标为 partial 或 uncertainty。这个问题直接对应组会、答辩和科研汇报中的证据错配、讲稿缺失、版面崩坏与结果难复核。

## 好作品

本 Skill 以 `plan.json` 分隔科学判断与机械装配：Agent 负责主线、页序、页级主张和真实证据，脚本负责 PDF 文本抽取、PPTX 生成、备注写入、数字回查、渲染状态记录、预览复制和结果汇总。工作流集中改写一次 plan，适配 64 次模型请求 / 900 秒预算，避免逐页反复渲染。

```bash
python3 scripts/p2s.py all --pdf /input/paper.pdf --work /app/work --out /app/output --max-slides 10 --lang zh
# 审核并改写 /app/work/plan.json 后：build -> verify -> preview -> result
```

输入是实际论文 PDF（或带页分隔的 OCR 文本）、案例 `case.json`、页数/语言约束和可选 PPTX 模板。输出包括可编辑 `slides.pptx`、页级 `slides.evidence.json`、真实渲染件或不可用记录，以及含 `case_id`、`status`、`sources`、`uncertainty`、`changes`、`slide_notes`、`previews` 和 `output_contract_missing` 的 `result.json`。

本版从公开 repo 基线出发，只采用有合成回归证据的窄修复：跳过标题与作者之间的 arXiv/日期行；同号候选中优先采用带 `Figure 1:`/`Figure 1.` 标记的显式图注，而不是 `Figure 1 shows…` 正文引用；从成品 PPT 回读真实备注；把真实预览复制到输出目录；没有预览时保留空数组；让百分数进入数值抽取，并拦截原文不存在的单位数字 7%，同时继续忽略不带单位的页码/图号。保留显式契约缺字段审计，不采用 installed 版会混淆 `slide_*` 字段的模糊名称路由，也不采用绕过 Agent 主线修改的全自动命令。

## 好效果

本地使用明确标注的 4 页合成 PDF、三页最小 plan 和一组 `output_contract` 做端到端回归。候选版 20/20 项软件断言通过：显式图注优先于正文引用、PPTX 可重开且有可编辑文本、三页备注均存在且不等于页面文字、页级证据齐全、原文 42% 正例通过、plan 中篡改的 99% 和单位数字 7% 两个负例触发 `number_unverified`、成品备注回读到结果、空预览与缺字段审计符合预期。

对照同一夹具，repo 基线暴露作者行误取 arXiv、结果缺真实备注回读、预览字段/复制命令缺失；installed 版虽修复其中若干项，但其模糊路由会把 `slide_speaker_notes` 和 `slide_evidence_map` 都解析成 deck 路径，并移除了原 `output_contract_missing` 审计。因此本版没有整体替换为 installed 脚本。

这些结果是本地合成软件回归，不是三个官方案例结果，不是基础 Agent 对照，也不代表平台分数。本机无 LibreOffice；预览测试只验证现有文件复制机制，没有声称生成或目视检查真实 PPT 渲染件。科学主张质量、复杂模板、字体替换与真实渲染仍需在目标运行环境复核。
