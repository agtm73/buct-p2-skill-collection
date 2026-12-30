# plan.json 与编辑操作

`plan.json` 是 Agent 的科学判断与确定性装配之间的接口。`prepare` 生成草稿；Agent 应结合 `source-text.txt` 校正；`finish` 读取校正稿，但不会替 Agent 编造证据。

## 顶层字段

- `case_id`：原样案例标识，不要改。
- `mode`：`create` / `edit` / `adapt`。
- `audience`、`time_minutes`、`requested_slide_count`、`language`、`source_preservation`：当案约束。
- `source`：实际来源、页数、文本后端与 SHA-256，只读。
- `template` / `starting_deck`：运行时真实文件及哈希，只读。
- `figures`：PDF 区域资产的图号、页码、图注、裁切坐标、变换和哈希。
- `slides`：可校正的页级叙事。
- `operations`：编辑/适配工单，仅作用于指定页。

## slides[]

每页字段：

| 字段 | 约束 |
|---|---|
| `index` | 从 1 连续的讲述顺序 |
| `kind` | `title` / `content` / `figure` / `table` / `chart`；编辑回读稿另有 `existing` |
| `role` | `title` / `question` / `method` / `result` / `limitations` / `conclusion` |
| `title` | 一句主张，建议不超过 110 字符；不是目录词 |
| `claim` | 本页唯一主张，事实与原文一致 |
| `bullets` | 支撑同一主张的短语，不引入第二主张 |
| `evidence` | 每个交付页至少一条；论文证据为 `{type:source_quote,page,section,quote}`，保留起始稿内容为 `{type:source_only,source:starting_deck,source_slide,quote}`；图表页另有 `figure` |
| `time_seconds` | 必须为有限正数（字符串和布尔值不合法），全稿之和等于原始请求 `time_minutes`；修改页序后重新分配 |
| `notes` | 过渡、解释和追问回源，不复述可见页面 |
| `asset_id` | 图/位图表页必填，且必须在 `figures` 中真实可用 |
| `degraded` | 缺图文字证据页为 `true`，并保留 `requested_kind` 与原因 |

`source_quote.quote` 必须是指定原文页中连续存在的文字（空白可规范化），不能只写语义相近的转述。页面可以压缩表达，但引文本身不可改写。编辑准备阶段会为每个起始稿页面生成显式 `source_only` 证据并回查实际 starting deck；它只证明保留内容的来源，不冒充论文支持。成功的科学文本操作会追加自己的 `source_quote`，最终 plan 与 `content_map.claim` 从成品正文同步。

## 原生可编辑重绘

只有源数据明确时才使用：

```json
{
  "kind": "chart",
  "data": {
    "categories": ["reference", "follow-up"],
    "series": [{"name": "Yield (%)", "values": [42, 55]}]
  },
  "evidence": [{"page": 3, "section": "results", "quote": "The follow-up synthetic condition reached 55% yield."}]
}
```

数值必须由 Agent 在原页逐项核对；以上只是公开合成结构示例，不是从任何位图估读的规则。原生表使用 `data.rows`，第一行为表头，所有行等长。不要把“看起来接近”的像素位置转换为数据。

## 缺图降级

无法取得真实 PDF 区域或源图时：改为 `kind: content`，保留可核验的文字主张与证据，设置 `degraded: true`、`requested_kind`、`requested_asset_id` 和 `degradation_reason`。不得添加空矩形、“图待补”占位框或虚构曲线；最终状态必须为 `partial`。

## 编辑 operations[]

页码为 1 起。一个操作可组合同页的多个局部字段：

```json
{
  "slide": 2,
  "old": "42%",
  "new": "55%",
  "title": "可选的新标题",
  "notes": "新的过渡与追问说明",
  "reason": "为什么改",
  "evidence": [{"page": 3, "section": "results", "quote": "The follow-up synthetic condition reached 55% yield."}]
}
```

支持：

- `old` + `new`：局部文本替换；找不到时记错误，不重建该页；
- `title`：仅标题槽；
- `claim`/`body` + `bullets`：仅正文槽；槽位不足时记异常，不强制叠框；
- `notes`/`speaker_notes`：仅备注；
- `action: insert_figure` + `figure: "Figure 1"`：插入已抽取且哈希匹配的真实资产。

`source_preservation` 为 full-source/启用时，凡是修改科学正文或标题的操作必须带非空 `evidence[]`，且每条引文会在指定源页独立回查。缺失、空列表、非列表、畸形 anchor、页码/引文不回查均在任何文本变更前拒绝整个内容操作，分别记录 `source_preservation_evidence_missing` / `_empty` / `_malformed` / `_unverified`。`old`+`new` 的新替换文本还必须出现在本操作自己的已验证引文中，不能用同页无关引文替代；带单位数字必须保留兼容单位，55% 不能支撑 55 GPa。仅修改讲稿或插入带溯源的真实图不要求额外论文引文，其保留文本仍使用显式 source-only 页级证据。

不支持的操作明确降级。编辑不静默增删页；未改页及 master/layout/theme 必须保持。`change-log.json` 记录每页前后 XML/备注哈希和操作原因，`versions/rollback.pptx` 保留原始起始稿。成品数字只在本页已验证证据所关联的论文页或 source-only 起始稿页中回查；带单位 token 需要兼容单位，不以全论文同数值替代。单位别名匹配不是单位换算，也不证明科学语义。
