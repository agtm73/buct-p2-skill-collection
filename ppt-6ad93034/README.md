# Evidence-bound Academic Slides

`ppt-6ad93034` 的独立文本 Skill 工作副本。它将实际论文组织成带页级证据、时间分配和讲稿备注的可编辑学术 PPTX，并在真实起始稿上执行局部编辑、逐页 diff 和逐字节回退。与只画“Figure N 图框”的做法不同，本版图表页必须嵌入真实 PDF 区域/源图，或根据明确源数据生成原生可编辑 chart/table；缺图时只保留诚实降级的文字证据页。

## 文件

```text
SKILL.md                         触发、工作流、硬约束与交付规则
scripts/academic_slides.py       prepare / finish / run / verify / rollback
references/plan-schema.md        plan、源数据重绘与局部编辑操作
references/runtime-contract.md   输出契约、状态和失败语义
examples/                        最小合成文本输入与说明（无二进制）
requirements.txt                 显式依赖，不自动安装
SUBMISSION.md                    好任务 / 好作品 / 好效果
GITHUB_URL.txt                   作品位置（不表示已发布或已提交）
```

## 环境与依赖

- Python 3.10+；`python-pptx`、`PyMuPDF`、`Pillow` 的版本范围见 `requirements.txt`。
- PDF 文本优先由 PyMuPDF 提取；没有可用文本时可由环境已有 `pdftotext` 回退。扫描件先使用平台 OCR 生成带页分隔的 UTF-8 文本。
- 真实幻灯片导出优先使用已有 LibreOffice/`soffice`；没有它时，Windows 自动回退到已注册的 `PowerPoint.Application` COM。`--renderer` 接受 soffice 可执行文件或 `powerpoint|com|wps`。COM 只读无窗口打开并 SaveAs 为 PDF；若实际实现是 WPS，结果明确写 `PowerPoint.Application COM (WPS Office)`，不冒充 Microsoft PowerPoint。PDF 页数匹配后由 PyMuPDF 逐页生成 PNG，并检查每张 PNG 实际存在且非空白。脚本不安装软件；只有真实导出成功才算渲染通过，查看器或注册表名称本身不算证据。
- 所有资源由当前命令的 input root、work/out 或 Skill 相对路径解析；无个人机器绝对路径，无联网安装步骤。

## 一步运行

```bash
python scripts/academic_slides.py run \
  --input-root /input --work /app/work --out /app/output
```

运行目录必须为新目录或空目录。`prepare` 会先保存可编辑 plan、图表溯源和 honest early result，然后 `finish` 建稿、独立回读并在渲染器可用时导出。

## Agent 校正后完成（推荐）

```bash
python scripts/academic_slides.py prepare \
  --input-root /input --work /app/work --out /app/output

# 阅读 /app/work/source-text.txt 和 /app/work/plan.json
# 校正标题、唯一主张、页序、引文、讲稿和时间，不伪造证据/数字/图表。

python scripts/academic_slides.py finish \
  --input-root /input --work /app/work --out /app/output
```

输入必须是当前案例的：

```text
/input/case.json
/input/material.json
/input/artifacts/slide-workorder.json
实际论文 PDF 或文本
target-template.pptx（新建模板）
starting-deck.pptx（edit/adapt 必需）
```

页数、时长、受众、语言和 `source_preservation` 以工单为优先，其次读取案例。只解析当前文件明确引用的材料，不扫描未来 requests。

## 局部编辑与回退

`operations[]` 支持指定页的文本替换、标题、正文、备注和真实图插入；格式见 `references/plan-schema.md`。编辑直接打开实际起始稿，不重建未点名页面。full-source 科学文本操作会在任何文本变更前拒绝缺失、空、畸形、未回查或与新替换文本/数字单位不绑定的证据。每个交付页都必须有页级证据；仅保留起始稿内容的页面使用 `type=source_only` 回查原起始稿，不伪造论文页码。找不到文字、无槽位或未知操作会进入 `exceptions`，不能静默报成功。

