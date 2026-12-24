# 好任务

本 Skill 面向已有约定双面板 XRD 图稿包、但标注或排版可能发生错位的情况。输入是 `figure.svg`、`figure.png` 和作图依据 `data.json`；期望产出是保留原始实验曲线与画布的可修复 SVG、由该 SVG 重新渲染的 PNG，以及逐项可追溯的 `issues.json`。

值得自动化的是重复且容易漏项的核对：样品名、峰位一位小数、PDF 卡片、横轴刻度、同一样品跨面板颜色和 dpi。它不处理未知模板、物相识别、晶体结构分析、原始数据重建或没有证据的美化。

# 好作品

根目录 `SKILL.md` 给出执行规则，静态入口 `fix_figure.py` 实现全部处理。程序用 `xml.etree.ElementTree` 解析和修改 XML，以 `curve-ai` 为同系列颜色锚点，以 `data.json` 数组顺序建立样品索引；写出前后核对所有 id。文字替换不增删 `text`/`tspan` 元素，曲线 `d` 与坐标不会被重采样。样品名、图例和卡片名按 `data.json` 逐字核对，化学式计量数下标只作用于由真实元素符号加数字组成的片段，PDF 编号保持基线；`panel-a`/`panel-b` 分别必须是 `(a)`/`(b)`。字号按 SVG 级联读取（文字自身内联 style、`font-size` 属性、逐级祖先 `<g>` 的继承、`font` 简写），超范围的节点改为 7 pt。版面检查按 Arial 字宽、`text-anchor` 和旋转变换估计文字包围盒：`rotate(a cx cy)` 按给定圆心、`rotate(a)` 按 SVG 原点计算真实位置，带 `x`/`dx`/`dy` 的 `tspan` 逐段推进笔位置并取各段包围盒的并集，`text-anchor` 作用于整个文字块；只移动峰标签、样品名和卡片名这类位置不与数据绑定的文字，位移写入 `x`/`y` 前按旋转角逆变换，使渲染后的包围盒按预期方向移动。

PNG 优先使用输入包参考转换器，失败时以 PyMuPDF 渲染最终 SVG，再由 Pillow 验证尺寸并写入 dpi。问题清单来自实际比较和实际修改； clean 输入输出空数组。调用方式：

```bash
python -X utf8 fix_figure.py <图稿包目录> <输出目录>
```

# 好效果

最终脚本生成的公开示例 SVG 已随包放在 `example/figure.svg`。已用官方公开 `示例图稿包/` 做端到端与独立契约回归，第四轮输出在 `work/public_v4_out/`，检查脚本为 `work/test_public_case.py`。公开案例实际检出并修复 8 个元素：`plabel-3-2` 的 52.0→51.0、`card-3` 化学式下标、3 个图例文字颜色、`panel-a`/`panel-b` 的 10 pt 字号，以及输入 PNG 的 150 dpi；正确刻度 29、30、31、32 保持不改。

