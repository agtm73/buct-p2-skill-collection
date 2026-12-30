#!/usr/bin/env python3
"""Deterministic statistical primitives using only NumPy and the standard library.

All tests are two-sided unless explicitly named otherwise.  The module avoids
optional SciPy imports so the same work order runs in a minimal scientific-Python
environment.  Approximations and small-sample limits are returned as metadata.
"""
from __future__ import annotations

import math
from collections import defaultdict
from statistics import NormalDist

import numpy as np


NORMAL = NormalDist()
EPS = 1e-15


def _betacf(a: float, b: float, x: float) -> float:
    """Continued fraction for the incomplete beta function."""
    qab, qap, qam = a + b, a + 1.0, a - 1.0
    c = 1.0
    d = 1.0 - qab * x / qap
    if abs(d) < 1e-300:
        d = 1e-300
    d = 1.0 / d
    h = d
    for m in range(1, 301):
        m2 = 2 * m
        aa = m * (b - m) * x / ((qam + m2) * (a + m2))
        d = 1.0 + aa * d
        if abs(d) < 1e-300:
            d = 1e-300
        c = 1.0 + aa / c
        if abs(c) < 1e-300:
            c = 1e-300
        d = 1.0 / d
        h *= d * c
        aa = -(a + m) * (qab + m) * x / ((a + m2) * (qap + m2))
        d = 1.0 + aa * d
        if abs(d) < 1e-300:
            d = 1e-300
        c = 1.0 + aa / c
        if abs(c) < 1e-300:
            c = 1e-300
        d = 1.0 / d
        delta = d * c
        h *= delta
        if abs(delta - 1.0) < 3e-14:
            return h
    raise ArithmeticError("incomplete beta continued fraction did not converge")


def ibeta(a: float, b: float, x: float) -> float:
    """Regularized incomplete beta I_x(a,b)."""
    if x <= 0.0:
        return 0.0
    if x >= 1.0:
        return 1.0
    front = math.exp(
        math.lgamma(a + b) - math.lgamma(a) - math.lgamma(b)
        + a * math.log(x) + b * math.log1p(-x)
    )
    if x < (a + 1.0) / (a + b + 2.0):
        value = front * _betacf(a, b, x) / a
    else:
        value = 1.0 - front * _betacf(b, a, 1.0 - x) / b
    return min(1.0, max(0.0, value))


def _gammainc_q(a: float, x: float) -> float:
    """Regularized upper incomplete gamma Q(a,x)."""
    if x < 0.0 or a <= 0.0:
        raise ValueError("invalid gamma arguments")
    if x == 0.0:
        return 1.0
    if x < a + 1.0:
        ap = a
        total = 1.0 / a
        delta = total
        for _ in range(1000):
            ap += 1.0
            delta *= x / ap
            total += delta
            if abs(delta) < abs(total) * 3e-14:
                break
        else:
            raise ArithmeticError("gamma series did not converge")
        p = total * math.exp(-x + a * math.log(x) - math.lgamma(a))
        return min(1.0, max(0.0, 1.0 - p))
    b = x + 1.0 - a
    c = 1e300
    d = 1.0 / b
    h = d
    for i in range(1, 1000):
        an = -i * (i - a)
        b += 2.0
        d = an * d + b
        if abs(d) < 1e-300:
            d = 1e-300
        c = b + an / c
        if abs(c) < 1e-300:
            c = 1e-300
        d = 1.0 / d
        delta = d * c
        h *= delta
        if abs(delta - 1.0) < 3e-14:
            q = math.exp(-x + a * math.log(x) - math.lgamma(a)) * h
            return min(1.0, max(0.0, q))
    raise ArithmeticError("gamma continued fraction did not converge")


def chi2_sf(x: float, df: float) -> float:
    return _gammainc_q(df / 2.0, x / 2.0)


def t_cdf(t: float, df: float) -> float:
    if df <= 0.0:
        raise ValueError("t degrees of freedom must be positive")
    x = df / (df + t * t)
    tail = 0.5 * ibeta(df / 2.0, 0.5, x)
    return 1.0 - tail if t >= 0.0 else tail


def t_sf_abs(t: float, df: float) -> float:
    """Two-sided t tail from the direct symmetric incomplete-beta identity."""
    if df <= 0.0:
        raise ValueError("t degrees of freedom must be positive")
    return ibeta(df / 2.0, 0.5, df / (df + t * t))


