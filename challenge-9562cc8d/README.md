# Research Data Visualization Contract Skill

一个独立、确定性的科研数据图工作副本。它从真实表格/SQLite 生成 SVG、至少 300 dpi PNG、图注、清洗与统计表、逐元素源数据映射，并由另一脚本独立回读数值、SVG 文本/几何和 PNG 像素/DPI。`examples/` 与所有本地验证数据均为 **synthetic**，不是固定官方案例或预答。

## 环境与安装

- Python 3.10+；依赖及最低版本见 `requirements.txt`。
- 在已准备好的虚拟环境中人工执行 `python -m pip install -r requirements.txt`。脚本**不会自动安装**依赖。
- Matplotlib 使用无界面 Agg。中文字体不随包分发；引擎在已安装字体中选择能覆盖实际字符的字体并记录名称/路径哈希，缺字默认失败。SVG 默认 `svg_fonttype: none`，保留文本但目标阅读环境仍需相应字体。

## 最小 synthetic 调用

在 Skill 根目录执行（输出目录必须不存在）：

```bash
python scripts/visualize.py \
  --input examples/synthetic_mini.csv \
  --config examples/synthetic_config.json \
  --case examples/synthetic_case.json \
  --output /tmp/rdv-synthetic-run
python scripts/verify.py \
  --input examples/synthetic_mini.csv \
  --config examples/synthetic_config.json \
  --run /tmp/rdv-synthetic-run \
  --report /tmp/rdv-synthetic-independent.json
python scripts/result_contract.py validate \
  --case examples/synthetic_case.json \
  --result /tmp/rdv-synthetic-run/result.json
```

Windows 可把 `/tmp/...` 换成新的工作目录。`examples/synthetic_expected.md` 列出应看到的事实和预期统计；它不是正式案例输出。生成后先读 `caption.md`、`element_map.json`、`quality_report.json` 和独立报告。

## 输入接口

```text
visualize.py --input PATH --config PATH --case PATH --output NEW_DIRECTORY
             [--failure-report NEW_JSON_PATH]
verify.py --input PATH --config PATH --run DIRECTORY --report NEW_JSON_PATH
result_contract.py template|validate ...
```

输入格式：

- `.csv` / `.tsv`：严格 UTF-8（默认 `utf-8-sig`）解码、唯一表头、不变列数；可在 `source.encoding/delimiter` 显式调整。
- `.json`：对象数组，或 `source.records_key` 指向对象数组。
- `.sqlite/.db`：只读连接；`source.query` 为单条 SELECT/WITH 查询，或 `source.table` 为实际表名。查询与结果快照均保存。
- `.xlsx`：只读 `openpyxl`；`source.sheet` 指定工作表，未指定时只接受单工作表。

所有原始输入只读。输出目录在运行前必须不存在。失败返回非零；已创建的新运行目录保留 `result.json` 和诚实部分结果。既有目录、已有 failure report 不会被覆盖。

## 配置要点

详见 `schemas/config.schema.json`。常用骨架：

```json
{
  "schema_version": "1.0",
  "source": {"format": "long"},
  "intent": "comparison",
  "chart": "auto",
  "x": "处理组",
  "y": "强度",
  "group": "批次",
  "units": {"强度": "MPa"},
  "error": {"type": "sd"},
  "export": {"width_mm": 89, "height_mm": 70, "dpi": 300, "min_font_pt": 7}
}
```

### 字段与宽长表

- 长表：`x`、`y`、`group`、`color` 直接引用原列名。
- 宽表：`source.format="wide"`，`source.value_columns=[...]`；可用 `id_columns`、`variable_name`、`value_name` 改熔化名。熔化前保留原行，熔化后 `__wide_source_column` 及 `source_cells` 精确映射回宽表列。
- `column_types` 覆盖自动推断，且优先于值的“看起来是否数值”；例如显式 `categorical` 的颜色列 `01/02` 会原样保留，不会数值化。`datetime_formats` 是允许日期格式的白名单，缺省支持 ISO 日期/时间。不会给无时区时间自行附加时区。
- `labels` 改轴标题，`units` 给指定字段单位，`title` 为总标题。未知单位保持未知，不猜测。

### 清洗口径

- `missing_tokens`：对象，键为原始单元格 token，值为缺失原因。默认空白、`NA`、`N/A`、`NaN`、`null` 仅为通用缺失；`ND`/`<...`/`-999` 必须按字典显式配置。
- `outlier_fields`：需要 IQR 检查的数值列，显式列表优先（空列表表示不检查），每列必须存在且推断/配置类型为 `numeric`，否则明确失败。未写时默认仅检查实际 **y + 数值 x + 数值 color**，不检查无关数值列，也不把这些无关列数值化。多字段按配置/解析顺序依次排除，后续字段的 IQR 只使用仍可入图的行；生成器与独立核验器采用相同口径。`outlier_policy=flag`（默认）保留，`exclude` 是显式排除。
- `duplicate_policy=keep|keep_first|error`：默认保留并标记完全重复；`duplicate_keys` 可另指定键，冲突键只标记，不擅自去重。
- `filters`：`{column, op, value}`，支持 `eq/ne/in/not_in/is_null/not_null/gt/ge/lt/le`。规则、命中数与被排除源行完整保存。
- `category_overflow=facet|top_n|error`，`max_categories=12`。默认分面保留全部；`top_n` 需显式 `top_n`，未画类别另表记录。