- 独立程序从 `data.json` 和源 SVG `clipPath` 重算 6 条曲线的全部横坐标、纵坐标仿射关系及 24 根卡片竖线位置；输出点数和几何均一致，所有 id、文字元素数量和画布不变。
- 输出 `issues.json` 恰好为上述 8 项，每项只有 `element/problem/fix`，没有 `figure_1` 误报。最终 PNG 为 980×1524、300 dpi；用 PyMuPDF 独立重渲染最终 SVG 后逐像素一致。
- 自建合成回归仍全部通过：干净单栏 0 问题，双栏 2020 px/300 dpi，人工损坏案例恰好检出预期 9 个元素；定向测试覆盖 PDF 下标、Matplotlib 字号、颜色锚点和失败导出器。
- 第四轮 `work/test_hidden_variants.py` 的 12 个变体全部通过，覆盖三样品、非端点刻度、部分错误图例、小数化学式、CSS/属性优先级、下标字号、命名空间、物理单位、缺失/损坏 PNG、非零参考导出器和异常 JSON。备份 `versions/v3/fix_figure.py` 在其中 10 个案例上可复现失败；缺失/损坏 PNG 加失败导出器这一组旧版已通过。
- 第五轮补齐题面第 15 行的版面规则（文字不压曲线或卡片竖线、不互相重叠、不超出画布）。新增 `work/test_layout_variants.py` 在真实公开图稿包上注入三种冲突：样品名压到峰标签、峰标签压到曲线、卡片名超出画布，并用独立字宽模型复核修复结果；三种均被检出并以最小位移修复，干净副本仍为原 8 项。公开案例在新增检测下没有产生任何新问题，说明检测没有误报。旧版 `versions/v4/fix_figure.py` 对这三种冲突均不报告。
- 第六轮修正文字包围盒模型与真实 SVG 语义的三处不一致：`rotate(a cx cy)` 的圆心此前被当作文字锚点，导致移动后真实位置方向错误仍压线；`rotate(a)` 无圆心被当作绕锚点旋转，导致画布外的文字被误报为压线；带 `x`/`dy` 的多个 `tspan` 被拼成一行测量，导致拆行文字与下一行图例重叠被漏报。修正后 `work/test_textbox_variants.py` 13 个对抗包（旋转、text-anchor、tspan、字体、字号单位、粗体，每类一个干净包和一个冲突包）全部通过，修复结果用独立几何模型（按 SVG 语义处理圆心与 tspan）复核；这三类的干净包与冲突包已并入 `work/test_layout_variants.py`（现 10/10），修改前的 `versions/v5/fix_figure.py` 在其中 4 个包上失败。公开案例仍精确报出 8 项，输出 SVG 与 `issues.json` 与随包 `example/` 逐字节一致。
- 第七轮针对官方脱敏诊断列出的失败类别（字号、上下标、文字重叠、面板标签）做只读核对并补缺口，新增 `work/test_diagnosis_variants.py`（在公开图稿包副本上注入，17 个案例，结果用独立于交付代码的字号级联与几何模型复核）：字号写在祖先 `<g style>`/`<g font-size>`（含元素内部无 id 的 `<g>`）或 CSS `font` 简写时此前漏报，现被检出并把该文字改为 7 pt；样品名含化学式片段（`TiO2-rGO`、`α-Fe2O3 NPs`）时此前漏报下标，现只下标化学式片段，`Sample A-2` 这类编号不动；`panel-b` 误为 `(a)` 此前完全不检查，现改为 `(b)`；右对齐样品名锚点移出画布时此前因坐标写入精度而静默不修，现移回并报告。修改前脚本 `versions/v6/fix_figure.py` 在 17 个案例中失败 10 个，修改后 17/17 通过；既有 `test_hidden_variants.py`（12）、`test_layout_variants.py`（10）、`test_textbox_variants.py`（13）、`test_s01.py`、`test_regressions_v2.py` 全部通过；公开案例仍精确 8 项（88 项独立检查通过），输出与随包 `example/` 逐字节一致。
- 测试命令为 `python -X utf8 work/test_public_case.py --run --output work/public_v5_out`、`python -X utf8 work/test_s01.py`、`python -X utf8 work/test_regressions_v2.py`、`python -X utf8 work/test_hidden_variants.py`、`python -X utf8 work/test_layout_variants.py`、`python -X utf8 work/test_textbox_variants.py` 和 `python -X utf8 work/test_diagnosis_variants.py`。测试文件和输出不进入提交包。

仍有限制：复杂外部 CSS（包括 `<style>` 样式表中的字号规则）、非线性横轴、缺失模板 id 和约定外任意图稿不在可靠处理范围内；上下标只处理化学式计量数下标与 PDF 编号基线，不检查上标；文字包围盒按 Arial 字宽估计，字体替换可能使估计偏差；只处理 `rotate()` 变换，`scale`/`matrix`/嵌套变换和逐字 `x`/`y` 列表不参与版面判定；刻度、轴标题和分图编号与数据绑定，发现冲突只报告不移动。验收要求全部隐藏图稿包同时通过，以上本地结果不代表隐藏案例已通过。未提交平台。