def t_ppf(p: float, df: float) -> float:
    if not 0.0 < p < 1.0:
        raise ValueError("t quantile probability must be in (0,1)")
    if p == 0.5:
        return 0.0
    lo, hi = -1.0, 1.0
    while t_cdf(lo, df) > p:
        lo *= 2.0
    while t_cdf(hi, df) < p:
        hi *= 2.0
    for _ in range(100):
        mid = (lo + hi) / 2.0
        if t_cdf(mid, df) < p:
            lo = mid
        else:
            hi = mid
    return (lo + hi) / 2.0


def f_sf(f: float, df1: float, df2: float) -> float:
    if f < 0.0 or df1 <= 0.0 or df2 <= 0.0:
        raise ValueError("invalid F statistic or degrees of freedom")
    if f == 0.0:
        return 1.0
    return ibeta(df2 / 2.0, df1 / 2.0, df2 / (df2 + df1 * f))


def mean(values) -> float:
    values = list(values)
    return math.fsum(values) / len(values)


def variance(values) -> float:
    values = list(values)
    if len(values) < 2:
        raise ValueError("sample variance requires at least two values")
    center = mean(values)
    return math.fsum((x - center) ** 2 for x in values) / (len(values) - 1)


def quantile(values, probability: float) -> float:
    ordered = sorted(float(x) for x in values)
    if not ordered:
        raise ValueError("quantile of empty input")
    position = (len(ordered) - 1) * probability
    lower = int(math.floor(position))
    upper = int(math.ceil(position))
    fraction = position - lower
    return ordered[lower] * (1.0 - fraction) + ordered[upper] * fraction


def median(values) -> float:
    return quantile(values, 0.5)


def skewness(values) -> float | None:
    values = list(values)
    n = len(values)
    if n < 3:
        return None
    sd = math.sqrt(variance(values))
    if sd == 0.0:
        return None
    center = mean(values)
    return n / ((n - 1) * (n - 2)) * math.fsum(((x - center) / sd) ** 3 for x in values)


def describe(values, alpha: float = 0.05) -> dict:
    values = [float(x) for x in values]
    n = len(values)
    if n < 2:
        raise ValueError("description with confidence interval requires n >= 2")
    avg = mean(values)
    sd = math.sqrt(variance(values))
    se = sd / math.sqrt(n)
    critical = t_ppf(1.0 - alpha / 2.0, n - 1)
    return {
        "n": n,
        "mean": avg,
        "sample_sd": sd,
        "sample_variance": sd * sd,
        "standard_error_mean": se,
        "mean_ci": {
            "confidence_level": 1.0 - alpha,
            "lower": avg - critical * se,
            "upper": avg + critical * se,
            "method": "Student t interval for a mean; approximate if the population is non-normal",
            "df": n - 1,
        },
        "median": median(values),
        "q1_linear": quantile(values, 0.25),
        "q3_linear": quantile(values, 0.75),
        "minimum": min(values),
        "maximum": max(values),
        "adjusted_fisher_pearson_skewness": skewness(values),
    }


