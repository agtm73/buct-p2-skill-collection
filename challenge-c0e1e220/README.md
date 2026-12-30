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
4. 若返回 3，阅读实际契约并创建显式 dotted-path 映射。对已生成的运行目录执行 `result_contract.py finalize`：只有契约验证通过才会明确替换该目录的 `result.json`，重新枚举产物（含 `run_manifest.json`）并重建其余实际产物的 SHA-256；验证失败时原结果和 manifest 不变。`fill` 仅写单独候选文件，不会更新运行 manifest。
5. 对最终结果再运行 `validate`，检查 `report.md`、`analysis.json`、行对账、逐行 `issues.csv`、图件、代码快照和哈希。最终部署按 `SKILL.md` 将真实产物放 `/app/output`，中间文件放 `/app/work`。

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

- `analysis.json`：完整结构化数值和解释；`result.json`：实际契约字段及原样 `case_id`。嵌套对象先初始化容器；字段按声明类型校验，自动映射类型不兼容时保持未解析，不以字符串化或空容器冒充已完成语义。
- `cleaned.csv`、`excluded.csv`、`issues.csv`、`quality_report.json`：清洗与行对账。
- `report.md`、`plot.svg`：科研报告和真实可缩放图件。
- `snapshot/`、`code/`、`run_manifest.json`：输入/规则/代码与版本哈希证据。
- 失败仍保存 `analysis.json`、`failure.json` 和部分 `result.json`；已有非空输出目录拒绝覆盖。

## 适用边界

仅单数值结局、单因素独立或单被试内设计。不支持协变量、混合模型、聚类/复杂抽样、等效性检验、缺失插补、自动因果结论。每组至少 2 个有效值、配对至少 2 个完整对；单位不明、任一组零方差或关键成对差值零方差均失败。多条件重复测量 ANOVA 总是报告 Greenhouse–Geisser 校正，而非把 Mauchly 未拒绝当作球形性证明。

多组方差分析、Kruskal–Wallis、Friedman 和部分秩效应量区间首版未实现，`ci=null` 并给出原因；两组主要估计通常有区间，但离散精确分布在请求覆盖不可达的小样本下明确返回 `null`，不伪报名义 95%。秩效应量区间是近似原假设标准误区间。方法细节见 `METHODS.md`，Agent 执行规则见 `SKILL.md`。

## 本地验证范围

`../work/test_skill.py` 是开发工作区的合成测试，不属于加载 Skill 的必要资源。测试独立回读数值，使用手算、符号秩穷举、Cauchy 闭式尾概率、t 密度数值积分、NumPy/标准库交叉核对，覆盖 CSV/JSON/SQLite、Student/Welch/Mann–Whitney、配对 t/Wilcoxon、ANOVA/Kruskal、重复测量 ANOVA/Friedman、缺失/重复/异常、失败非零、嵌套/列表描述符、声明类型、显式 finalize 后产物清单与哈希、契约保留及重复运行确定性。v2 修复后在全新 `../work/test_artifacts_v12/` 实测 25/25 通过；独立终审回读 15 个提交文本和 293 个运行文本，复核 14 份普通成功契约、2 份嵌套契约、1 份 finalize 契约及 209 个产物哈希。数值回归实测 `range(1,10)` 的 Wilcoxon 95% CI 为 `[2.5,7.5]`，`range(1,11)` 为 `[3.0,8.0]`；离散精确分布在 n=2–5 无法达到双侧 95% 时区间保留 `null` 并说明原因，小样本 Mann–Whitney 采用同一诚实规则。t=10^16、df=1 的双侧尾概率为 `6.366197723675788e-17`（独立 Cauchy 式为 `6.366197723675814e-17`）。实际命令与限制见 `../work/VALIDATION.md`、`../work/test_summary.json`、`../work/final_audit.json`。没有运行或声称通过隐藏测试、官方案例或公平 A/B。
