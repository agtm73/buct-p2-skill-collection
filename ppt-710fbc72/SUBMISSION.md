# 提交说明

## 好任务

科研演示迁移不是换封面或配色：真正困难的是把整册内容迁入指定模板，同时保留母版/版式/占位符继承、图表可编辑性、图号与来源，并处理长文本、多图、字体和导出环境差异。该问题直接影响组会、答辩和论文汇报的可复用性与复核效率，值得形成可重复执行、失败可定位的 Skill。

## 好作品

作品提供 `plan → run → verify` 三段确定性管线。运行时读取实际 case、材料、工单、目标模板和按模式需要的源稿；以目标模板为包基底迁移全册对象。标题/正文使用真实占位符，表格/图表/媒体关系跨包复制；长文本先分页，图片等比 contain，页脚页码与备注全册重建。

独立 zipfile + lxml 回读逐页 layout→master→theme、资源、备注、原生对象、文本和几何。真实 soffice 或 PowerPoint-compatible COM（可为 WPS）可用时才导出 PDF/PNG；否则明确 SKIP。异常、变更、偏差、来源、版本哈希与回退依据均落盘。输出目录非空即拒绝，不覆盖输入或历史结果；动态保留实际 output_contract 全字段及原样 case_id。

调用与字段详见 SKILL.md、README 和 references。依赖仅声明不自动安装。最小示例和验证全部使用合成内容。

## 好效果

仅报告本地合成测试，不是官方分、隐藏案例结果或公平 A/B：

- 程序生成含 2 个真实母版、独立主题和占位符的模板，以及 7 页源稿；长文本完整拆为 9 页，封面至结论均迁移。
- 独立解包确认每页继承链，实际使用两个母版；保留 3 张图片、1 个原生表格、1 个原生图表及嵌入工作簿，逐页备注、页脚和原生页码存在。
- 长文本、多图、宽图、缺版式/占位符、缺字体、失效媒体、图表嵌入工作簿丢失、页数冲突、动态契约字段、源文本防篡改、重复运行及导出失败路径均有断言测试。
- 同输入写入不同新目录时 PPTX SHA-256 一致；同目录重复运行返回非零且既有输出哈希不变。
- 本机没有 LibreOffice/soffice，但发现 PowerPoint.Application 注册到 WPS Office；管线通过只读 COM 实际导出 9 页 PDF，并由 PyMuPDF 生成 9 张 1440×810 PNG，页数、尺寸和非空白检查均为 PASS。另对 9 页迁移册和 4 页最小示例逐页查看实图，修复了继承占位符局部 xfrm 导致的零宽正文及表格行高未同步问题；最终双图、宽图、表格、原生图表和中英文文本可读，未见页脚碰撞。
- 导出失败通过显式无效后端测试非零与诚实记录，不冒充真实渲染。Microsoft PowerPoint 与 LibreOffice 后端未在本机执行，跨后端字体/视觉一致性仍未验证。

## v2 定向修复的本地复验（2026-12-30）

以下仅是本次实际执行的合成回归结果，证据在 `../work/`：

- 重新执行完整 `work/test_skill.py`，进程退出 0；既有场景与 7 项 v2 断言组均通过。汇总见 `../work/test-results.json`。
- 对缺少 `rPr` 的源 runs，回读确认迁移后的 run/field 均有显式 `rPr` 与主题字体引用，标题和页码声明字号已写入；溢出审计记录逐 run 的有效字号来源。
- 将图表工作簿源关系改为非连续 `rId9` 后，输出图表 XML 引用与输出 `.rels` 的新 ID 一致，工作簿存在；另注入 `rId404` 后独立审计报 `XML_RELATIONSHIP_REFERENCE_BROKEN`。证据见 `../work/synthetic/chart-nonseq-output/` 与 `../work/synthetic/chart-badref-work/reread-audit.json`。
- create 模式表格记录预期单元格矩阵和哈希；篡改首格后 verify 返回非零并报 `TABLE_CELL_TEXT_CHANGED`。证据见 `../work/synthetic/table-tampered-work/reread-audit.json`。
- 预置旧 `work/render/presentation.pdf` 后调用退出 0 的 no-op 假渲染器，结果为 `render FAIL`、进程非零且未复制旧 PDF。证据见 `../work/synthetic/stale-render-output/result.json`。
- source-content、论文 PDF、create 图片均进入输入清单和 `result.sources` 并带 SHA-256/安全标识；修改 source-content 后重新 plan 的哈希发生变化的断言通过。证据见 `../work/synthetic/create-valid-work/input-manifest.json` 与 `../work/synthetic/create-changed-work/input-manifest.json`。
- 本次自动检测到 WPS Office 的 PowerPoint.Application COM，正常 9 页合成册真实导出为 9 页 PDF 和 9 张 1440×810、非空白 PNG，自动渲染检查 PASS；详见 `../work/synthetic/normal-output/render-report.json`。本次未另做人工逐页视觉验收。
- `versions/v1_candidate_20261230` 的 13 个文件在修复前后逐文件 SHA-256/字节数比较为 0 差异；证据见 `../work/v1-before-v2-hashes.json`、`../work/v1-after-v2-hashes.json`。

未运行 Microsoft PowerPoint 或 LibreOffice 后端，未验证所有模板/字体组合，也未进行官方案例、隐藏案例或公平对照测试。

没有加载基础 Agent 做公平对照，也没有运行组织方固定案例；质量增益和跨环境视觉一致性需由实际环境验证。
