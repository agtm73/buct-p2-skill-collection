# Raster Curve Digitizer

从曲线位图恢复可辨认的估读数据，并生成真正可编辑的 SVG。

## 调用

```bash
python -X utf8 digitize.py IMAGE META_JSON OUTPUT_DIR
```

依赖为 Python 3、numpy 和 Pillow，无外网、无安装步骤、无凭证。入口直接运行，无需生成临时脚本。

## 输入

- PNG 或 JPG 二维折线图/竖棒图；
- `meta.json` 提供坐标轴名称、刻度、类型、范围或像素标定，以及 `series` 的名称、颜色和类型。

优先支持显式 `plot_area`（`left/top/right/bottom`）和刻度 `value/pixel` 对；缺省绘图框时自动检测长轴脊。常见嵌套轴字段和顶层别名均可使用。

## 输出

- `data.csv`：固定 `series,x,y`；
- `figure.svg`：可编辑 `<text>` 和矢量数据对象，无嵌入位图；
- `diagnostics.json`：标定证据、系列覆盖率、线宽/颜色拟合和不确定度；
- `result.json`：实际运行状态。

数据是按像素中心估计的采样结果，不是原始测量记录。短缺口会标记性插值，长缺口不外推；详细规则见 `SKILL.md`。实际合成验证数值见 `SUBMISSION.md`。
