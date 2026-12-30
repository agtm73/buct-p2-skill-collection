# SUBMISSION

## 好任务

论文转学术汇报的真实难点是“重排论证而保留证据”：页面需要一个可讲的主张，而不是摘要段落；数字、图号、图注和单位必须能回到原文；图表必须真实可见而非占位框；讲稿要补充过渡与解释；局部修改不能破坏其他页或母版，迭代后还应能说明改动并回退。该问题直接对应组会、开题、中期、答辩和项目评审中的高频返工与事实错配，值得做成可运行、可复核的 Skill。

## 好作品

本作品以可编辑 `plan.json` 分隔 Agent 的科学判断和确定性机械装配。管线读取当前 `case.json`、`material.json`、`artifacts/slide-workorder.json` 及真实论文/PPTX，先保存 plan 和诚实 early result，再完成建稿与独立回读。新建路径继承实际模板 master/layout/theme 和占位符；编辑路径直接打开实际 starting deck，只修改指定页，记录原因、逐页 XML/备注哈希与版本，并保留逐字节回退副本。

图表不再使用“Figure N 图框”：PDF 区域被真实裁出、记录图号/页码/图注/坐标/哈希并等比插入；有明确源数据时可生成原生 chart/table。无法提取时保留真实文字证据页并标记 degraded/partial，不画空框、不猜曲线。最终检查从成品重新读取页数、备注、数字、证据、图片媒体、主题/版式、溢出风险和 Open XML；只有真实可读、PPTX/PDF 页数匹配且逐页 PNG 存在并非空白的导出才进入结果。渲染优先 LibreOffice/soffice，Windows 上可回退到已注册 `PowerPoint.Application` COM，并如实区分 WPS Office 与 Microsoft PowerPoint。

```bash
python scripts/academic_slides.py run --input-root /input --work /app/work --out /app/output
# 或 prepare -> Agent 校正 /app/work/plan.json -> finish
```

公开 `case_id,status,editable_source,export_artifact,content_map,compliance_checks,exceptions` 始终保留，实际扩展契约字段动态补齐；未知字段为 `null` 并明确记录，不靠模糊名称猜值。脚本不自动安装依赖、不覆盖既有输出，致命失败返回非零。

## 好效果

当前 focused v2 全量本地合成回归记录见 `work/VALIDATION_V2.md` 与 `work/v2_fixes_20261230_02/validation-results.json`，最终 **122/122 项通过，0 项失败**。验证采用程序生成的最小合成论文 PDF、带可识别 master/theme 的模板和四页起始 PPTX，覆盖新建与局部编辑、真实 PDF 图插入及媒体哈希、原生可编辑 chart 与工作簿、备注回读、页数约束、逐页 diff、未改页保持、逐字节回退、动态契约、文本源缺图、缺模板、显式 fake renderer 故障、fatal finish、重复运行确定性和输出冲突非零退出。v2 新增空/畸形/未核验证据在文本变更前拒绝、同页无关引文与单位不匹配替换拒绝、证据关联页的数字+单位检查、每个交付编辑页的页级证据、最终正文与 `content_map.claim` 同步、source-only 显式类型，以及非法/非正数/总时长不一致的结构化 partial 回归。

本机未发现 LibreOffice/soffice，最终实测 COM 回退的真实实现为 **WPS Office**。新建 6 页和编辑 4 页均真实导出 PDF 与逐页非空白 PNG，编辑稿为 `complete`，含故意未知契约字段的新建稿保持 `partial`；显式 WPS 的文本源缺图稿也真实渲染但保持 `partial`。历史 WPS 87/87 与更早 80/80 记录分别保留在 `work/VALIDATION_WPS.md`、`work/VALIDATION.md`，未改写为当前结果。

这些只证明本地合成软件行为，不是三个官方案例或隐藏案例结果，不是基础 Agent 对照、公平 A/B 或官方分数，也不等于 Microsoft PowerPoint 或 LibreOffice 的兼容性证明。数字+单位及替换—引文绑定是确定性词法/页码检查，不证明因果、测量对象或科学语义；单位别名兼容不等于自动单位换算。source-only 只追溯起始稿，不伪装成论文支持。代表页目检不扩展为全平台、全字体或复杂对象保证；没有真实渲染器时仍为 SKIP，科学叙事质量、复杂模板和字体替换仍需在目标环境复核。
