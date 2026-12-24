# 清洗工单核对模板

仅登记实际案例给出的要求；本模板不是默认业务规则。

| workorder item | exact requested action | in-scope fields / metrics | evidence locator | required output_contract field | acceptance check |
|---|---|---|---|---|---|
|  |  |  |  |  |  |

## 人工确认队列

| record id / source row | field | raw value | detected issue | why automation cannot decide | decision needed | status |
|---|---|---|---|---|---|---|
|  |  |  |  |  |  | pending |

## 禁止事项复核

- [ ] 未把公开聚合表当作原始实验个体数据。
- [ ] 未计算或暗示总体参数、显著性或代表性。
- [ ] 未用均值、中位数、0、LOD/2 等填补无效或缺失源值。
- [ ] 未仅凭相似文本删除记录；主键冲突按工单处理或保留待审。
- [ ] 未自动猜测乱码、日期格式、时区或未知单位。
- [ ] 原始快照、逐字段动作、异常与人工确认均已保留。
