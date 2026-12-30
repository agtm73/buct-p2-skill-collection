# 输入与结果契约

## 文件发现

默认从 `--input`（运行时为 `/input`）读取：

```text
case.json
material.json                 # 若当案提供
artifacts/slide-workorder.json
starting-deck.pptx            # adapt/edit/migrate 必需
target-template.pptx
```

可用 `--case/--template/--starting-deck` 显式覆盖路径。case/material 中的 `target_template`、`starting_deck` 等相对路径相对 input 解析。`slide_workorder` 可指向其他当案工单。缺 case_id、模板、必要源稿或无 layout 均为结构化错误。

## 约束优先级

`slide-workorder.json` 优先于 `case.json`，支持递归字段发现：

- `mode`: `adapt/edit/migrate/...` 或 `create`。
- `slide_count`: 整数表示固定页数；对象可含 `exact/min/max`。
- `exact_slides/min_slides/max_slides`：显式页数约束。
- `audience/duration_minutes/language`：写入计划与逐页备注，不能用默认值覆盖当案。
- `source_preservation`: `full` 默认；`selective/allow_drop` 才允许为页数限制选择页面，且仍记录 dropped pages。

`layout_overrides` 以源稿页号为键、目标 layout 名称为值，例如：

```json
{"layout_overrides": {"1": "Title Slide", "4": "Results Two Content"}}
```

名称精确匹配（不区分大小写）；找不到时记录 `LAYOUT_NOT_FOUND` 并按占位符评分回退。遍历所有 slideMaster 的 layout，而不是只取第一母版。

## create 模式页面行

工单的 `slides`（或 `pages`）数组支持：

```json
{
  "title": "页面标题",
  "content": "正文或段落",
  "bullets": ["无 content 时可组成正文"],
  "layout": "Title and Content",
  "images": [{"path": "artifacts/figure.png", "caption": "Figure 1 ..."}],
  "table": [["列 A", "列 B"], ["1", "2"]],
  "evidence": ["material.json#section-2"],
  "notes": "讲稿与过渡"
}
```

图片路径必须指向真实可读取文件；失败不会变成占位框。表格由原生 table 生成。若工单无 slides，则依次检查 material.slides、material.content/text/body/source_text，或 material.content_path/source_content/text_path 指向的 UTF-8 Markdown/TXT；Markdown 标题形成页级草稿。科学内容仍需 Agent 对照实际材料审查。

## content-plan 的可编辑边界

迁移模式允许修改：`notes`、`evidence`、`layout_name`。禁止修改源页号、标题、正文 chunk、对象映射、页序和约束；run 会从实际 starting deck 重算不可变字段，差异返回 `PLAN_SOURCE_INTEGRITY`。create 模式内容可编辑，但 Agent 对科学忠实性负责。

## result.json 对齐

先按实际 `output_contract` 的原始键名创建字段，再补充标准字段。常见字段值：

- `case_id`：严格等于实际 case 值。
- `editable_source/presentation/deck/pptx`：`presentation.pptx`。
- `export_artifact`：含真实 pdf/png 相对路径的对象；未导出为 null/空列表。
- `content_map/evidence_map`：`evidence-map.json`。
- `compliance_checks/audit`：`audit.json`。
- `exceptions/errors/uncertainty/changes/render/sources`：由实际成品与日志填写。

无法知道语义的 organizer 扩展键保留为 `null`，键名列入 `output_contract_unresolved`，原字段描述保存在 `output_contract_spec`。`output_contract_complete` 仅表示字段和 case_id 保留完整，不表示未知语义已被猜测或科学验收通过。

所有输出清单使用相对输出目录路径，避免把个人绝对路径写入结果。
