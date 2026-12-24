# G01 Series Asset & Style Sync

这是一个运行时 Skill，而不是预先导出图片的项目。Agent 在 Harbor 中读取 `/input/case.json` 和运行时题面，使用实际暴露的生图/编辑工具，将最终产物写到 `/app/output`。

## 包内容

- `SKILL.md`：执行入口与完成门槛。
- `templates/`：资产映射、样式配置和审阅记录骨架；占位值必须替换，不能直接作为完成结果。
- `scripts/check_run.py`：G01 运行时结构与证据检查。
- `scripts/contract_utils.py`：动态结果契约、哈希和文件签名工具。
- `scripts/check_package.py`：提交包文本类型、大小、入口和链接检查。
- `scripts/partial_delivery.py`：无图像工具时持久化契约快照、空配置、未执行审阅及诚实 `partial/failed` 结果；不创建图稿，并拒绝覆盖已有完成结果或真实工作。

## 使用

1. 先完整执行 `SKILL.md`，不要先运行脚本代替看图或生图。
2. 按实际案例复制并填写模板，保存中间版本；配置中的来源路径必须指向真实输入文件，哈希来自文件字节。
3. 正式检查命令见 `SKILL.md`。对每个契约要求的图稿重复 `--artifact`；如契约不是支持的 JSON Schema/字段列表形式，用 `--required` 补足每个必填结果字段。
4. 检查提交包：`python scripts/check_package.py`。运行预算和 180 秒最终写盘底线见 `SKILL.md`；检查器非零不能成为退出整个评测的理由。
5. 无图像工具且尚无真实图稿时，用 `python scripts/partial_delivery.py --case /input/case.json --output /app/output --work /app/work` 保底。其返回 0 只表示诚实部分结果已写入，不表示验收通过。

所有脚本仅用 Python 标准库。脚本能发现缺文件、错误哈希、数量不一致和缺字段，不能验证科学结论、模型调用真实性或视觉质量。`--structure-only` 仅用于明确标注的合成结构测试，不能作为最终通过证明。工具不可用时按 Skill 要求诚实交付部分结果。

已下载的公开材料仅有四个案例的 `input_manifest.json` 及公开清单，没有原图、完整 `case.json` 或 `output_contract`，因此只能做公开文件哈希/大小和清单结构检查，不能运行官方生图案例。包内没有官方测试结果或生成图片；未提交平台、未推送 GitHub，也未执行公开链接可访问性验证。
