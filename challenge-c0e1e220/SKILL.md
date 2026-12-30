---
name: research-statistical-inference
description: 科研描述与推断统计分析，面向实际CSV/JSON/SQLite的缺失/重复/异常质量检查、设计识别、正态性与方差齐性等假设检查、两组/多组独立或配对检验、多重比较、效应量、置信区间、科研结果解释及case.json output_contract结果交付。附近非触发：实验设计、样本量估算、论文润色；也不用于协变量建模或缺失值插补。
---

# 科研统计分析：先核对口径，再计算，再解释

## 0. 适用范围与不可突破边界

- 用于**已经明确的单数值结局、单因素独立组或单被试内配对/重复测量**。先读真实数据字典、字段语义、任务和工单；不得按文件名、领域标签或常见数据集聚合名称推断答案。
- 本 Skill 不做实验设计、样本量估算、论文润色，不做协变量/混合模型、聚类抽样、等效性检验或缺失值插补。题目要求超出边界时，交付可完成的描述与质量检查并明确限制。
- 单位未知、样本不足、零方差、配对键冲突、数据库失败均不得硬算或改报成功。缺失不是 0，IQR 异常不必然是错误，近似重复不是自动去重依据。
- 实际 `/input/case.json`、当案 `task.md` 和材料是事实依据。不得伪造随机种子、软件环境、正式案例输出、隐藏测试或官方分数。

## 1. 启动：契约与诚实部分结果优先

1. 完整读取 `/input/case.json`、实际任务、材料清单及 `environment/resources.yaml`，原样记录 `case_id` 和 `output_contract`。实际路径不同时按案例材料，不虚构文件。
2. 在 `/app/work` 写中间文件，最终真实结果及 `/app/output/result.json` 放 `/app/output`。分析输出目录必须不存在或为空，脚本会拒绝覆盖非空目录。
3. 所有脚本从**加载后的 Skill 目录**解析，不使用个人绝对路径。平台安装目录通常为：

```bash
SKILL_DIR=/skills/weekly-skill
python "$SKILL_DIR/scripts/result_contract.py" template \
  --case /input/case.json --output /app/work/result.template.json
```

模板只保留字段，不产生科学结果。工作副本运行时把 `SKILL_DIR` 改为该副本的实际加载目录。

4. 列出实际输入，识别 CSV/JSON/SQLite、数据字典、字段类型、单位、真实被试/区组键和来源。SQLite 引擎只以只读模式打开显式表；连接或查询失败保留错误，不编造结果。

## 2. 把实际语义写成工单

复制 `examples/synthetic_independent.workorder.json` 的**结构**到 `/app/work/analysis.workorder.json`，不要复制合成数据的语义。接口见 `schemas/workorder.schema.json`：

```json
{
  "schema_version": "1.0",
  "synthetic": false,
  "input": {"format": "csv", "path": "actual.csv"},
  "value_column": "实际数值字段",
  "group_column": "实际分组字段",
  "design": "independent",
  "group_order": ["control", "treatment"],
  "unit": "实际单位",
  "alpha": 0.05,
  "objective": "auto",
  "exact_duplicate_policy": "error",
  "outlier_policy": "flag",
  "missing_tokens": ["", "NA"]
}
```

- `input.path` 相对工单文件解析；格式必须显式为 `csv`、`json` 或 `sqlite`。JSON 为对象数组或 `{"records": [...]}`；SQLite 另加 `"table":"实际表名"`。
- `design` 只能来自任务/设计证据：`independent` 或 `paired`。配对必须加 `pair_id_column`，长表中每个被试/区组每条件恰一行。**不能因两组行数相同就认定配对。**
- `group_order` 定义第一组减第二组的方向；未提供时按观测标签字典序排序并在报告中披露，关键方向应显式声明。
- `unit` 必填且不能为空、未知或占位符。只有字典明确支持时才把 `-999` 等登记为缺失；默认缺失 token 不会把数值 0 当缺失。
- `exact_duplicate_policy` 默认 `error`。只有任务明确授权完全重复导出保留首行时才用 `keep_first`；冲突配对键始终失败，不平均、不任选。
- `outlier_policy` 默认 `flag`，使用组内 Tukey 1.5×IQR 标记且保留。只有工单明确要求时才用 `exclude`，报告排除数并建议补充敏感性分析。
- `objective: descriptive` 仅用于真正只做描述的任务；`auto` 在一组时只描述，多组时比较；`inferential` 一组会失败。
- `alpha` 在计算前确定。不得反复更换检验、异常规则或方向追求显著。

## 3. 实际运行与产物

若 `/app/output` 不存在或为空，直接运行：

```bash
python "$SKILL_DIR/scripts/analyze.py" \
  --case /input/case.json \
  --workorder /app/work/analysis.workorder.json \
  --output /app/output
```

若输出目录已有其他当案文件，改用 `/app/work/statistical_run`，完成后按实际相对路径整理到 `/app/output`，不可覆盖他人结果。失败退出码为 `2`，未知契约字段需人工映射为 `3`，成功为 `0`。失败时会尽早保存 `analysis.json`、`failure.json` 和含原样 `case_id` 的部分 `result.json`。

成功产物：

| 文件 | 证据 |
|---|---|
| `analysis.json` | 设计、质量、描述统计、假设检查、方法选择、统计量、自由度、p、效应量、区间与解释 |
| `cleaned.csv` / `excluded.csv` / `issues.csv` | 实际分析行、排除行、逐行原因；不把标记异常伪装成删除 |
| `quality_report.json` | 缺失、重复、异常、不完整配对计数及 `输入=分析+排除` 对账 |
| `report.md` / `plot.svg` | 可复核科研解释与真实图件；独立组箱线+全部点，配对斜率图 |
| `snapshot/` | 输入原字节与当案工单快照 |
| `code/` | 本次实际运行代码副本 |
| `run_manifest.json` | 实际 Python/NumPy 版本、输入和产物 SHA-256；无随机过程 |
| `result.json` | 实际契约字段、状态、来源、不确定性、变更记录及完整分析 |

