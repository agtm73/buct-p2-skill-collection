---
name: research-data-visualization-contract
description: 面向科研数据图的可执行出图与独立核验。用于图表选择、视觉编码、宽长表清洗、分组比较/分布/相关/时间趋势、误差线与有依据的显著性标记、独立图注、元素—源数据映射、发表级SVG/PNG导出、栏宽与最小字号、灰度/色觉障碍检查，以及实际case.json output_contract结果交付；不用于图像后期美化、实验设计或无数据概念海报。
---

# 科研数据图：先核定口径，再成图，再独立回读

## 0. 触发、边界与诚信

当任务要求科研数据图、图表选择、视觉编码、图注、发表级导出、灰度/色觉障碍检查或 `output_contract` 时使用本 Skill。必须实际执行绘图并交付图件、代码、图注、映射和核验，不得只给图型建议。

不用于照片/示意图后期美化、实验设计、统计方法创新、无论文数据的概念海报。不得编造单位、误差、显著性、色标、比例尺、样本量、软件状态或评分；没有当案依据就不添加相应元素。本地 `examples/` 全部是 **synthetic**，不能套用到实际案例，也不能声称固定案例或隐藏测试已通过。

## 1. 启动与尽早落盘

1. 完整读取实际 `/input/case.json`、当案 `task.md`、数据字典、材料清单和 `environment/resources.yaml`。原样记录 `case_id` 与 `output_contract` 全字段；先看实际数据，不根据 Concrete/Iris/Wine 等标签猜答案。
2. 工作中间物放 `/app/work`，最终结果放 `/app/output`。先创建诚实部分结果，再运行和增强。正式输出目录必须不存在，脚本不覆盖既有结果。
3. 把任务逐项登记为验收清单：分析目的、字段/单位、宽长表、误差定义、显著性证据、色标、面板编号、比例尺、目标栏宽/DPI，以及契约字段。没有依据的项目明确写“未提供，未绘制”。
4. 先在工作目录生成契约模板（模板不是科学结果）：

```bash
python /skills/weekly-skill/scripts/result_contract.py template \
  --case /input/case.json --output /app/work/result.template.json
```

## 2. 从字典形成当案配置

复制 `examples/synthetic_config.json` 的**结构**到 `/app/work/actual_config.json`，按实际数据改写。配置结构见 `schemas/config.schema.json`，完整字段见 README。显式给出 `--input`、`--config`、`--output` 和 `--case`；资源路径由脚本相对于 Skill 根目录解析，不需要个人路径。

### 2.1 表与字段

- 支持 CSV/TSV、JSON 对象数组、只读 SQLite 查询/表、XLSX。数据库用只读 URI，不执行写查询。原始字节哈希和所用查询均记录。
- `source.format: wide` 时用 `value_columns` 显式列出要熔化的列；长表用 `long`。中文列名、空格和特殊符号直接在 JSON 字段名中写原样文本，不改名猜测。
- `column_types` 可指定 `numeric/datetime/categorical/string`。自动推断只用于选型；分析角色要求数值/日期时，非法值会进问题表并不参与相应编码。
- 必须给 `intent: distribution/comparison/correlation/trend` 或明确接受自动选型。`chart: auto` 的规则和 rejected alternatives 会写入 `selection_report.json`；实际科学问题优先于默认规则。

### 2.2 缺失、异常、重复、筛选与类别过多

- 默认只把空白及配置中的通用缺失 token 标为缺失；领域 sentinel（如 `-999`）、ND、BDL 必须依字典加入 `missing_tokens`。不插补、不把缺失当真 0，原值和源行保留。
- 默认 IQR 仅**标记**异常且保留；只有工单明确时设 `outlier_policy: exclude`。重复默认 `duplicate_policy: keep` 并标记；`keep_first` 或 `error` 必须显式选择。所有排除均进 `excluded.csv`、`issues.csv` 和图注口径。
- `filters` 是显式筛选并逐条记录。缺列、非法类型、非正对数值、显著性引用不存在等直接非零失败，不静默跳列。
- 分类超过 `max_categories` 时默认 `category_overflow: facet`，按首次出现顺序分块，全部类别保留并自动生成面板字母。`top_n` 仅在用户明确选择时可用，必须写 `top_n`，未画类别写入 `omitted_categories.csv` 和图注；`error` 可强制人工处理。绝不静默省略。

## 3. 选型、统计与视觉编码

