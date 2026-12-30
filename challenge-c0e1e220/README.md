# 科研统计分析与结果解读 Skill（首版）

独立文本工作副本，不是全局安装。引擎真实读取 CSV、JSON 和只读 SQLite，按显式工单完成质量检查、描述统计、假设诊断、独立/配对两组及多组分析、多重比较、效应量、区间、解释、SVG 图件和 `output_contract` 结果。

## 环境与依赖

- CPython 3.10+；本地实际验证使用 CPython 3.12.14、NumPy 2.5.3。
- 唯一第三方依赖见 `requirements.txt`：`numpy>=1.24`。其余使用标准库，不依赖 SciPy/pandas/matplotlib。
- **不会自动联网安装。**使用已有 scientific Python；缺少 NumPy 时应在受控环境按 `requirements.txt` 预先配置，而不是在案例执行时联网。
- 无随机抽样、无随机种子；同输入同工单输出确定。

## 最小 SYNTHETIC 示例

以下全是**合成接口示例，不是正式案例或预先写好的官方答案**。

```bash
# 在加载的 Skill 目录执行；输出目录必须不存在或为空
python scripts/analyze.py \
  --case examples/synthetic_case.json \
  --workorder examples/synthetic_independent.workorder.json \
  --output ../work/synthetic_independent_run
python scripts/result_contract.py validate \
  --case examples/synthetic_case.json \
  --result ../work/synthetic_independent_run/result.json

python scripts/analyze.py \
  --case examples/synthetic_case.json \
  --workorder examples/synthetic_paired.workorder.json \
  --output ../work/synthetic_paired_run
```

独立组合成例有 11 行：1 个必需值缺失、1 个完全重复、1 个 IQR 异常候选（保留）。分析 9 行、排除 2 行，小样本正态性不可用而选择 Mann–Whitney；第一组 U=0，精确双侧 p=2/126≈0.015873。配对合成例有 8 个完整对，方向为 followup-baseline，平均差 1.625 mmol/L、df=7。数值由脚本实算，完整结果以新生成产物为准。

## 新数据调用步骤

1. 阅读实际 `case.json`、任务、字典、字段语义与 SQLite 表结构。
2. 复制示例工单结构到工作目录，修改真实输入路径、列名、设计、配对键、组顺序、单位、缺失和异常规则。相对输入路径以工单位置为基准。
3. 运行 `analyze.py`。成功返回 0；科学/输入失败返回 2；有未明确语义的契约字段返回 3。
4. 若返回 3，阅读实际契约并创建显式 dotted-path 映射，使用 `result_contract.py fill`，再 `validate`。不得猜未知字段。
5. 检查 `report.md`、`analysis.json`、行对账、逐行 `issues.csv`、图件、代码快照和哈希。最终部署按 `SKILL.md` 将真实产物放 `/app/output`，中间文件放 `/app/work`。

SQLite 工单：

```json
{
  "schema_version": "1.0",
  "input": {"format": "sqlite", "path": "actual.sqlite", "table": "measurements"},
  "value_column": "value",
  "group_column": "arm",
  "design": "independent",
  "group_order": ["control", "treatment"],
  "unit": "mg"
}
```

数据库仅以 `mode=ro` 打开，引擎只读取显式表，不接受任意 SQL，不修改数据库。

## 输出与失败

- `analysis.json`：完整结构化数值和解释；`result.json`：实际契约字段及原样 `case_id`。
- `cleaned.csv`、`excluded.csv`、`issues.csv`、`quality_report.json`：清洗与行对账。
- `report.md`、`plot.svg`：科研报告和真实可缩放图件。
- `snapshot/`、`code/`、`run_manifest.json`：输入/规则/代码与版本哈希证据。
- 失败仍保存 `analysis.json`、`failure.json` 和部分 `result.json`；已有非空输出目录拒绝覆盖。

## 适用边界

仅单数值结局、单因素独立或单被试内设计。不支持协变量、混合模型、聚类/复杂抽样、等效性检验、缺失插补、自动因果结论。每组至少 2 个有效值、配对至少 2 个完整对；单位不明、任一组零方差或关键成对差值零方差均失败。多条件重复测量 ANOVA 总是报告 Greenhouse–Geisser 校正，而非把 Mauchly 未拒绝当作球形性证明。

多组方差分析、Kruskal–Wallis、Friedman 和部分秩效应量区间首版未实现，`ci=null` 并给出原因；两组主要估计均有区间。秩效应量区间是近似原假设标准误区间。方法细节见 `METHODS.md`，Agent 执行规则见 `SKILL.md`。

## 本地验证范围

`../work/test_skill.py` 是开发工作区的合成测试，不属于加载 Skill 的必要资源。测试独立回读数值，使用手算、t 密度数值积分、NumPy/标准库交叉核对，覆盖 CSV/JSON/SQLite、Student/Welch/Mann–Whitney、配对 t/Wilcoxon、ANOVA/Kruskal、重复测量 ANOVA/Friedman、缺失/重复/异常、失败非零、契约保留及重复运行确定性。最终第六轮本地合成测试为 21/21 通过；实际命令、通过数、依赖版本和限制记录在 `../work/VALIDATION.md`。没有运行或声称通过隐藏测试、官方案例或公平 A/B。