```bash
python scripts/academic_slides.py rollback \
  --versions /app/output/versions --out /app/output/restored.pptx
```

`rollback.pptx` 保留原始起始稿的逐字节副本，回滚命令验证源哈希且拒绝覆盖已有目标。

## 独立复查

```bash
python scripts/academic_slides.py verify \
  --deck /app/output/presentation.pptx \
  --plan /app/work/plan.json --pages /app/work/pages.json \
  --template /input/target-template.pptx \
  --out /app/work/independent-verification.json
```

检查页数、备注、逐页证据、证据关联来源中的可见数字+兼容单位、图片媒体哈希、模板 master/layout/theme、几何溢出风险、Open XML 解析和关系目标。编辑稿的 `content_map.claim` 从最终 PPTX 正文回读，42%→55% 一类修改不会保留旧 claim；`time_seconds` 必须为正数且总和等于原始请求 `time_minutes`。独立检查发现 error 返回 1。数值/引文词法回查不等于科学语义审查，溢出估计不等于视觉验收。

## 输出

- `presentation.pptx`：真实可编辑演示稿；
- `plan.json`、`figure-provenance.json`：叙事和图表来源/裁切/变换/哈希；
- `verification.json`：从成品独立回读，而非从生成内存宣称通过；
- `change-log.json`：逐页 diff、操作原因和版本哈希；
- `result.json`：公开七字段及实际 `output_contract` 全部字段；
- 渲染成功时：`presentation.pdf` 和 `previews/slide-*.png`；否则为 `null`/空列表并记录原因。

`complete` 要求结构、科学来源与真实导出全部满足。渲染缺失或失败、缺图、数字/引文错误、未执行编辑、未改页破坏、契约未映射等均为 `partial`。

## 最小合成示例

`examples/` 含合成论文文本、创建/编辑工单、plan 和说明。示例中的 `42%`、`55%` 仅用于软件回归，不是化学研究结论。正式本地验证由任务 `work/test_skill.py` 在 `work/` 内程序生成合成 PDF、可识别模板和起始 PPTX；提交包不包含这些二进制。

## 本地合成验证

当前 focused v2 全量回归为 **122/122**，记录位于任务 `work/VALIDATION_V2.md`，机器记录位于 `work/v2_fixes_20261230_02/validation-results.json`。在既有科学、编辑、回退与故障注入断言上，新增证据变更前拒绝、替换自身引文绑定、数字+单位/关联页、编辑逐页证据与最终 claim 同步、source-only 类型和时间校正负例。实测自动检测到的实际后端为 **WPS Office**：新建 6 页、编辑 4 页均导出真实 PDF 和逐页非空白 PNG，编辑稿在其余条件满足时为 `complete`；故意保留的未知契约字段仍使新建稿为 `partial`。历史 WPS **87/87** 和更早 `work/run-05/` 的 **80/80** 记录分别保留于 `work/VALIDATION_WPS.md`、`work/VALIDATION.md`，未改写旧证据。本地合成验证不代表官方案例、隐藏案例、公平 A/B 或平台分数。

## 已知边界

- 首版自动草稿只提供候选主线，Agent 必须按原文校正标题和叙事，不能把草稿直接视为高质量终稿。
- 复杂 SmartArt、动画、第三方 OLE 的局部编辑不在保证范围内；不支持的操作会明确降级。
- PDF 区域裁切保留真实像素，但多栏论文的自动区域可能包含邻近正文；Agent 应根据页图检查并在不确定时降级。
- 数字检查保留数值+单位并限定到证据关联页/起始稿页，可拒绝以 55% 支撑 55 GPa；但只做词法和单位别名匹配，不自动换算，也不能独立证明测量对象、因果解释或科学语义。替换必须在自己的引文中出现，仍不证明该引文足以支撑整段叙事；讲稿与页面质量需 Agent 复核。
- 没有真实渲染器时不声称视觉验收通过。本地合成验证不代表官方案例、隐藏案例、公平 A/B 或平台分数。