## 4. 确定性方法选择（不得跳过质量检查）

1. **先识别**设计、单位、必需字段缺失、非法/非有限数值、完全重复、组数、独立/配对结构及组内 IQR 异常，再描述和推断。每组至少 2 个有效观测，配对至少 2 个完整对；零方差直接失败。
2. 描述统计给出 n、均值、样本 SD/方差、均值标准误、t 均值区间、中位数、线性 Q1/Q3、极值和偏度，并统一标注单位。非正态总体下均值 t 区间标为近似，不解释为个体范围。
3. n≥8 使用 D'Agostino–Pearson K² 正态性诊断；n<8 明确为不可用并走秩方法，**不把不可算当正态**。独立组以中位数中心 Brown–Forsythe 检查方差齐性。p>α 不是证明假设成立。
4. 独立两组：正态诊断未拒绝且方差齐性未拒绝 → Student t；正态但方差齐性拒绝 → Welch t；否则 Mann–Whitney U。给出均值差或 Hodges–Lehmann 位移及区间，Hedges g 或秩双列相关。
5. 独立多组：相应选择普通单因素 ANOVA、Welch ANOVA 或 Kruskal–Wallis；给出 F/H、自由度和 η²/ω²、描述性 η² 或 ε²。事后使用同设计两两 t/Mann–Whitney，Holm 校正 p，Bonferroni 家族水平区间。
6. 配对两组：检查**配对差值**而非各组分别正态；选择配对 t 或 Wilcoxon signed-rank，给出平均差/Walsh 伪中位数区间和 g_z/配对秩双列相关。零差值仅在 signed-rank 中按方法定义剔除并报告非零 n。
7. 多条件重复测量：所有成对差值正态诊断未拒绝 → 重复测量 ANOVA并统一报告 Greenhouse–Geisser 校正 p/自由度；否则 Friedman。事后配对 t/Wilcoxon + Holm，区间 Bonferroni。
8. 精确秩 p：Mann–Whitney 在无 ties 且 max(n1,n2)≤8 时枚举；Wilcoxon 在 n≤25 时枚举符号秩。其余使用 ties/连续性校正近似。区间方法逐字段标注；未实现的区间保留 `null` 和原因，不能填 0。

## 5. 结果解释与契约交付

- 报告统计量、自由度、原始/校正 p、效应量口径、方向、单位和区间。区分“观察到反对零假设的证据”“未观察到足够证据”和“等效”；p 小不证明科研重要或因果。
- 科研意义必须联系领域最小重要差异、研究设计、偏倚、外推与剩余不确定性；异常候选需测量记录核对，排除后建议敏感性分析。
- 自动映射只处理语义明确的 `status/sources/uncertainties/change_records/cleaned_table/analysis_report/statistics` 等字段，并遵守声明类型；已知不确定性列表可映射为换行分隔的声明字符串，其他不兼容类型保持 `null` 并列入未解析字段。嵌套对象先建容器，数组 item 描述符递归校验。契约声明的可选字段也会保留；可选未知字段保持 `null` 并单列记录，必填未知字段保持 `null` 且不得按名称模糊猜义，脚本以退出码 3 提醒。
- 阅读实际契约后，建立显式映射 JSON（键为契约 dotted path），再运行安全的显式 finalize 命令：

```bash
python "$SKILL_DIR/scripts/result_contract.py" finalize \
  --case /input/case.json --run-dir /app/output \
  --mapping /app/work/explicit_contract_mapping.json
# finalize 验证通过后才会有意替换该目录 result.json，并重建 run_manifest.json；
# 验证失败不会改动原 result/manifest。若仅生成单独候选文件，可用 fill，但它不更新 manifest。
python "$SKILL_DIR/scripts/result_contract.py" validate \
  --case /input/case.json --result /app/output/result.json
```

契约检查确认全部声明字段均保留、必填字段非未解析 `null`、值符合声明类型（含数组 items）、`case_id` 原样一致；可选未知字段允许保留 `null` 并在 `_contract` 记录。finalize 重新枚举运行目录真实文件，更新契约中的 `artifacts` 数组及 manifest 的产物 SHA-256；manifest 不对自身求哈希。未知字段映射必须来自任务语义，不是为了通过校验而填任意值。

## 6. 独立复核与异常处置

1. 重新读取 CSV/JSON，不依赖生成时内存：核对行数对账、组 n、均值/SD、方向、自由度、区间、p 校正、效应量、图件与报告数字。
2. 核对 `run_manifest.json` 的每个 SHA-256 和实际依赖版本；同输入同工单在新输出目录复跑，逐文件比较确定性。
3. 材料缺失、无法判断、运行失败分别记录。`unit_unknown`、`insufficient_sample`、`zero_variance`、`duplicate_records`、`paired_structure`、`database_failure`、`input_corrupt` 等均非零退出；查看 `failure.json` 的 category/message/hint，不以成功状态交付空结果。
4. 本首版的明确限制：多组方差分析、Kruskal–Wallis、Friedman 及部分秩效应量区间未实现；相应 `ci=null` 附原因。秩效应量区间为近似原假设标准误区间，需谨慎解释。完整方法见 `METHODS.md`，合成验证见 `README.md`。
