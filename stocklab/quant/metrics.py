from __future__ import annotations

import math

import numpy as np
import pandas as pd


def _series(x) -> pd.Series:
    if isinstance(x, pd.DataFrame):
        s = x.set_index("date")["value"] if "value" in x.columns else x.set_index("date").iloc[:, 0]
    else:
        s = x
    s = s.copy()
    s.index = pd.to_datetime(s.index)
    return s.sort_index().dropna()


def perf(equity, benchmark, periods: int = 252) -> dict:
    eq = _series(equity)
    bm = _series(benchmark)
    if len(eq) < 3:
        return {}
    eq = eq / eq.iloc[0]
    bm = bm / bm.iloc[0]
    ret = eq.pct_change().dropna()
    bret = bm.pct_change().dropna()
    joined = pd.concat([ret, bret], axis=1, keys=["s", "b"]).dropna()
    if len(joined) < 2:
        return {}
    s, b = joined["s"], joined["b"]
    n = len(eq)
    cagr = float(eq.iloc[-1] ** (periods / max(1, n - 1)) - 1)
    b_cagr = float(bm.iloc[-1] ** (periods / max(1, n - 1)) - 1)
    vol = float(s.std(ddof=1) * math.sqrt(periods)) if len(s) > 1 else 0.0
    b_vol = float(b.std(ddof=1) * math.sqrt(periods)) if len(b) > 1 else 0.0
    sharpe = float(s.mean() / s.std(ddof=1) * math.sqrt(periods)) if s.std(ddof=1) else 0.0
    dd = eq / eq.cummax() - 1
    mdd = float(dd.min())
    beta = float(np.cov(s, b)[0, 1] / np.var(b, ddof=1)) if np.var(b, ddof=1) else 0.0
    alpha_daily = float(s.mean() - beta * b.mean())
    alpha = float(alpha_daily * periods)
    monthly = eq.resample("ME").last().pct_change().dropna()
    win_month = float((monthly > 0).mean()) if len(monthly) else 0.0
    return {
        "total_return": float(eq.iloc[-1] - 1),
        "cagr": cagr,
        "benchmark_cagr": b_cagr,
        "excess_cagr": cagr - b_cagr,
        "vol": vol,
        "benchmark_vol": b_vol,
        "sharpe": sharpe,
        "max_drawdown": mdd,
        "calmar": float(cagr / abs(mdd)) if mdd else 0.0,
        "alpha": alpha,
        "beta": beta,
        "win_rate_daily": float((s > 0).mean()),
        "win_rate_monthly": win_month,
        "n_days": n,
    }


def oos_split(equity, benchmark, ratio: float = 0.7) -> tuple[dict, dict]:
    eq = _series(equity)
    bm = _series(benchmark)
    idx = int(len(eq) * ratio)
    if idx < 3 or len(eq) - idx < 3:
        return {}, {}
    return (
        perf(eq.iloc[:idx], bm.iloc[:idx]),
        perf(eq.iloc[idx:], bm.iloc[idx:]),
    )


def max_drawdown(equity) -> float:
    eq = _series(equity)
    if eq.empty:
        return 0.0
    return float((eq / eq.cummax() - 1).min())
