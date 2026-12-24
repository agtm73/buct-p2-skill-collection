# 讨论起草 Skill

## 使用

1. 将本目录挂载为 Skill，完整读取 `SKILL.md`。
2. 提供本轮研究记录、带来源状态的讨论提纲，以及语言、文体、字数和范围要求。
3. 先按 `input.json/material_base` 核验 `materials` 中每个文件真实存在且可读，再按 `rules/claim-source-rules.json` 分类命题、起草并回读；输入清单和任务摘要不能替代研究材料。
4. Agent 内部以 `review-matrix` 映射主张/限定句证据，以 `revision-plan` 保存真实原句、改后稿、理由和证据；无旧稿或无修订时对应数组为空。
5. 自然主响应只给完整讨论正文，不附账本或自评。公共要求没有规定固定四字段 JSON；只有实际执行器另给机器契约时才保存同一正文，独立采集字段没有通道时保持 `null`。

无需 Python 包、网络、模型 API 或凭证。`requirements.txt` 仅说明无第三方依赖。

## 失败处理与复用

材料缺失、附件不可读或要求冲突时，不补造事实；在运行记录说明状态和未完成项。准确原稿可保持，必要限定、阴性结果和忠实翻译不因形式特征被删除。复用到新案例时重新读取所有来源状态，不能沿用旧案例的内部账本。

## 当前验证范围与缺口

已下载 C01—C03 的 `input.json` 和公共要求，但其引用的 `materials/evidence.json`、`evidence.md`、`outline.md` 均未随公开导出提供。已按 Skill 对三案逐一做路径审计并写入 `work/public_outputs/<case>/result.json`；三案均为诚实 `failed`、`result=null`，没有生成讨论、原句改后稿或证据主张。公开清单完整性、缺失材料、review-matrix/revision-plan 空数组和执行器字段 `null` 的检查见 `work/PUBLIC_CASE_REVIEW.md`。这不等于官方运行或 A/B，平台 M02 留待材料齐全的正式运行采集。