def normaltest(values, alpha: float = 0.05) -> dict:
    """D'Agostino-Pearson K^2 normality test (n >= 8)."""
    values = [float(x) for x in values]
    n = len(values)
    base = {"method": "D'Agostino-Pearson K-squared", "n": n, "alpha": alpha}
    if n < 8:
        return {**base, "status": "unavailable", "statistic": None, "p_value": None,
                "reason": "D'Agostino-Pearson normality test requires n >= 8; do not treat unavailable as normal"}
    center = mean(values)
    deviations = [x - center for x in values]
    scale = max(abs(x) for x in deviations)
    if scale == 0.0:
        return {**base, "status": "zero_variance", "statistic": None, "p_value": None,
                "reason": "normality is undefined for a constant sample"}
    deviations = [x / scale for x in deviations]
    m2 = math.fsum(x * x for x in deviations) / n
    m3 = math.fsum(x ** 3 for x in deviations) / n
    m4 = math.fsum(x ** 4 for x in deviations) / n
    b1 = m3 / (m2 ** 1.5)
    y = b1 * math.sqrt(((n + 1) * (n + 3)) / (6.0 * (n - 2)))
    beta2 = 3.0 * (n * n + 27 * n - 70) * (n + 1) * (n + 3) / ((n - 2) * (n + 5) * (n + 7) * (n + 9))
    w2 = -1.0 + math.sqrt(2.0 * (beta2 - 1.0))
    delta = 1.0 / math.sqrt(0.5 * math.log(w2))
    alpha_s = math.sqrt(2.0 / (w2 - 1.0))
    z_skew = delta * math.asinh(y / alpha_s)
    b2 = m4 / (m2 * m2)
    expected = 3.0 * (n - 1) / (n + 1)
    var = 24.0 * n * (n - 2) * (n - 3) / ((n + 1) ** 2 * (n + 3) * (n + 5))
    x = (b2 - expected) / math.sqrt(var)
    sqrt_beta1 = 6.0 * (n * n - 5 * n + 2) / ((n + 7) * (n + 9)) * math.sqrt(
        6.0 * (n + 3) * (n + 5) / (n * (n - 2) * (n - 3))
    )
    a = 6.0 + 8.0 / sqrt_beta1 * (2.0 / sqrt_beta1 + math.sqrt(1.0 + 4.0 / (sqrt_beta1 ** 2)))
    denominator = 1.0 + x * math.sqrt(2.0 / (a - 4.0))
    if denominator == 0.0:
        return {**base, "status": "unavailable", "statistic": None, "p_value": None,
                "reason": "kurtosis transform is singular"}
    term2 = math.copysign((abs((1.0 - 2.0 / a) / denominator)) ** (1.0 / 3.0), denominator)
    z_kurt = ((1.0 - 2.0 / (9.0 * a)) - term2) / math.sqrt(2.0 / (9.0 * a))
    statistic = z_skew * z_skew + z_kurt * z_kurt
    p_value = math.exp(-statistic / 2.0)  # chi-square with two degrees of freedom
    return {**base, "status": "computed", "statistic": statistic, "p_value": p_value,
            "skewness_z": z_skew, "kurtosis_z": z_kurt,
            "interpretation": "p <= alpha selects a non-parametric fallback under the declared decision rule; p > alpha is not proof of normality"}


def rankdata(values) -> list[float]:
    ordered = sorted((float(value), index) for index, value in enumerate(values))
    ranks = [0.0] * len(values)
    start = 0
    while start < len(ordered):
        end = start + 1
        while end < len(ordered) and ordered[end][0] == ordered[start][0]:
            end += 1
        average_rank = (start + 1 + end) / 2.0
        for position in range(start, end):
            ranks[ordered[position][1]] = average_rank
        start = end
    return ranks


def _tie_counts(values) -> list[int]:
    ordered = sorted(float(x) for x in values)
    counts = []
    start = 0
    while start < len(ordered):
        end = start + 1
        while end < len(ordered) and ordered[end] == ordered[start]:
            end += 1
        if end - start > 1:
            counts.append(end - start)
        start = end
    return counts


def levene(samples, alpha: float = 0.05) -> dict:
    """Brown-Forsythe (median-centered Levene) test."""
    samples = [list(map(float, sample)) for sample in samples]
    transformed = []
    for sample in samples:
        center = median(sample)
        transformed.append([abs(x - center) for x in sample])
    result = anova_oneway(transformed, include_effect=False)
    result.update({"method": "Brown-Forsythe median-centered Levene test", "alpha": alpha,
                   "interpretation": "p <= alpha selects unequal-variance methods under the declared decision rule"})
    return result


def _hedges_independent(x, y, alpha: float) -> dict:
    n1, n2 = len(x), len(y)
    df = n1 + n2 - 2
    if n1 > 1 and n2 > 1:
        sp = math.sqrt(((n1 - 1) * variance(x) + (n2 - 1) * variance(y)) / df)
    else:
        sp = float("nan")
    if sp == 0.0 or not math.isfinite(sp):
        return {"name": "Hedges g (pooled SD)", "value": None, "ci": None,
                "reason": "pooled standard deviation is zero or unavailable"}
    d = (mean(x) - mean(y)) / sp
    correction = 1.0 - 3.0 / (4.0 * df - 1.0)
    g = correction * d
    se = math.sqrt((n1 + n2) / (n1 * n2) + g * g / (2.0 * df))
    z = NORMAL.inv_cdf(1.0 - alpha / 2.0)
    return {"name": "Hedges g (pooled SD, small-sample corrected)",
            "value": g,
            "ci": {"lower": g - z * se, "upper": g + z * se,
                   "confidence_level": 1.0 - alpha, "method": "normal approximation to Hedges g standard error"},
            "direction": "positive means first group > second group"}


