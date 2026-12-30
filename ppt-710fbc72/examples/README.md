# 合成最小示例

这些 JSON/Markdown 是文本接口示例，不含官方数据、二进制模板或预制答案。`case.json` 固定 4 页，`artifacts/slide-workorder.json` 含 4 页合成内容和一个原生表格。

文本提交包不能附 PPTX，因此运行前需在任何 work 目录建立输入副本，并放入自己的 `target-template.pptx`：

```bash
# 在 Skill 根目录；以下目标均在 work，不写 deliverable
mkdir -p work/example-input/artifacts work/example-output
cp examples/case.json examples/material.json examples/source-content.md work/example-input/
cp examples/artifacts/slide-workorder.json work/example-input/artifacts/
cp /path/to/your-template.pptx work/example-input/target-template.pptx

python scripts/adapt.py run \
  --input work/example-input \
  --work work/example-run \
  --output work/example-output
```

预期：4 页可编辑 presentation.pptx、原生表格、逐页备注、evidence/audit/change/version/result。若模板没有 Title Slide，会记录版式回退。没有 soffice 或 PowerPoint-compatible COM 时状态为 partial、render=SKIP；有真实后端且导出核验成功时才可能 complete/PASS。
