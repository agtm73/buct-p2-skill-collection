# paper-to-academic-slides

把论文转成**可编辑、带页级证据和真实讲稿备注的学术汇报 PPT**。本目录是 `ppt-c7b80f0d` 的保守改进版：保留公开 repo 的工作流，只合入本地合成测试支持的修复，不采用 installed 版的高风险模糊契约路由或全自动叙事捷径。

## 方法

1. **一页一主张**：`plan.json` 是叙事决策与机械装配之间的唯一接口；标题、claim、bullets 和页序由 Agent 按原文改写。
2. **页级证据**：每页保留原文页码、章节、引文及图表号；图表页默认是来源指路框，不冒充实验图。
3. **讲稿不念页面**：备注写过渡、强调点和追问预案；`result` 会从成品 PPT 回读 `slide_notes`。
4. **数字回查**：`verify` 将页面数字与抽取原文对照；查不到的数记为 `number_unverified`。
5. **真实可编辑与预览**：`build` 生成可重新打开的 PPTX；`verify` 调用 LibreOffice（若存在）渲染，`preview` 只复制已确认转换成功且真实存在的 PDF/PNG。
6. **契约不猜义**：保留 `output_contract_missing`。非标准字段必须由 Agent 按实际语义补齐，不能因字段名含 `slide` 就把 deck 路径塞进去。

## 文件

```text
SKILL.md                        触发条件、900 秒预算工作流、失败处理
scripts/p2s.py                  extract / plan / build / verify / preview / result / all
references/plan-schema.md       plan.json 字段与改写规范
references/result-contract.md   result.json 与 output_contract 对齐规则
examples/plan.example.json      明确标注的最小结构示例
examples/result.example.json    明确标注的结果结构示例
SUBMISSION.md                   好任务 / 好作品 / 好效果
GITHUB_URL.txt                  公开作品位置（不代表已推送或已提交平台）
```

## 依赖

- Python 3.10+；`python-pptx` 用于生成、回读和检查 PPTX。
- PDF 文本抽取优先使用 `pdftotext`，回退到 `pypdf`；也可输入带 `===== PAGE N =====` 分隔的 UTF-8 文本。
- LibreOffice (`soffice`) 用于真实 PDF 渲染，`pdftoppm` 可选用于 PNG。缺失时如实记录，不伪造预览。
- 合成测试夹具使用 PyMuPDF 生成；它不是 Skill 正式管线的额外运行依赖。

## 调用

```bash
python3 scripts/p2s.py all \
  --pdf /input/paper.pdf --work /app/work --out /app/output \
  --max-slides 10 --lang zh

# Agent 阅读并改写 /app/work/plan.json 后，只重建一次：
python3 scripts/p2s.py build \
  --plan /app/work/plan.json --work /app/work --out /app/output/slides.pptx
python3 scripts/p2s.py verify \
  --deck /app/output/slides.pptx --work /app/work \
  --source /app/work/pages.json --out /app/work/verify.json
python3 scripts/p2s.py preview \
  --work /app/work --out /app/output --verify /app/work/verify.json
python3 scripts/p2s.py result \
  --case /input/case.json --deck /app/output/slides.pptx \
  --pdf /input/paper.pdf --verify /app/work/verify.json \
  --out /app/output/result.json --status complete
```

若给了模板，在 `all` 和 `build` 中加 `--template /input/template.pptx`。`status` 必须按实际完整性填写；渲染不可用、证据不全或契约缺字段时不能用文字掩盖。

主要产物：

- `/app/output/slides.pptx`：逐页可编辑，含讲稿备注；
- `/app/output/slides.evidence.json`：页级证据映射；
- `/app/output/previews/`：真实渲染 PDF/PNG，或为空并记录原因；
- `/app/output/result.json`：`case_id`、状态、来源、不确定性、变更、讲稿回读、预览列表及契约缺口；
- `/app/work/{pages,plan,verify,previews}.json`：复核记录。

## 本地验证范围

在明确标注的 4 页合成 PDF 和三页最小 plan 上，候选版通过 20 项软件断言，包括：PDF 抽取、标题作者行过滤、显式图注优先于 `Figure 1 shows…` 正文引用、PPTX 重开与文本可编辑、讲稿非页面复制、页级证据、42% 正例数字回查、99% 与单位数字 7% 两个负例拦截、真实备注回读、空预览字段、契约缺字段审计及预览复制机制。预览复制测试使用现有合成 PDF 检查文件搬运，**不是 PPT 渲染预览**。

本机没有 LibreOffice，因此没有声称完成真实幻灯片渲染或逐页目视检查。以上仅为本地合成回归结果，不是官方案例、基础 Agent 对照或平台分数。完整数据和限制见任务目录 `work/IMPLEMENTATION.md`（该测试记录不进入文本提交包）。

## 已知边界

- 草稿标题仍可能是章节名，Agent 必须按论文贡献重写，不能直接把草稿当终稿。
- 数字检查是字符串级回查，不等于单位、语义或科学结论核验；单位与上下文仍需人工/Agent 对原文确认。
- 图框不是原图；需要展示原始图表时须使用案例真实提供的图像并标明出处。
- 模板版式、字体替换和换机渲染仍依赖目标环境；本机未验证的部分必须写入不确定性。
- 900 秒预算下优先尽早保存可打开的 PPTX、证据映射和诚实的 partial 结果，再集中改写一次 plan，避免反复渲染。