def t_test_independent(x, y, equal_var: bool, alpha: float = 0.05) -> dict:
    x, y = list(map(float, x)), list(map(float, y))
    n1, n2 = len(x), len(y)
    v1, v2 = variance(x), variance(y)
    difference = mean(x) - mean(y)
    if equal_var:
        df = n1 + n2 - 2
        pooled = ((n1 - 1) * v1 + (n2 - 1) * v2) / df
        se = math.sqrt(pooled * (1.0 / n1 + 1.0 / n2))
        method = "Student independent-samples t test (equal variances)"
    else:
        se = math.sqrt(v1 / n1 + v2 / n2)
        df = (v1 / n1 + v2 / n2) ** 2 / ((v1 / n1) ** 2 / (n1 - 1) + (v2 / n2) ** 2 / (n2 - 1))
        method = "Welch independent-samples t test (unequal variances)"
    if se == 0.0:
        raise ValueError("independent t standard error is zero")
    statistic = difference / se
    critical = t_ppf(1.0 - alpha / 2.0, df)
    return {"method": method, "statistic_name": "t", "statistic": statistic, "df": df,
            "p_value": t_sf_abs(statistic, df), "estimate_name": "mean(first) - mean(second)",
            "estimate": difference,
            "estimate_ci": {"lower": difference - critical * se, "upper": difference + critical * se,
                            "confidence_level": 1.0 - alpha, "method": "t interval for mean difference"},
            "effect_size": _hedges_independent(x, y, alpha)}


def _u_distribution(n1: int, n2: int) -> dict[int, int]:
    table = [[defaultdict(int) for _ in range(n2 + 1)] for _ in range(n1 + 1)]
    table[0][0][0] = 1
    for a in range(n1 + 1):
        for b in range(n2 + 1):
            for u, count in list(table[a][b].items()):
                if a < n1:
                    table[a + 1][b][u + b] += count
                if b < n2:
                    table[a][b + 1][u] += count
    return dict(table[n1][n2])


def _distribution_cdf(distribution: dict, value: float) -> float:
    total = math.fsum(distribution.values())
    return math.fsum(count for key, count in distribution.items() if key <= value + 1e-12) / total


def _lower_rank_cut(distribution: dict, alpha: float) -> int | None:
    candidates = [key for key in sorted(distribution) if _distribution_cdf(distribution, key) <= alpha / 2.0 + 1e-15]
    # No nonrandomized equal-tailed distribution-free interval can attain the
    # nominal level when even rank zero has too much tail mass.
    return int(max(candidates)) if candidates else None


