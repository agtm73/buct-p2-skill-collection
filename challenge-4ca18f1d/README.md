# 中英术语库 Skill

## 当前状态

本包包含可复用 Skill、对齐公开契约的输出模板和结构/材料校验器。公开 `input.json` 与 common 契约已取得，但它们引用的 `materials/` 未下载，因此本地工作目录 `work/public_outputs/C01—C03/result.json`（不在提交包内）只记录真实的 `not_run` 材料审查，不是术语成果；`templates/` 也只是空结构。

## 环境与调用

- Python 3.10+，仅标准库；无需依赖、网络或凭证。
- 将本目录作为 Skill 根目录（评测器挂载到 `/skills/weekly-skill`），先完整读取 `SKILL.md`。
- 入口是当前案例的 `input.json`：读取其 `instructions`、`output_requirements`、`source_index`、`existing_library`、`evidence_file`、`change_requests` 字段，相对路径以该 `input.json` 所在目录解析；材料清单以这些字段和来源索引列出的条目为准，逐项核对存在、可读、非空并实际读取。离线任务不要联网。
- 正式单案例输出包含 `terms.json`、`pending.json`、`sources.json`、`evidence.json`、`changes.json`、`run-log.json`、`summary.md`，写到 `input.json` 的 `output_directory`（执行器另指定位置时以指定位置为准）。五个数据文件采用公开契约的顶层对象包装。
- `/app/output/result.json`（`case_id`/`status`/`input_path`/`artifacts`）只在执行器或案例说明要求时生成；公开 `input.json` 未要求时不生成。
- 每次运行另写同目录的 `run_record.json`：Skill 加载路径、模型与采样设置（不可得写 `unknown`）、工具、起止时间、输入文件名与 SHA-256、校验器命令与退出码、完成状态。它是独立文件，不进入七个契约文件，也不被校验器读取。
- `run_status` 取 `completed`/`partial`/`not_run`/`failed`，判定条件见 `SKILL.md`「运行状态判定」。

```bash
python scripts/validate_library.py /path/to/case-output --input /path/to/input.json
# 也可检查工作审查的单一 result.json（仅在要求生成时）：
python scripts/validate_library.py /path/to/result.json --input /path/to/input.json
```

退出码 0 表示已执行的结构及可用材料检查无错误，1 表示发现错误，2 表示调用或读取失败。校验器必须实际运行并把命令与退出码记入 `run_record.json`。校验器暂时兼容 v1 顶层数组以复跑旧合成测试，新输出必须使用 `rules/output-contract.md` 的官方包装。

## 自动检查范围与限制

校验器检查必需字段、ID、双向证据关联、来源 excerpt 的 quote/locator 一致性、三类支持用途、声明材料真实存在状态、数值端点/单位结构、C03 请求覆盖，以及在旧表可读时逐字段 `before`/`after` 与原表/新表的对应。它不能判断引文是否足以支撑概念、译名是否符合领域习惯、数值分类是否在科学上正确，也不能发现所有伪造内容；这些必须由 Agent/人工依据真实原文核验。

稳定 ID 一旦发布不复用；合并通过 `changes.json` 留痕。任何人工修订保留自动原始输出和 `actor=human` 记录。引文为不超过 300 字符的连续逐字短引；不嵌入整份材料或完整日志；单个 `result.json` 不超过 100 KB。不要把合成测试数据或未运行空表当作真实词库。

## 2026-12-24 修改记录

按工作目录 `work/S_RUBRIC_AUDIT.md`（不在提交包内）指出的共性缺口做最小修改，未改动工作流与概念/边界判断规则：`SKILL.md` 新增 `input.json` 字段级读取与材料枚举方式、输出位置与 `result.json` 生成条件、「运行状态判定」、「加载与运行记录」和体积约束；`rules/output-contract.md` 补充 `result.json` 生成条件与 `run_record.json` 说明；新增空模板 `templates/run_record.json`。校验脚本未改动；本地重新运行 `work/test_validator.py` 与 `work/test_public_outputs.py`（不在提交包内）均通过，三个公开 `not_run` 结果以校验器 `--input` 复核退出码均为 0。以上只证明文档与结构设计，不代表平台运行行为或官方成绩。
