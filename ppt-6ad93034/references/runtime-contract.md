# 运行契约、结果状态与故障处理

## 文件边界

运行时中间文件写 `/app/work`，最终结果写 `/app/output`。脚本只读取当前 input root 下的 `case.json`、`material.json`、`artifacts/slide-workorder.json` 及它们实际引用的论文/PPTX，不读取未来 requests，不自动安装依赖。

两个运行目录必须为新目录或空目录。除 `finish` 对本次 `prepare` 的 `plan.json`/`result.json` 做原子更新外，任何既有文件都会导致非零退出。失败后使用新目录重跑，不覆盖旧版本。

## result.json

公开最小字段：

- `case_id`：保留 JSON 原值，不转字符串或重编号；
- `status`：`complete` / `partial` / `failed`（`prepare` 的致命输入失败可能只有非零进程；`finish` 失败会把 early result 原子更新为 `failed` 并记录异常）；
- `editable_source`：真实 `presentation.pptx`，未生成时为 `null`；
- `export_artifact`：页数匹配的真实 `presentation.pdf`，否则 `null`；
- `content_map`：从成品回读的逐页标题、最终正文 claim、可见文本、备注、证据、数字+单位、时间、图表与版式；
- `compliance_checks`：页数、正数及总时长一致性、备注、证据关联来源数字、逐页证据、图表、主题、溢出风险、Open XML 和编辑保留检查；
- `exceptions`：结构化限制与错误，不用文字掩盖缺失。

实际 `output_contract` 的其他字段会动态加入。已知精确别名（如 `deck`、`slide_notes`、`verify_report`）按相同语义填充；未知字段保留 `null` 并产生 `contract_field_unmapped`，不以模糊字符串猜值。`output_contract_declaration` 保存当案声明，`output_contract_missing` 列出真正缺键。

## 状态判定

`complete` 要求可打开 PPTX、页数满足、每个交付页有已验证证据、证据关联来源中的数字+兼容单位回查通过、每个 `time_seconds` 为有限正数且总和等于原始请求、图表为真实资产或源数据原生对象、编辑保留通过、契约无未解决字段、真实 PDF 与逐页 PNG 均生成。编辑的 source-only 证据明确回查起始稿，不作为论文支持。渲染成功也只写 `RENDERED_NOT_HUMAN_CERTIFIED`，不等同人工视觉验收。

以下情况为 `partial`：缺图、文本源无法裁图、模板/槽位问题、数字/单位或证据不符、缺失/空/畸形/未核验证据、替换未绑定自身引文、非法时间或总时长不一致、未执行编辑、未改页/主题变化、导出不可用或失败、PDF/PPTX 页数不匹配、未知契约字段。科学文本证据在任何变更前验证，失败操作不改变原文字。`--no-render` 明确产生 `render_skipped`，不会伪装成完成。

致命输入错误、缺失起始稿、起始稿哈希变化、输出冲突和无法建稿返回非零。正常生成但科学/导出检查未满足时返回零并交付 `partial`，供 Agent 根据结构化记录修正；独立 `verify` 发现 error 返回 1。

## 渲染

自动检测优先使用 `soffice`/`libreoffice` 和独立用户配置执行 PDF 转换；找不到时，Windows 检测已注册的 `PowerPoint.Application` COM。`--renderer powerpoint|com|wps` 可显式选择 COM，后者通过只读、无窗口 Open 与 SaveAs PDF 真实导出，并释放 presentation/application COM 资源。WPS 兼容实现按 `WPS Office` 记录，不冒充 Microsoft PowerPoint。只有进程成功、PDF 实际可读、PDF/PPTX 页数相等时才复制为 `presentation.pdf`；再从最终 PDF 逐页生成 PNG，检查每张文件存在、非空且像素非空白。任何一步失败都产生结构化异常、`export_artifact=null`，不能为 `complete`。转换失败保留返回码和日志，不拿源论文 PDF、查看器截图或旧预览冒充幻灯片导出。

## 已知检查边界

数字检查是证据关联页/起始稿页上的数值+单位词法回查；带单位输出不能用同数值的其他单位替代，无单位原生 chart/table 单元格可链接到同页带单位值。单位别名兼容不做数值换算，也不证明测量对象或科学解释正确。替换—引文绑定要求新替换文本出现在本操作引文中，仍不替代 Agent 对证据充分性和叙事质量的判断；溢出是保守几何估计，不等于视觉验收。复杂 SmartArt、动画和第三方 OLE 的局部编辑不在首版保证范围内。
