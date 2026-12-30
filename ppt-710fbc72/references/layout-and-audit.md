# 布局、审计与异常语义

## 模板与对象迁移

1. `python-pptx` 打开目标模板并遍历每个 master/layout；模板原有示例页从 presentation slide list 移除，layout/master/theme 保留。
2. 每页新增到选中的真实 layout。标题与主正文优先复制到目标 placeholder 的 txBody；单正文页保留目标槽位，图文混合页按规则使用完整版心并物化完整 xfrm，避免继承槽位局部赋值产生零宽。每个 run/field 均物化 `rPr`，段落物化 `defRPr`，声明字号和 `+mj/+mn` 主题字体引用实际写入 XML，不硬编码个人字体。
3. 先独立扫描源包内部关系，防止 python-pptx 静默丢弃缺失目标；图表工作簿缺失记 `CHART_SOURCE_INVALID`。非主正文对象按源 z-order 复制，图片、图表、OLE 等内部 relationship 及其递归资源分配新 partname；克隆 part XML 内所有 relationship namespace 属性按新返回 ID 重映射，避免沿用源 `rId9` 等局部 ID。
4. 源 footer/date/slide-number placeholder 不复制，统一生成可编辑来源页脚和原生 `a:fld type="slidenum"`；完整来源不被 100 字符页脚截断，始终保留在备注和 evidence map。
5. 表格绝不因含单元格文字而转为主正文；图表也绝不扁平化成图片。整页栅格化不是迁移方案。

## 长文本与几何

- 主正文超过约 520 字符或 7 段时按原段落/句子边界拆 chunk；续页复制标题并加“续”，字符不省略。
- 若页数约束不允许完整保留，记录 `SLIDE_LIMIT_CONTENT_DROP` 错误；只有明确 selective 规则才降为 warning。
- 标题字号规则为 28/26/24/22pt，正文 18pt，页脚 9pt；溢出时建议分页、改槽位或人工压缩，不继续缩字。
- 多图采用 2/3 列网格。首个宽高比大于 2 的图独占整行。每个对象用同一比例缩放至单元格 contain，居中空出余白；不增加裁切。
- `evidence-map.json` 记录源/目标 geometry、源 srcRect、`new_crop` 和 aspect-ratio 检查。

## 独立 Open XML 回读

`verify` 与 run 内 audit 都直接解压最终 PPTX：

1. 从 `ppt/presentation.xml` 和 rels 取得真实页序，而非假设 slideN 文件名连续。
2. 每页沿 slideLayout→slideMaster→theme 读取目标；记录 layout 名、主题 fontScheme/clrScheme 和 placeholder 继承几何。
3. 检查 ZIP CRC、所有内部 relationship target、content types、媒体、chart 与嵌入资源；逐 XML 校验 `r:id`/`r:embed` 等 relationship namespace 属性必须解析到本 part 的有效关系。
4. 回读 notesSlide、原生页码字段、页脚、文本、table/chart/picture/group 数量；将输出 shape id 与 evidence map 对照，逐对象核对文本哈希对应的实际文字。create 模式原生表格另从 workorder-backed plan 重算单元格矩阵与 SHA-256，逐格检测改动并报 `TABLE_CELL_TEXT_CHANGED`。
5. 审计标题坐标、页边/越界、零宽/零高文本、页脚碰撞、逐 run 的 rPr→段落 defRPr→shape/layout/master 列表样式有效字号、文字估算溢出、表格 frame 与行高一致性、字体缺失、主题颜色对对比度、图片比例与整页栅格风险。只有最终无显式层级时使用 OOXML 默认 18pt，不把未写入的声明字号当成有效字号。

局限必须保留：继承几何可能来自 layout/master；文字换行是保守估计；主题色对筛查不是每 run 的实际色彩解析；技术对象计数不证明图表科学含义正确。

## 输入来源清单

`input-manifest.json` 与最终 `result.sources.files` 除 case/template/deck/material/workorder 外，还收录实际存在且被引用的 source-content、论文 PDF 和 create 模式图片，记录角色、引用字段、字节数和 SHA-256。输入目录内使用安全相对路径；目录外文件使用哈希前缀与文件名组成的 source identifier，不写绝对路径。

## 渲染判定

- `SKIP`：无 soffice/LibreOffice 且无已注册 PowerPoint-compatible COM，或用户明确 `--no-render`。没有 PDF/PNG，render_passed=false。
- `PASS`：真实 soffice 或 PowerPoint.Application COM（可为 WPS）转换出非空 PDF；调用前仅删除 `work/render/<deck-stem>.pdf` 这一精确旧目标，并要求当前调用产生新鲜文件，防止 no-op 渲染器利用旧 PDF；PyMuPDF 或 pdftoppm 真实生成每页 PNG；PDF 页数=PPTX 页数=PNG 数，PNG 尺寸一致、可解码且灰度标准差显示非空白。
- `FAIL`：已尝试但转换/PNG/页数/非空白检查失败。保留 PPTX、PDF（若真实存在）、日志与 result，返回非零。

PASS 的检查范围是导出存在性、页数和基本栅格健康，不声称 PPTX 与 PDF 逐像素一致，也不替代人工查看字体替换、图例、文本裁切和科学内容。

## 主要异常

| code | 默认级别/行为 |
|---|---|
| CASE_NOT_FOUND / CASE_ID_REQUIRED | error，早期失败，非零 |
| TEMPLATE_NOT_FOUND / TEMPLATE_HAS_NO_LAYOUT | error，禁止换默认模板，非零 |
| STARTING_DECK_REQUIRED | error，非零 |
| LAYOUT_NOT_FOUND / TITLE/BODY_PLACEHOLDER_MISSING | warning，记录真实回退 |
| FONT_MISSING | warning，建议安装或批准主题级替代，不伪造保真 |
| INVALID_FIGURE_SOURCE / CHART_SOURCE_INVALID / OBJECT_COPY_FAILED | error，保存其他可编辑页，非零 |
| BROKEN_INTERNAL_RELATIONSHIP / XML_RELATIONSHIP_REFERENCE_BROKEN / EXTERNAL_RESOURCE | 内部关系或 XML 引用 error；外部资源 warning |
| TABLE_CELL_TEXT_CHANGED / EVIDENCE_TABLE_HASH_MISMATCH | error，生成表格单元格或证据哈希与工单不一致 |
| TEXT_OVERFLOW_RISK / FONT_SIZE_BELOW_ACCESSIBLE_MINIMUM | warning，给分页/槽位/压缩建议 |
| SLIDE_LIMIT_CONTENT_DROP / SLIDE_COUNT_MISMATCH | 全来源保留时 error，非零 |
| PLAN_SOURCE_INTEGRITY | error，在构建前阻止静默源文本修改 |
| RENDER_EXPORT_FAILED | error，非零 |
| OUTPUT_NOT_EMPTY | 返回 5，既有输出不变，失败记录写 work |

错误与警告都进入 result.exceptions；uncertainty 额外包含真实渲染未完成原因。状态与结构/渲染布尔值分别保存，避免静态结构检查冒充渲染。