def mann_whitney(x, y, alpha: float = 0.05) -> dict:
    x, y = list(map(float, x)), list(map(float, y))
    n1, n2 = len(x), len(y)
    combined = x + y
    ranks = rankdata(combined)
    u1 = math.fsum(ranks[:n1]) - n1 * (n1 + 1) / 2.0
    expected = n1 * n2 / 2.0
    ties = _tie_counts(combined)
    exact = not ties and max(n1, n2) <= 8
    distribution = None
    if exact:
        distribution = _u_distribution(n1, n2)
        p_lower = _distribution_cdf(distribution, u1)
        p_upper = _distribution_cdf(distribution, u1 - 1)
        p_value = min(1.0, 2.0 * min(p_lower, 1.0 - p_upper))
        p_method = "exact conditional enumeration of U; no ties; two-sided doubled smaller tail"
        variance_u = n1 * n2 * (n1 + n2 + 1) / 12.0
    else:
        n = n1 + n2
        tie_term = math.fsum(t ** 3 - t for t in ties)
        variance_u = n1 * n2 / 12.0 * ((n + 1.0) - tie_term / (n * (n - 1.0)))
        if variance_u <= 0.0:
            raise ValueError("Mann-Whitney rank variance is zero")
        continuity = 0.5 * (1.0 if u1 > expected else -1.0 if u1 < expected else 0.0)
        z = (u1 - expected - continuity) / math.sqrt(variance_u)
        p_value = min(1.0, 2.0 * NORMAL.cdf(-abs(z)))
        p_method = "normal approximation with tie and continuity correction"
    effect = 2.0 * u1 / (n1 * n2) - 1.0
    zcrit = NORMAL.inv_cdf(1.0 - alpha / 2.0)
    effect_se = math.sqrt(4.0 * variance_u / (n1 * n1 * n2 * n2))
    differences = sorted(a - b for a in x for b in y)
    m = len(differences)
    ci_reason = None
    achieved_confidence = None
    if exact:
        cut = _lower_rank_cut(distribution, alpha)
        ci_method = "distribution-free inversion of exact Mann-Whitney U (no ties)"
        if cut is not None:
            achieved_confidence = 1.0 - 2.0 * _distribution_cdf(distribution, cut)
    else:
        cut = max(0, int(math.floor(expected - zcrit * math.sqrt(variance_u) - 0.5)))
        ci_method = "approximate distribution-free inversion of tie-corrected Mann-Whitney U"
    if cut is None:
        estimate_ci = None
        ci_reason = "No nonrandomized equal-tailed exact Mann-Whitney interval attains the requested confidence level at this sample size."
    else:
        lower = differences[min(cut, m - 1)]
        upper = differences[max(0, m - 1 - cut)]
        estimate_ci = {"lower": lower, "upper": upper, "confidence_level": 1.0 - alpha, "method": ci_method}
        if achieved_confidence is not None:
            estimate_ci["achieved_confidence_level"] = achieved_confidence
    return {"method": "Mann-Whitney U rank-sum test", "statistic_name": "U (first group)",
            "statistic": u1, "df": None, "p_value": p_value, "p_method": p_method,
            "estimate_name": "Hodges-Lehmann shift: median of all pairwise first-second differences",
            "estimate": median(differences),
            "estimate_ci": estimate_ci, "estimate_ci_reason": ci_reason,
            "effect_size": {"name": "rank-biserial correlation", "value": effect,
                            "ci": {"lower": max(-1.0, effect - zcrit * effect_se),
                                   "upper": min(1.0, effect + zcrit * effect_se),
                                   "confidence_level": 1.0 - alpha,
                                   "method": "approximate null-based standard error; interpret cautiously with ties or small samples"},
                            "direction": "positive means first group tends to exceed second group"}}


def paired_t(differences, alpha: float = 0.05) -> dict:
    differences = list(map(float, differences))
    n = len(differences)
    avg = mean(differences)
    sd = math.sqrt(variance(differences))
    se = sd / math.sqrt(n)
    if se == 0.0:
        raise ValueError("paired differences have zero variance")
    df = n - 1
    statistic = avg / se
    critical = t_ppf(1.0 - alpha / 2.0, df)
    correction = 1.0 - 3.0 / (4.0 * df - 1.0)
    g = correction * avg / sd
    effect_se = math.sqrt(1.0 / n + g * g / (2.0 * df))
    z = NORMAL.inv_cdf(1.0 - alpha / 2.0)
    return {"method": "paired-samples t test on first-minus-second differences",
            "statistic_name": "t", "statistic": statistic, "df": df, "p_value": t_sf_abs(statistic, df),
            "estimate_name": "mean paired difference (first - second)", "estimate": avg,
            "estimate_ci": {"lower": avg - critical * se, "upper": avg + critical * se,
                            "confidence_level": 1.0 - alpha, "method": "paired t interval"},
            "effect_size": {"name": "Hedges g_z (SD of paired differences)",
                            "value": g,
                            "ci": {"lower": g - z * effect_se, "upper": g + z * effect_se,
                                   "confidence_level": 1.0 - alpha, "method": "normal approximation to g_z standard error"},
                            "direction": "positive means first condition > second condition"}}


def _signed_rank_distribution(scaled_ranks: list[int]) -> dict[int, int]:
    distribution = {0: 1}
    for rank in scaled_ranks:
        updated = defaultdict(int)
        for total, count in distribution.items():
            updated[total] += count
            updated[total + rank] += count
        distribution = dict(updated)
    return distribution


