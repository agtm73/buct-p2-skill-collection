# 数据字典记录模板（仅在实际材料缺失时用于登记“未知”，不得代造语义）

| source column | definition / aggregate meaning | type | source unit | target unit | real key? | source sentinel and exact meaning | valid range and inclusivity | allowed values / format | dictionary source locator |
|---|---|---|---|---|---|---|---|---|---|
|  |  |  |  |  |  |  |  |  |  |

## 必须另行记录

- 公开出版物、表号、行/列标题、脚注、聚合层级与转录位置。
- 每个指标不同的单位、检出限、QC 范围；不可把一个指标规则套给另一指标。
- 空白、`ND`、`<LOD`、`-999`、文本 `0` 的原文含义；未知时写 `unclassified_missing`，不得猜测。
- 真实主键来自哪条字典/工单定义；近似键只能生成候选，不等于同一对象。
- 编码修复、单位别名和换算公式的明确来源。无法确认时保留原值并请求人工确认。