### 图与统计

- `intent=distribution`：直方图；横轴标题和单位始终来自被测量的 y/value 字段，纵轴为 Count，配置的分类 x/group 不会被错写为测量轴。`chart=box` 可改分组箱线，分组箱体与 comparison 箱线采用相同的水平错位、宽度和系列颜色。`bins` 可为正整数或显式数值边界。
- `intent=comparison`：自动选均值点；`chart=bar/point/box`。`statistic=mean/median/identity`。`show_raw=true` 可显示确定性的水平错位原始点，不用随机 jitter。
- `error.type=sd/sem/ci95_normal/none`。若每行已是汇总值，用 `statistic=identity` 和 `error.type=provided`、`provided_lower/provided_upper` 列；两列表示相对中心的非负下/上误差。箱线图与 identity 趋势不套用误差线；这类组合会明确失败，需改选点/柱或聚合趋势，避免图注声称画了实际不存在的误差。
- `intent=correlation`：散点；`color` 为数值列时产生真实色标和范围，为分类列时复用分组/分面编码并保留全部类别与行，不产生连续色标。Pearson/Spearman 仅对成对完整记录实算，不做显著性推断。
- `intent=trend`：日期或有序数值 x，数值 y；按 x 稳定排序，缺失不插值。`statistic=identity` 保留每行，否则按 x/group 聚合，可配误差。
- `significance` 仅登记外部已给的 p 值与比较端点。分组形式 `{x,group1,group2,p_value,label}`；无分组形式 `{x1,x2,p_value,label}`。引擎不自动做假设检验。
- `scale_bar={axis,value,unit,label}` 只按明确输入绘制；对数轴不支持数据长度比例尺，会失败。
- `x_scale/y_scale=linear/log`；log 要求相应入图值全部大于 0。

### 导出与可读性

`export` 支持 `width_mm`（默认 89）、`height_mm`、`dpi`（默认且最低 300）、`min_font_pt`（默认 7，最低 6）、`font_family`、`svg_fonttype`（none/path）、`color_map`（连续色标，默认 viridis）。Matplotlib 写出的 CSS `px` 按 `1px=72/96pt` 解释；生成器把所有 Matplotlib/显式面板字号按 `96/72` 缩放后导出，因此 7pt 文本实际序列化为约 9.333px，而非只有 5.25pt 的 7px。内部与独立报告均读取实际 SVG 单位并换算后检查物理字号。输出使用固定元数据、固定哈希盐和确定性类别/形状顺序；不在核心产物写当前时间或机器绝对路径。

## 输出与独立核验

`element_map.json` 中每个 mark 含 `svg_id`、panel、角色、源行和值；轴含实际刻度/范围。`verify.py` 不导入生成器，重新读取源数据，重算比较统计/趋势/直方图/散点关系，解析 SVG XML 的文本、路径/use 几何，并从轴脊位置反算期望坐标。comparison 与 distribution 的箱体都会独立核对源行身份、n/min/q1/median/q3/max、按类别与系列推导的错位 x，以及 SVG 箱体的 x 范围、宽度和 q1/q3 几何；箱线是合法主图元，不会被覆盖检查误判为缺少主图。PNG 用 Pillow 读取像素尺寸与 DPI 元数据。只有数值、映射、几何和导出规格一致才通过。

`result_contract.py` 与生成器/核验器共享描述符安全的契约遍历：支持字段描述符列表、嵌套 `properties/fields` 和数组 `items`，不会把 `name/key/type/description/items/required` 等元数据误当结果字段。数组子字段用 `figures[].svg` 这类只用于校验的路径表示。所有声明字段均须保留，声明类型会实际检查；成功结果不得含必需字段的 null/占位值，诚实的 failed/partial 数值结果可用 null 表示不可得。

管线默认通过独立子进程把核验报告写入输出目录并在最终结果中引用；外部复验可另写工作目录，不能覆盖已有报告。第二次运行须换全新输出目录；比较核心文件 SHA-256。失败、异常、限制见 `run_log.json` 和 `result.json`，不能用成功状态掩盖。

## 维护与限制

- 修改代码后必须跑公开 synthetic 正常/异常/重复性测试，并记录环境、命令和真实结果。
- 本 Skill 不自动进行实验设计、因果推断或统计检验选择；CI95_NORMAL 是明确标记的正态近似，不是任意场景的默认最优区间。
- XLSX 公式以缓存值读取；无缓存公式会作为缺失/异常报告，不求值。SQLite 仅只读查询，不治理权限。
- SVG 文本模式便于审计但非字体嵌入；轮廓化可嵌入字形但牺牲文本检索，两种模式都应检查目标出版社要求。
- 本地测试不能证明官方固定案例、隐藏测试、公平 A/B 或分数。