def wilcoxon_signed(differences, alpha: float = 0.05) -> dict:
    differences = [float(x) for x in differences if float(x) != 0.0]
    n = len(differences)
    if n < 2:
        raise ValueError("Wilcoxon signed-rank requires at least two non-zero paired differences")
    ranks = rankdata([abs(x) for x in differences])
    w_plus = math.fsum(rank for rank, value in zip(ranks, differences) if value > 0)
    total_rank = n * (n + 1) / 2.0
    w_minus = total_rank - w_plus
    expected = total_rank / 2.0
    ties = _tie_counts([abs(x) for x in differences])
    exact = n <= 25
    scaled_ranks = [int(round(2 * rank)) for rank in ranks]
    distribution = _signed_rank_distribution(scaled_ranks) if exact else None
    observed_scaled = int(round(2 * w_plus))
    if exact:
        lower_tail = _distribution_cdf(distribution, observed_scaled)
        upper_tail = 1.0 - _distribution_cdf(distribution, observed_scaled - 1)
        p_value = min(1.0, 2.0 * min(lower_tail, upper_tail))
        p_method = "exact sign enumeration of signed ranks, including averaged tied ranks"
        variance_w = total_rank * (2 * n + 1) / 24.0 - math.fsum(t ** 3 - t for t in ties) / 48.0
    else:
        variance_w = total_rank * (2 * n + 1) / 24.0 - math.fsum(t ** 3 - t for t in ties) / 48.0
        continuity = 0.5 * (1.0 if w_plus > expected else -1.0 if w_plus < expected else 0.0)
        z = (w_plus - expected - continuity) / math.sqrt(variance_w)
        p_value = min(1.0, 2.0 * NORMAL.cdf(-abs(z)))
        p_method = "normal approximation with tie and continuity correction"
    effect = (w_plus - w_minus) / total_rank
    effect_se = math.sqrt(4.0 * variance_w / (total_rank * total_rank))
    zcrit = NORMAL.inv_cdf(1.0 - alpha / 2.0)
    walsh = sorted((differences[i] + differences[j]) / 2.0 for i in range(n) for j in range(i, n))
    m = len(walsh)
    ci_reason = None
    achieved_confidence = None
    raw_cut = _lower_rank_cut(distribution, alpha) if exact else max(0, int(math.floor(expected - zcrit * math.sqrt(variance_w) - 0.5)))
    if raw_cut is None:
        estimate_ci = None
        ci_reason = "No nonrandomized equal-tailed exact Wilcoxon interval attains the requested confidence level at this nonzero-sample size."
        ci_method = "exact signed-rank inversion unavailable at requested confidence"
    else:
        cut = int(raw_cut / 2) if exact else raw_cut
        lower_index = min(cut, m - 1)
        upper_index = max(0, m - 1 - cut)
        if exact and not ties:
            # c is the largest unscaled signed-rank total whose lower CDF is <=
            # alpha/2. Select zero-based Walsh indices c and m-1-c.
            ci_method = "distribution-free inversion of exact Wilcoxon signed-rank statistic"
            achieved_confidence = 1.0 - 2.0 * _distribution_cdf(distribution, raw_cut)
        elif exact:
            ci_method = "exact signed-rank cut with averaged ties; Walsh interval is approximate under ties"
        else:
            ci_method = "approximate distribution-free inversion of signed-rank statistic"
        estimate_ci = {"lower": walsh[lower_index], "upper": walsh[upper_index],
                       "confidence_level": 1.0 - alpha, "method": ci_method}
        if achieved_confidence is not None:
            estimate_ci["achieved_confidence_level"] = achieved_confidence
    return {"method": "Wilcoxon signed-rank test on non-zero paired differences",
            "statistic_name": "W+ (zero differences omitted)", "statistic": w_plus, "df": None,
            "p_value": p_value, "p_method": p_method, "n_nonzero": n,
            "estimate_name": "Hodges-Lehmann pseudomedian of Walsh averages", "estimate": median(walsh),
            "estimate_ci": estimate_ci, "estimate_ci_reason": ci_reason,
            "effect_size": {"name": "matched-pairs rank-biserial correlation", "value": effect,
                            "ci": {"lower": max(-1.0, effect - zcrit * effect_se),
                                   "upper": min(1.0, effect + zcrit * effect_se),
                                   "confidence_level": 1.0 - alpha,
                                   "method": "approximate null-based standard error; interpret cautiously"},
                            "direction": "positive means positive first-minus-second differences dominate"}}


