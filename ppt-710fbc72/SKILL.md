---
name: academic-ppt-template-adapter
description: 将论文/研究材料或既有源稿真实迁入指定 PPTX 模板，继承母版、版式、占位符和主题字体/颜色，统一全册格式并等比适配图表，输出可编辑 PPTX、真实 PDF/PNG（有渲染器时）、逐页证据和 Open XML 审计；用于源稿迁移、模板换装、批量一致性和导出核验，不用于从零科研绘图、单纯写作润色或整页栅格化冒充可编辑。
---

# 学术 PPT 模板与格式适配

## 触发边界

适用于“论文 + 指定 PPTX 模板”“把 starting deck 迁到 target template”“保留母版/版式/占位符”“统一主题字体和主题色”“检查全册一致性”“多图/宽图等比适配”“导出真实 PDF/PNG 并逐页核对”。

不适用于从零设计科研图、只润色论文文字、没有指定模板的纯视觉美化，也不得把每页变成一张截图后宣称可编辑。没有真实图/表时保留缺失异常和来源定位，**不要画占位图框充数**。

## 必读输入与不可覆盖规则

运行时先读实际 `/input/case.json`、当案 `task.md`、`material.json`、`artifacts/slide-workorder.json` 和 `environment/resources.yaml`（存在时）。路径由当案内容解析，不能从文件名猜论文结论。必需文件：

- `target-template.pptx`：输出包基底，必须有真实 slideLayout。
- `starting-deck.pptx`：`adapt/edit/migrate` 模式必需；`create` 模式从当案工单/材料组织页面。
- 实际 `output_contract`：逐字段保留，`case_id` 原样返回；未知扩展字段置 `null` 并列入 `output_contract_unresolved`，不猜义、不删除。

工单约束优先于 case 的同名约束。模式、固定/上下限页数、受众、时长、语言和来源保留规则进入 `content-plan.json`。全来源保留与页数上限冲突时显式报错，不静默删页。

所有中间文件写 `/app/work`，最终文件写 `/app/output`。输出目录非空时返回 5，既有文件一字节不改；另选新目录重跑。输入永不覆盖。不自动安装依赖，不联网。

## 调用

在 Skill 目录执行（Python 环境已满足 `requirements.txt`）：

```bash
# 1. 读取实际输入，形成可审查计划；此阶段不写最终输出
python scripts/adapt.py plan --input /input --work /app/work --output /app/output

# 2. 全册构建、独立 OOXML 回读、真实导出（可用时）和 result.json
python scripts/adapt.py run --input /input --work /app/work --output /app/output

# 3. 独立复验成品；不写/覆盖 output，只写 work/reread-audit.json
python scripts/adapt.py verify --input /input --work /app/work --output /app/output
```

`--renderer /path/to/soffice` 可指定 soffice 兼容渲染器；Windows 上 `--renderer powerpoint` 可显式使用已注册的 PowerPoint.Application COM（包括兼容 WPS），未指定时会自动检测。`--no-render` 只用于明确要求的跳过，结果永远为 `SKIP` 而非通过。若使用编辑后的计划，传 `--plan /app/work/content-plan.json`；迁移模式只能改 `notes/evidence/layout_name`，源文本、页序、页数约束和对象映射有防篡改复算。`create` 模式可编辑页面内容，但每项科学主张仍须来自实际材料。

## 全册处理顺序

1. **计划先行**：从封面到结论逐页建立 `source_slide → output_slide` 映射；长正文优先按原段落/句子分页，保留所有字符，不用过小字号硬塞。
2. **真实继承**：以目标 PPTX 为包基底，遍历所有 master 的 layout；标题/正文优先写目标占位符。工单 `layout_overrides` 可指定源页对应版式。缺占位符时记录偏差并用可编辑文本框回退，不能换用默认模板。
3. **对象迁移**：保留文本、原生形状、表格、图表、嵌入工作簿和图片；跨包复制内部关系与资源。源页脚/旧页码由全册统一页脚和原生 slide-number 字段替代，完整来源锚点写入备注和 evidence map。
4. **版面适配**：图片、图表和成组对象统一等比 contain；多图网格布局，首个宽图独占整行。不新增裁切；源已有裁切及几何变化逐对象记录。正文 18pt，标题按长度 28/26/24/22pt，正文不得靠降到 14pt 以下来解决溢出。
5. **独立回读**：直接用 zipfile + lxml 解包，而非用生成内存自证。逐页解析 slide→layout→master→theme、占位符、备注、页脚页码、资源关系、对象可编辑性、标题位置、字号、字体、主题对比度、溢出风险、图片比例和图号/来源映射。
6. **真实导出**：检测 soffice/LibreOffice 或 Windows PowerPoint.Application COM（可为 WPS）后才执行转换；COM 以只读、无窗口方式打开 PPTX，PDF 与逐页 PNG 必须真实存在，页数相等、尺寸一致且 PNG 非空白，才写 `render.status=PASS`。不可用时 `SKIP`，导出命令失败时 `FAIL` 并非零退出。页数/非空白检查不等于科学内容或逐像素人工验收。

## 输出

| 文件 | 内容 |
|---|---|
| `presentation.pptx` | 原生可编辑全册，真实目标模板继承链和逐页备注 |
| `presentation.pdf`、`previews/slide-*.png` | 仅真实导出成功才存在 |
| `evidence-map.json` | 页级来源、图号、源/目标 shape id、文本哈希、图片几何和裁切记录 |
| `audit.json` | 独立 Open XML 全册审计；结构结论与渲染结论分离 |
| `render-report.json` | PASS/FAIL/SKIP、真实后端、页数和 PNG 检查范围 |
| `change-log.json`、`deviations.json` | 逐页变更、压缩/分页建议、异常和不确定性 |
| `version-manifest.json` | 管线/输入/输出 SHA-256 与不可变输入回退依据 |
| `result.json` | 原样 case_id、实际 output_contract 全字段、状态、来源、异常、渲染及不确定性 |

`complete` 仅用于无结构错误且真实渲染通过；可编辑部分结果但渲染不可用为 `partial`；未形成可用结果为 `failed`。警告不隐藏，错误返回 2。先有早期 `result.json`，再增量保存成品与审计。

## 最小示例与深入规则

`examples/` 是明确标注的合成文本输入，不含正式案例、模板二进制或预制答案。准备目标模板后按 `examples/README.md` 运行。输入字段见 `references/input-contract.md`，审计/异常语义见 `references/layout-and-audit.md`。

最终人工责任：核对科学主张、数值、图号和引用；若真实渲染可用，逐页查看 PNG 的字体替换、文本裁切、图例和对比度。技术检查不能证明科学质量，本地合成测试不能声称官方或隐藏案例通过。
