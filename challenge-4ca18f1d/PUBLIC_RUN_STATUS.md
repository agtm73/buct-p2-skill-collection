# 公开案例运行状态

2026-12-24 审查时，`public_data/resources/cases/C01—C03/input.json` 与 common 文件已提供，但各 input 引用的 `materials/` 未包含在下载树中。已逐路径检查，不将 input 元数据当作来源正文。

- C01：`not_run`；缺 `materials/sources.json`、`existing-library.json`、`existing-evidence.json`。
- C02：`not_run`；缺 `materials/sources.json`，未形成实际术语表。
- C03：`not_run`；缺来源索引、旧表、旧证据和 `change-requests.json`，未形成维护结果。
- 产物：本地工作目录 `work/public_outputs/C01/result.json`、`C02/result.json`、`C03/result.json`（不在提交包内），只含材料状态、空官方结构、运行限制和摘要。
- 校验：三个结果均经 `validate_library.py RESULT --input INPUT` 实际检查通过；通过仅表示未运行记录与真实缺失状态一致，不表示语义案例通过。
- `templates/` 为空结构；原合成测试与新增负例是软件测试，不是公开案例成绩。

取得冻结材料后须重新逐案运行，保留原始输出与修订记录，再更新本状态；不得由题面列出的主题反推术语、引文、前后稿或分数。