def anova_oneway(samples, include_effect: bool = True) -> dict:
    samples = [list(map(float, sample)) for sample in samples]
    k = len(samples)
    n_total = sum(len(sample) for sample in samples)
    if k < 2 or n_total <= k:
        raise ValueError("one-way ANOVA needs at least two groups and positive residual df")
    grand = math.fsum(math.fsum(sample) for sample in samples) / n_total
    ss_between = math.fsum(len(sample) * (mean(sample) - grand) ** 2 for sample in samples)
    ss_within = math.fsum(math.fsum((value - mean(sample)) ** 2 for value in sample) for sample in samples)
    df1, df2 = k - 1, n_total - k
    if ss_within <= 0.0:
        return {"status": "unavailable", "method": "one-way ANOVA", "statistic": None,
                "p_value": None, "df": [df1, df2], "reason": "within-group sum of squares is zero"}
    ms_between, ms_within = ss_between / df1, ss_within / df2
    statistic = ms_between / ms_within
    result = {"status": "computed", "method": "ordinary one-way ANOVA", "statistic_name": "F",
              "statistic": statistic, "df": [df1, df2], "p_value": f_sf(statistic, df1, df2),
              "ss_between": ss_between, "ss_within": ss_within}
    if include_effect:
        ss_total = ss_between + ss_within
        eta = ss_between / ss_total if ss_total > 0.0 else None
        omega = (ss_between - df1 * ms_within) / (ss_total + ms_within) if ss_total > 0.0 else None
        result["effect_sizes"] = [
            {"name": "eta squared", "value": eta, "ci": None,
             "reason": "noncentral-F effect-size interval is not implemented in this dependency-minimal first version"},
            {"name": "omega squared", "value": omega, "ci": None,
             "reason": "omega-squared interval is not implemented; negative estimates are retained rather than truncated"},
        ]
    return result


def welch_anova(samples, alpha: float = 0.05) -> dict:
    samples = [list(map(float, sample)) for sample in samples]
    k = len(samples)
    sizes = [len(sample) for sample in samples]
    variances = [variance(sample) for sample in samples]
    if any(v <= 0.0 for v in variances) or any(n < 2 for n in sizes):
        raise ValueError("Welch ANOVA requires positive variance and n >= 2 in every group")
    weights = [n / v for n, v in zip(sizes, variances)]
    sum_weights = math.fsum(weights)
    weighted_mean = math.fsum(w * mean(sample) for w, sample in zip(weights, samples)) / sum_weights
    numerator = math.fsum(w * (mean(sample) - weighted_mean) ** 2 for w, sample in zip(weights, samples)) / (k - 1)
    correction_sum = math.fsum((1.0 - w / sum_weights) ** 2 / (n - 1) for w, n in zip(weights, sizes))
    correction = 1.0 + 2.0 * (k - 2) / (k * k - 1.0) * correction_sum
    statistic = numerator / correction
    df2 = (k * k - 1.0) / (3.0 * correction_sum)
    df1 = k - 1.0
    ordinary = anova_oneway(samples)
    return {"method": "Welch heteroscedastic one-way ANOVA", "statistic_name": "F",
            "statistic": statistic, "df": [df1, df2], "p_value": f_sf(statistic, df1, df2),
            "effect_sizes": [{"name": "ordinary eta squared (descriptive; not the Welch test estimand)",
                              "value": ordinary["effect_sizes"][0]["value"], "ci": None,
                              "reason": "a Welch-consistent eta-squared interval is not implemented"}]}


def kruskal(samples) -> dict:
    samples = [list(map(float, sample)) for sample in samples]
    combined = [value for sample in samples for value in sample]
    n_total = len(combined)
    ranks = rankdata(combined)
    rank_sums = []
    start = 0
    for sample in samples:
        rank_sums.append(math.fsum(ranks[start:start + len(sample)]))
        start += len(sample)
    statistic = 12.0 / (n_total * (n_total + 1.0)) * math.fsum(r * r / len(sample) for r, sample in zip(rank_sums, samples)) - 3.0 * (n_total + 1.0)
    tie_sum = math.fsum(t ** 3 - t for t in _tie_counts(combined))
    correction = 1.0 - tie_sum / (n_total ** 3 - n_total)
    if correction <= 0.0:
        raise ValueError("Kruskal-Wallis tie correction is zero")
    statistic /= correction
    df = len(samples) - 1.0
    epsilon = (statistic - df) / (n_total - len(samples))
    return {"method": "Kruskal-Wallis rank test with tie correction", "statistic_name": "H",
            "statistic": statistic, "df": df, "p_value": chi2_sf(statistic, df),
            "tie_correction": correction,
            "effect_sizes": [{"name": "epsilon squared (rank based)", "value": epsilon, "ci": None,
                              "reason": "a deterministic distribution-free interval for epsilon squared is not implemented; negative values are retained"}]}


