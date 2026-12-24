# 中英术语库 Skill

## 当前状态

这是可复用 Skill、输出模板和结构校验器。官方公开案例材料未随当前工作目录提供，故 `templates/` 全为空结构，不是实际术语成果；官方 C01—C03 尚未运行。实际参赛仍需用公开输入生成七类产物并保留真实运行记录。

## 环境与调用

- Python 3.10+，校验器仅使用标准库；无需安装依赖，无需凭证。
- 将本目录作为 Skill 根目录，先完整读取 `SKILL.md`。
- 按当前 `input.json` 的相对路径读取材料；离线任务不要联网。
- 将单案例结果写入独立目录，至少包含 `terms.json`、`pending.json`、`sources.json`、`evidence.json`、`changes.json`、`run-log.json`、`summary.md`。

```bash
python scripts/validate_library.py /path/to/case-output
```

退出码 0 表示结构检查无错误，1 表示发现结构错误，2 表示调用或文件读取失败。警告不会被视为学术审核结论。

## 复用与限制

先复制 `templates/` 的空结构，再填入真实材料支持的条目。稳定 ID 一旦发布不复用；合并通过 `changes.json` 留痕。校验器不能判断引文是否逐字、概念是否等值、翻译是否符合领域习惯，也不能发现所有伪造内容；这些必须由 Agent/人工依据真实原文核验。不要把合成测试数据当作真实词库。