- `distribution`：单连续变量用直方图；有分组且关注分布时可用箱线图。`comparison`：无序类别与数值用点+误差、柱+误差或箱线，不用饼图；默认均值点，可选中位数/原始值。`correlation`：两个连续变量用散点，不用折线暗示先后。`trend`：日期/有序数值 x 与数值 y 用排序折线；不把日期类别当等距柱。
- 误差只来自 `error.type: sd/sem/ci95_normal` 的实算，或明确给出的 `provided_lower/provided_upper`。SD 为样本标准差，SEM=SD/√n，CI95_NORMAL=mean±1.96×SEM（不是自动 t 区间）。n<2 时不产生 SD/SEM/CI，图注明示。
- 显著性只能由当案 `significance` 提供 `p_value` 和比较两端；引擎不根据 p 值自动做检验或宣称因果。`label` 可给星号但必须有 p 值来源，图注写“标记来自输入配置，未在本流程重新检验”。
- 颜色使用相对 Skill 根目录的 `config/palette.json`，同时给形状/线型/填充纹理冗余编码。连续色标必须绑定实际数值列，并报告真实范围。对数轴只对严格正值启用。单位只来自字典/配置。
- `panel_labels` 控制面板字母；`scale_bar` 只有在输入明确给出长度、单位和适用轴时才绘制。缺证据不补。

## 4. 执行、失败与部分结果

```bash
python /skills/weekly-skill/scripts/visualize.py \
  --input /app/work/actual.csv \
  --config /app/work/actual_config.json \
  --case /input/case.json \
  --output /app/output \
  --failure-report /app/work/visualization_failure.json
```

成功运行至少产生：

| 产物 | 内容 |
|---|---|
| `figure.svg` / `figure.png` | 真实矢量图与按配置 DPI（默认 300）位图 |
| `caption.md` / `caption.txt` | 可独立阅读的图注，含有效 n、统计/误差定义、排除口径和限制 |
| `element_map.json` / `element_map.csv` | 每个图形元素到源行、数值、面板、SVG id、统计量的映射 |
| `cleaned.csv` / `plot_data.csv` / `excluded.csv` / `issues.csv` | 原值、清洗状态、实际入图记录和排除原因 |
| `statistics.csv` / `selection_report.json` | 实算统计与图表选择/拒绝理由 |
| `quality_report.json` | 色觉/灰度、最小字号、栏宽、轴/刻度、图例、单位、尺寸、PNG 像素/DPI、SVG 文本/几何检查 |
| `code/`、`snapshot/`、`manifest.json`、`run_log.json` | 当案代码、配置、输入快照、哈希和确定性运行记录 |
| `result.json` | 原样 `case_id`、实际 `output_contract` 全字段、状态、来源、不确定性、变更记录 |

任何异常以非零退出，stderr 含 `VISUALIZATION_FAILED` 和 `VISUALIZATION_FAILURE_JSON`。`output_exists` 时完全不写既有目录；其他运行期失败会保留当前新目录中的 `result.json`（failed/partial）、日志和已完成产物。缺输入、缺列、只读/权限错误、字体缺字、导出失败分别报告，不改为成功。

## 5. 独立核验后再交付

在与生成器不同的进程运行：

```bash
python /skills/weekly-skill/scripts/verify.py \
  --input /app/work/actual.csv --config /app/work/actual_config.json \
  --run /app/output --report /app/work/independent_verification.json
python /skills/weekly-skill/scripts/result_contract.py validate \
  --case /input/case.json --result /app/output/result.json
```

核验器独立回读源表和配置，重算关键统计，对照 SVG id 的文字和几何、坐标轴/刻度、图例/单位/误差、面板、显著性/色标/比例尺（如配置），读取 PNG 真实像素和 pHYs DPI，并核对输出不得缺字段。它不是“文件存在”检查。管线默认已在独立子进程生成 `/app/output/independent_verification.json` 并纳入最终结果；上述外部复验报告保留在 `/app/work`，应核对一致而非覆盖已有报告。如数值或几何不一致，修正配置/代码并用新目录重跑，不能改叙述掩盖。

最后用另一个新输出目录重复运行，比较 `figure.svg`、`figure.png`、统计、映射、图注、清洗表和代码的 SHA-256。运行日志/清单不包含时间戳或输出绝对路径，核心产物应逐字节一致。

## 6. 完成标准与限制

完成必须同时满足：图件实际生成；每个必需视觉元素有源数据依据；图注与统计一致；所有排除可追溯；独立数值+SVG 几何+PNG 回读通过；契约完整；重复运行确定。部分完成必须列受影响任务和未完成字段。

引擎不自动选择统计检验、不推断实验设计、不替代期刊人工排版审查。SVG 默认保留可搜索文本而非嵌入字体，交付时须同时提供字体名称并检查目标环境；可配置轮廓化 SVG 但会降低文本可检索性。超大类别/超大数据可分面或显式筛选，但不承诺任意规模下的版面最优。本地 synthetic 结果只证明公开接口和边界路径，不是官方成绩或公平 A/B。
