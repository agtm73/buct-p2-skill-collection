# 最小合成输入说明

这些 UTF-8 文本只展示接口，均为人工构造的软件测试内容，不是正式案例、科研结论或预制答案。

- `paper.txt`：4 页合成论文文本，含研究问题、方法、结果、限制及图/表图注；
- `case.json`：含一个故意无法映射的扩展字段，用来演示契约字段保留与诚实异常；
- `material.json`、`slide-workorder.json`：新建路径；
- `edit-workorder.json`：局部替换、备注修改和真实图插入路径；
- `plan.example.json`：3 页校正结构及缺图降级示例。

本地验证时，测试程序在任务 `work/` 中生成合成 PDF、带可识别主题/母版的模板和起始 PPTX，并把这些文本规则写成实际运行 JSON。提交包不含任何合成 PPTX/PDF/PNG。

手动使用文本入口时，将 `paper.txt` 复制为运行 input root 的 `paper.txt`，将 `case.json`/`material.json` 放到该目录，并将 `slide-workorder.json` 放到其 `artifacts/` 子目录。`material.json` 中提到的模板若不存在，新建路径会使用内置版式并保留限制；正式案例应提供真实模板。文本入口没有 PDF 像素，所以图表候选会诚实降级，不能用来声称真实图插入通过。

运行命令见根目录 `README.md`。编辑示例的 `55%` 已在合成论文第 3 页明确给出，不是编造的更新值。
