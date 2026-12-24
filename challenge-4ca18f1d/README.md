# 中英术语库 Skill

## 当前状态

本包包含可复用 Skill、对齐公开契约的输出模板和结构/材料校验器。公开 `input.json` 与 common 契约已取得，但它们引用的 `materials/` 未下载，因此 `work/public_outputs/C01—C03/result.json` 只记录真实的 `not_run` 材料审查，不是术语成果；`templates/` 也只是空结构。

## 环境与调用

- Python 3.10+，仅标准库；无需依赖、网络或凭证。
- 将本目录作为 Skill 根目录，先完整读取 `SKILL.md`。
- 按当前 `input.json` 的相对路径读取材料；离线任务不要联网。
- 正式单案例输出包含 `terms.json`、`pending.json`、`sources.json`、`evidence.json`、`changes.json`、`run-log.json`、`summary.md`。五个数据文件采用公开契约的顶层对象包装。

```bash
python scripts/validate_library.py /path/to/case-output --input /path/to/input.json
# 也可检查工作审查的单一 result.json：
python scripts/validate_library.py /path/to/result.json --input /path/to/input.json
```

退出码 0 表示已执行的结构及可用材料检查无错误，1 表示发现错误，2 表示调用或读取失败。校验器暂时兼容 v1 顶层数组以复跑旧合成测试，新输出必须使用 `rules/output-contract.md` 的官方包装。

## 自动检查范围与限制

校验器检查必需字段、ID、双向证据关联、来源 excerpt 的 quote/locator 一致性、三类支持用途、声明材料真实存在状态、数值端点/单位结构、C03 请求覆盖，以及在旧表可读时逐字段 `before`/`after` 与原表/新表的对应。它不能判断引文是否足以支撑概念、译名是否符合领域习惯、数值分类是否在科学上正确，也不能发现所有伪造内容；这些必须由 Agent/人工依据真实原文核验。

稳定 ID 一旦发布不复用；合并通过 `changes.json` 留痕。任何人工修订保留自动原始输出和 `actor=human` 记录。不要把合成测试数据或未运行空表当作真实词库。
