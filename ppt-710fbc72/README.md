# Academic PPT Template Adapter

独立文本 Skill：把实际研究材料或既有演示稿迁入指定 PPTX 模板，并保留可编辑对象、证据链、版本哈希和诚实渲染状态。

## 文件

- `SKILL.md`：Agent 触发与执行指令，仅 name/description frontmatter。
- `scripts/adapt.py`：`plan/run/verify` 确定性管线。
- `requirements.txt`：依赖声明；脚本不自动安装。
- `references/`：输入契约、布局算法、审计与异常语义。
- `examples/`：合成文本最小示例，无二进制模板、无正式答案。
- `SUBMISSION.md`、`GITHUB_URL.txt`：作品说明与指定仓库路径。

## 环境与路径

Python 3.10+；依赖见 requirements。系统可选 LibreOffice/soffice，或 Windows 已注册的 PowerPoint.Application COM（Microsoft PowerPoint 或兼容 WPS）用于真实 PDF 导出；COM 通过本机 PowerShell 调用，无需 pywin32。PyMuPDF 或 Poppler `pdftoppm` 用于逐页 PNG。无 Office 渲染器时仍保存 PPTX 和结构审计，但 `render.status=SKIP`，不会生成假预览。

所有资源路径相对于 Skill 或当案输入解析。运行时标准目录为 `/input`、`/app/work`、`/app/output`；本地可全部替换。个人机器路径不写入 Skill。

## 一次完整运行

```bash
python scripts/adapt.py plan \
  --input /input --work /app/work --output /app/output

python scripts/adapt.py run \
  --input /input --work /app/work --output /app/output

python scripts/adapt.py verify \
  --input /input --work /app/work --output /app/output
```

如需 Agent 审查后重建：

```bash
python scripts/adapt.py run \
  --input /input --work /app/work --output /app/output \
  --plan /app/work/reviewed-plan.json
```

注意：`run` 会再把所执行计划写为 `/app/work/content-plan.json`，所以人工审查版应另存。迁移模式的中间计划不是任意改写接口：只允许 `notes/evidence/layout_name`，源文字与页级映射由实际 starting deck 重新计算并比对。

## 输出目录安全与复跑

- 输出目录不存在或为空才接受；非空返回 5，并在 work 保存 `result.failure.json`。
- 同一 run 内从早期 running result 增量写入自己的输出；崩溃也保留诚实状态。
- 重跑请使用新输出目录。`version-manifest.json` 固定输入/代码/输出哈希；PPTX ZIP 时间戳归一化，同输入可字节复现。
- 回退依据是未修改的 starting deck/template 及其 SHA-256；不通过覆盖旧输出实现回退。

## 状态与退出码

| 状态/退出码 | 含义 |
|---|---|
| 0 | 管线完成；可能是 `complete`，也可能是带警告或真实渲染 SKIP 的 `partial` |
| 2 | 输入、来源保留、对象资源、结构审计或导出错误；尽早保存 result，非零 |
| 5 | 输出目录非空；既有输出不变 |
| `render PASS` | 真实 PDF/PNG 均生成，页数匹配、PNG 尺寸一致且非空白 |
| `render SKIP` | 无可用 Office 后端或明确 `--no-render`，不是通过 |
| `render FAIL` | 已尝试真实导出但失败，非零并保留可编辑部分结果 |

结构审计通过不证明渲染，渲染页数通过也不证明科学结论正确。

## 维护与限制

- 版式选择是基于实际占位符和名称的确定性启发式；特殊模板应由工单提供 `layout_overrides`。
- 文本溢出是几何估算，真实渲染后仍需逐页人工看图；不会通过无限缩字消除警告。
- 外部 OLE/链接图片标为外部资源风险；失效内部媒体/图表关系为错误。
- 主题字体缺失记录 warning 和回退建议，不私改目标主题；渲染字体保真需实际环境确认。
- 主题色对比检查是颜色对筛查，不代替每个 run 的视觉检查。
- 从 PDF 组织全新科研叙事时，Agent 必须先用实际 PDF 工具提取内容并核对来源；本管线不编造论文数据。