def repeated_anova(matrix, alpha: float = 0.05) -> dict:
    """Single-factor repeated-measures ANOVA with Greenhouse-Geisser correction."""
    array = np.asarray(matrix, dtype=float)
    n, k = array.shape
    if n < 2 or k < 3:
        raise ValueError("repeated-measures ANOVA requires n >= 2 and at least three conditions")
    grand = float(array.mean())
    subject_means = array.mean(axis=1)
    condition_means = array.mean(axis=0)
    ss_total = float(np.sum((array - grand) ** 2))
    ss_subject = float(k * np.sum((subject_means - grand) ** 2))
    ss_condition = float(n * np.sum((condition_means - grand) ** 2))
    ss_error = ss_total - ss_subject - ss_condition
    if ss_error <= max(1e-14, 1e-12 * ss_total):
        raise ValueError("repeated-measures residual variance is zero")
    df1, df2 = k - 1.0, (n - 1.0) * (k - 1.0)
    statistic = (ss_condition / df1) / (ss_error / df2)
    covariance = np.cov(array, rowvar=False, ddof=1)
    centering = np.eye(k) - np.ones((k, k)) / k
    centered = centering @ covariance @ centering
    trace = float(np.trace(centered))
    denominator = (k - 1.0) * float(np.trace(centered @ centered))
    if denominator <= 0.0:
        raise ValueError("Greenhouse-Geisser covariance denominator is zero")
    epsilon = min(1.0, max(1.0 / (k - 1.0), trace * trace / denominator))
    corrected_df = [epsilon * df1, epsilon * df2]
    partial_eta = ss_condition / (ss_condition + ss_error)
    generalized_eta = ss_condition / ss_total if ss_total > 0.0 else None
    return {"method": "one-factor repeated-measures ANOVA with Greenhouse-Geisser corrected p value",
            "statistic_name": "F", "statistic": statistic,
            "df_uncorrected": [df1, df2], "df": corrected_df,
            "greenhouse_geisser_epsilon": epsilon,
            "sphericity_note": "Mauchly testing is not used; the Greenhouse-Geisser correction is reported for every multi-condition repeated-measures ANOVA",
            "p_value": f_sf(statistic, corrected_df[0], corrected_df[1]),
            "ss_condition": ss_condition, "ss_subject": ss_subject, "ss_error": ss_error,
            "effect_sizes": [
                {"name": "partial eta squared", "value": partial_eta, "ci": None,
                 "reason": "repeated-measures noncentral-F interval is not implemented"},
                {"name": "generalized eta squared (single within-subject factor)", "value": generalized_eta, "ci": None,
                 "reason": "repeated-measures effect interval is not implemented"},
            ]}


def friedman(matrix) -> dict:
    array = np.asarray(matrix, dtype=float)
    n, k = array.shape
    if n < 2 or k < 3:
        raise ValueError("Friedman test requires n >= 2 and at least three conditions")
    ranks = np.asarray([rankdata(row.tolist()) for row in array], dtype=float)
    rank_sums = ranks.sum(axis=0)
    statistic = 12.0 / (n * k * (k + 1.0)) * float(np.sum(rank_sums ** 2)) - 3.0 * n * (k + 1.0)
    tie_sum = math.fsum(math.fsum(t ** 3 - t for t in _tie_counts(row.tolist())) for row in array)
    correction = 1.0 - tie_sum / (n * (k ** 3 - k))
    if correction <= 0.0:
        raise ValueError("Friedman tie correction is zero")
    statistic /= correction
    df = k - 1.0
    kendall = statistic / (n * (k - 1.0))
    return {"method": "Friedman repeated-measures rank test with within-row tie correction",
            "statistic_name": "chi-square", "statistic": statistic, "df": df,
            "p_value": chi2_sf(statistic, df), "tie_correction": correction,
            "effect_sizes": [{"name": "Kendall W", "value": kendall, "ci": None,
                              "reason": "a deterministic interval for Kendall W is not implemented"}]}


def holm_adjust(comparisons: list[dict]) -> list[dict]:
    """Add Holm family-wise adjusted p values, retaining original list order."""
    m = len(comparisons)
    order = sorted(range(m), key=lambda index: (comparisons[index]["p_value_raw"], index))
    running = 0.0
    for rank, index in enumerate(order):
        adjusted = min(1.0, (m - rank) * comparisons[index]["p_value_raw"])
        running = max(running, adjusted)
        comparisons[index]["p_value_holm"] = running
    for item in comparisons:
        item["multiplicity"] = {"method": "Holm step-down family-wise error control", "family_size": m}
    return comparisons
