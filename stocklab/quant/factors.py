from __future__ import annotations

import math

import numpy as np
import pandas as pd

# Price + point-in-time fundamental factors.  Fundamentals are supplied by the
# caller after filtering on NOTICE_DATE <= asof.
WEIGHTS = {
    "mom20": 0.15,
    "mom60": 0.10,
    "trend20": 0.10,
    "trend60": 0.05,
    "lowvol": 0.15,
    "rev5": 0.05,
    "liq": 0.05,
    "earnings_yield": 0.10,
    "book_to_price": 0.05,
    "quality": 0.10,
    "growth": 0.10,
}


def _annualize_eps(eps: float | None, report_type: str) -> float | None:
    if eps is None:
        return None
    t = report_type or ""
    if "一季" in t:
        return eps * 4
    if "中报" in t or "半年" in t:
        return eps * 2
    if "三季" in t:
        return eps * 4 / 3
    return eps


def compute_factors(bars: pd.DataFrame, asof: pd.Timestamp, fund=None) -> dict[str, float] | None:
    df = bars[bars["date"] <= asof]
    if len(df) < 120:
        return None
    close = df["close"].astype(float)
    vol = df["volume"].astype(float)
    if close.iloc[-1] <= 0:
        return None
    ret = close.pct_change()
    ma20 = close.tail(20).mean()
    ma60 = close.tail(60).mean()
    vol20 = float(ret.tail(20).std() * math.sqrt(252))
    if not np.isfinite(vol20):
        return None
    # Tencent daily volume is in "手" (100 shares); convert to yuan turnover.
    adv20 = float((vol.tail(20) * close.tail(20) * 100).mean())
    f = {
        "mom20": float(close.iloc[-1] / close.iloc[-21] - 1),
        "mom60": float(close.iloc[-1] / close.iloc[-61] - 1),
        "trend20": float(close.iloc[-1] / ma20 - 1) if ma20 else np.nan,
        "trend60": float(close.iloc[-1] / ma60 - 1) if ma60 else np.nan,
        "lowvol": -vol20,
        "rev5": -float(close.iloc[-1] / close.iloc[-6] - 1),
        "adv20": adv20,
        "liq": float(np.log1p(max(0.0, adv20))),
        "earnings_yield": np.nan,
        "book_to_price": np.nan,
        "quality": np.nan,
        "growth": np.nan,
    }
    if any(not np.isfinite(f[k]) for k in ("mom20", "mom60", "trend20", "trend60", "lowvol", "rev5", "liq")):
        return None
    if fund is not None:
        rep = fund.asof(asof)
        if rep is not None:
            price = float(close.iloc[-1])
            eps = _annualize_eps(rep.eps, rep.report_type)
            if eps and eps > 0:
                f["earnings_yield"] = eps / price
            if rep.bps and rep.bps > 0:
                f["book_to_price"] = rep.bps / price
            if rep.roe is not None:
                f["quality"] = rep.roe
            g = [x for x in (rep.revenue_growth, rep.profit_growth) if x is not None]
            if g:
                f["growth"] = float(sum(g) / len(g))
    return f


def _zscore(s: pd.Series) -> pd.Series:
    s = pd.to_numeric(s, errors="coerce").astype(float)
    if s.notna().sum() < 2:
        return pd.Series(0.0, index=s.index)
    lo, hi = s.quantile(0.01), s.quantile(0.99)
    s = s.clip(lo, hi)
    std = s.std(ddof=0)
    if not std or not np.isfinite(std):
        return pd.Series(0.0, index=s.index)
    return ((s - s.mean()) / std).fillna(0.0)


def cross_section(rows: dict[str, dict[str, float]]) -> pd.DataFrame:
    if not rows:
        return pd.DataFrame(columns=["symbol", "composite", "adv20", *WEIGHTS])
    df = pd.DataFrame.from_dict(rows, orient="index")
    df.index.name = "symbol"
    for col in WEIGHTS:
        if col not in df.columns:
            df[col] = np.nan
        df[col] = _zscore(df[col])
    df["composite"] = sum(df[col] * w for col, w in WEIGHTS.items())
    return df.sort_values("composite", ascending=False).reset_index()
