"""PORTFOLIO: sizing, correlation and risk of what you hold, using your CovarianceMatrix package.

Inputs are yours: positions (shares), cash, and optionally a candidate name at a trial weight.
Returns are monthly total returns from the same Yahoo price history the Overview tab uses.
covariance_matrix.analytics.analyze_returns supplies the covariance / correlation matrices and the
per-name downside metrics (downside deviation, VaR / CVaR, drawdowns); this module adds the
portfolio maths on top:

  portfolio vol         sqrt(w' S w) x sqrt(12)              (cash: zero variance, zero weight in S)
  risk contribution     w_i (S w)_i / (w' S w)               sums to 100% of risk
  beta                  cov(portfolio, SPY) / var(SPY)
  diversification ratio sum(w_i sigma_i) / sigma_p          1 = no diversification benefit
  effective N           1 / sum(w_i^2) over stock weights
  weighted upside       sum(w_i x (your price target / price - 1)), cash at 0
Nothing here recommends a size; it shows what a size does.
"""
from __future__ import annotations

import math

import numpy as np
import pandas as pd

BENCH = "SPY"


def monthly_returns(daily: dict[str, float]) -> pd.Series:
    if not daily:
        return pd.Series(dtype=float)
    s = pd.Series(daily, dtype=float)
    s.index = pd.to_datetime(s.index)
    m = s.sort_index().resample("ME").last()
    return m.pct_change().dropna()


def returns_frame(series: dict[str, dict[str, float]], years: int = 5) -> pd.DataFrame:
    df = pd.DataFrame({k: monthly_returns(v) for k, v in series.items() if v})
    if df.empty:
        return df
    cutoff = df.index.max() - pd.DateOffset(years=years)
    return df[df.index > cutoff]


def weights(positions: list[dict], prices: dict[str, float | None], cash: float = 0.0) -> tuple[dict, float]:
    """{ticker: weight of total incl. cash}, total value. Positions without a price are skipped."""
    vals = {p["ticker"]: (p.get("shares") or 0) * prices[p["ticker"]] for p in positions
            if prices.get(p["ticker"]) and p.get("shares")}
    total = sum(vals.values()) + (cash or 0)
    return ({k: v / total for k, v in vals.items()} if total else {}), total


def analyse(rets: pd.DataFrame, w: dict[str, float], targets: dict[str, float | None] | None = None,
            prices: dict | None = None, min_obs: int = 24) -> dict:
    from covariance_matrix.analytics import analyze_returns

    names = [k for k in w if k in rets.columns]
    out = {"names": names, "notes": [], "weights": w}
    missing = [k for k in w if k not in rets.columns]
    if missing:
        out["notes"].append(f"No price history for {', '.join(missing)}: left out of the risk numbers.")
    cols = names + ([BENCH] if BENCH in rets.columns and BENCH not in names else [])
    if len(names) < 1:
        out["notes"].append("Add positions to see portfolio risk.")
        return out
    res = analyze_returns(rets[cols], missing_data_method="listwise", min_observations=min_obs)
    out["warnings"] = res.warnings
    out["observations"] = len(res.returns)
    out["correlation"] = res.correlation.loc[names, names]
    out["downside"] = res.downside_metrics
    S = res.covariance.loc[names, names].to_numpy(dtype=float)
    wv = np.array([w[k] for k in names])
    var = float(wv @ S @ wv)
    sig = math.sqrt(var) if var > 0 else 0.0
    out["vol"] = sig * math.sqrt(12)
    vols = np.sqrt(np.diag(S))
    out["rc"] = {k: (wv[i] * (S @ wv)[i] / var) if var else None for i, k in enumerate(names)}
    out["div_ratio"] = float(wv @ vols) / sig if sig else None
    sw = sum(w[k] for k in names)
    out["eff_n"] = 1 / sum((w[k] / sw) ** 2 for k in names) if sw else None
    out["stock_weight"] = sw
    port = res.returns[names].to_numpy(dtype=float) @ wv
    out["port_returns"] = pd.Series(port, index=res.returns.index)
    if BENCH in res.returns.columns:
        b = res.returns[BENCH].to_numpy(dtype=float)
        out["beta"] = float(np.cov(port, b, ddof=1)[0, 1] / np.var(b, ddof=1)) if np.var(b) > 0 else None
        out["corr_bench"] = float(np.corrcoef(port, b)[0, 1])
        out["bench_vol"] = float(np.std(b, ddof=1) * math.sqrt(12))
    downside = np.minimum(port, 0)
    out["downside_dev"] = float(np.sqrt(np.mean(downside ** 2)) * math.sqrt(12))
    wealth = np.cumprod(1 + port)
    out["max_dd"] = float((wealth / np.maximum.accumulate(wealth) - 1).min())
    if targets and prices:
        ups = {k: (targets[k] / prices[k] - 1) for k in w if targets.get(k) and prices.get(k)}
        out["upside"] = ups
        out["weighted_upside"] = sum(w[k] * u for k, u in ups.items())
        out["upside_covered"] = sum(w[k] for k in ups)
    return out


def with_candidate(w: dict[str, float], cand: str, trial: float) -> dict[str, float]:
    """Add a candidate at a trial weight, scaling everything else (cash included) down pro rata."""
    scaled = {k: v * (1 - trial) for k, v in w.items() if k != cand}
    scaled[cand] = trial + w.get(cand, 0) * (1 - trial)
    return scaled
