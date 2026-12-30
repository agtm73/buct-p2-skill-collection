# 统计方法与口径

## 数据和清洗

- CSV 严格 UTF-8-SIG 解码和矩形行检查；JSON 接受对象数组或 `records` 对象数组；SQLite 使用 URI `mode=ro` 和参数化表名存在性检查。
- 只排除必需值/组/配对键缺失、非法或非有限数值，不插补。0 是有效测量。完全重复默认失败，只有显式 `keep_first` 才保留首行。
- 异常按清洗后每组 Q1/Q3（线性分位数）的 1.5×IQR 栅栏识别。默认只标记，显式 `exclude` 才排除。
- 配对按真实被试/区组键完整案例重组。每对每条件必须恰一条；冲突失败，不完整对排除并记录。
- 每组至少 n=2、每组方差大于 0；关键成对差值零方差失败。输入行数必须等于分析行数加排除行数。

## 描述和假设诊断

SD/方差分母为 n−1，均值的区间为 Student t 区间。非正态总体下标为近似。偏度为调整 Fisher–Pearson 样本偏度。

正态性使用 D'Agostino–Pearson K²（偏度和峰度联合，n≥8，K² 的零分布为 df=2 卡方）。n<8 返回 unavailable，自动选择秩方法。方差齐性为中位数中心 Brown–Forsythe（对组内绝对偏差做一元 ANOVA）。诊断是预设决策规则，不是假设为真的证明。

## 两组

- Student t：合并方差，df=n1+n2−2；估计为第一均值减第二均值及 t 区间。
- Welch t：Welch–Satterthwaite df；估计同上。
- Hedges g：合并 SD 标准化，J=1−3/(4df−1) 小样本校正；区间为显式标注的正态近似标准误区间。
- 配对 t：对第一减第二差值计算，df=n−1；g_z 使用差值 SD 和 J 校正，区间为正态近似。
- Mann–Whitney：平均秩处理 ties。无 ties 且 max(n1,n2)≤8 时动态枚举 U 精确分布；否则 ties+连续性校正正态近似。主要估计为所有第一减第二成对差的中位数（Hodges–Lehmann），区间通过 U 分布反演；无 ties 精确区间另报离散分布的实际覆盖，若样本量无法达到请求水平则为 `null` 并说明原因。效应为 2U/(n1n2)−1。
- Wilcoxon signed-rank：省略零差，n≤25 时枚举符号秩（含平均秩），否则 ties+连续性校正近似。主要估计为 Walsh 平均的伪中位数及符号秩反演区间；无 ties 的精确区间把双倍秩枚举的临界值换回未缩放 Walsh 次序统计坐标，取对称下标 c 与 m−1−c并报告实际覆盖。若精确分布无法达到请求水平则区间为 `null`，ties 分支仍明确标为近似。效应为 (W+−W−)/(W++W−)。
- 秩双列相关区间为近似原假设标准误区间，ties/小样本下谨慎解释，不与参数效应区间混称。

## 多组和多重比较

- 普通 ANOVA：df=(k−1,N−k)，报告 η²=SSB/SST 和 ω²=(SSB−dfB×MSE)/(SST+MSE)，负 ω² 不截断。
- Welch ANOVA：权重 ni/si²，报告校正 F 与近似 df2；普通 η²仅作描述，不冒充 Welch 检验 estimand。
- Kruskal–Wallis：平均秩和 ties 校正，df=k−1；ε²=(H−k+1)/(N−k)，负值不截断。
- 多条件重复测量：被试、条件和残差平方和；Greenhouse–Geisser ε 由双中心化条件协方差矩阵迹计算，校正条件和残差 df 及 p。报告偏 η²和单被试内因素广义 η²。球形性不靠 Mauchly 未拒绝来背书。
- Friedman：每被试内秩、ties 校正，df=k−1；Kendall W=χ²/[n(k−1)]。
- 多组事后做所有两两比较；p 用 Holm 阶梯校正并强制单调，估计和效应区间用 α/m 的 Bonferroni 家族水平。报告原始 p 与 Holm p，不混用。

首版未实现非中心 F 的多组效应区间、Kendall W/ε²区间，以及协变量/混合模型。相应字段为 `null` 和原因，不以 0、点估计或伪造随机模拟替代。

## 分布计算与确定性

标准库实现正则化不完全 beta/gamma、t/F/χ²尾概率、t 分位数二分求根；正态分布使用 `statistics.NormalDist`。双侧 t 尾直接使用对称恒等式 `I_{df/(df+t²)}(df/2,1/2)`，不经过 `1-cdf` 相减，避免大正 t 的消去误差；df=1、t=10^16 的本地独立 Cauchy 闭式核对见 `README.md` 与 `work/final_audit.json`。NumPy 仅用于向量/矩阵与图件刻度。无网络、随机数、并行 reduction 或数据名称分支。`run_manifest.json` 记录真实版本与哈希，不声明未测环境。
