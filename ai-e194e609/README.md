# 保真改写 Skill

## 环境与使用

Python 3.10+，脚本仅使用标准库，无凭证和第三方依赖。完整读取 `SKILL.md` 后，对当前 Word 先生成只读段落清单：

```bash
python scripts/docx_inventory.py /path/to/input.docx --output /path/to/inventory.json
```

逐目标改写并保存 `/app/output/result.json`（若执行器如此要求），外层为 `case_id`、`result`、`evidence`、`status`、`uncertainties`。`result.passages[]` 含 `target_id`、`replacement_text`、`fidelity_check`。完成后检查：

```bash
python scripts/validate_rewrite.py /path/to/result.json --expected-count 8
# 或用明确清单
python scripts/validate_rewrite.py /path/to/result.json --expected E01,E02,E03
```

退出码 0 仅表示结构合规，1 为结构错误，2 为读取/调用错误。复杂 Word 内容、引文归属、科学含义和语言改善仍需语义复核。

## 公开开发材料状态

`m02/P01-NOT-RUN.json` 只是缺失标记，**不是合格的 P01 成果或 M02 运行记录**。当前没有 P01 Word，未生成九段替换稿。取得材料后应真实运行、保存输入配置/过程/输出/异常，再替换该状态文件。不要把 `work/` 合成例当作公开案例结果。
