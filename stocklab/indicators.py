"""Technical indicators and a single-stock snapshot."""
from __future__ import annotations

import math
from dataclasses import dataclass, asdict
from typing import Any

import numpy as np
import pandas as pd


def sma(s: pd.Series, n: int) -> pd.Series:
    return s.rolling(n, min_periods=max(2, n // 2)).mean()


def ema(s: pd.Series, n: int) -> pd.Series:
    return s.ewm(span=n, adjust=False, min_periods=max(2, n // 2)).mean()


def rsi(close: pd.Series, n: int = 14) -> pd.Series:
    delta = close.diff()
    gain = delta.clip(lower=0)
    loss = -delta.clip(upper=0)
    avg_gain = gain.ewm(alpha=1 / n, adjust=False, min_periods=n).mean()
    avg_loss = loss.ewm(alpha=1 / n, adjust=False, min_periods=n).mean()
    rs = avg_gain / avg_loss
    out = 100 - 100 / (1 + rs)
    out = out.mask((avg_loss == 0) & (avg_gain > 0), 100.0)
    out = out.mask((avg_loss == 0) & (avg_gain == 0), 50.0)
    return out


def macd(close: pd.Series, fast: int = 12, slow: int = 26, signal: int = 9):
    dif = ema(close, fast) - ema(close, slow)
    dea = ema(dif, signal)
    hist = (dif - dea) * 2
    return dif, dea, hist


def atr(df: pd.DataFrame, n: int = 14) -> pd.Series:
    prev = df["close"].shift(1)
    tr = pd.concat(
        [
            df["high"] - df["low"],
            (df["high"] - prev).abs(),
            (df["low"] - prev).abs(),
        ],
        axis=1,
    ).max(axis=1)
    return tr.ewm(alpha=1 / n, adjust=False, min_periods=n).mean()


def bollinger(close: pd.Series, n: int = 20, k: float = 2.0):
    mid = sma(close, n)
    std = close.rolling(n, min_periods=max(2, n // 2)).std()
    return mid - k * std, mid, mid + k * std


def _last(series: pd.Series, default: float = float("nan")) -> float:
    try:
        v = float(series.iloc[-1])
        return v if math.isfinite(v) else default
    except Exception:  # noqa: BLE001
        return default


@dataclass
class Snapshot:
    symbol: str
    name: str
    date: str
    close: float
    change_pct: float
    ma5: float
    ma10: float
    ma20: float
    ma60: float
    trend: str
    rsi14: float
    dif: float
    dea: float
    macd_hist: float
    atr14: float
    atr_pct: float
    high20: float
    low20: float
    high60: float
    low60: float
    ret5: float
    ret20: float
    ret60: float
    vol_ratio: float
    vol20: float
    dd60: float
    rs20: float
    boll_upper: float
    boll_lower: float
    pct_b: float
    pe: float
    pb: float
    market_cap: float  # 亿元
    turnover: float
    volume_ratio: float

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


def snapshot(
    bars: pd.DataFrame,
    symbol: str,
    name: str,
    index_bars: pd.DataFrame | None = None,
    quote: Any | None = None,
) -> Snapshot:
    df = bars.copy()
    df = df.sort_values("date").reset_index(drop=True)
    close = df["close"]
    last = float(close.iloc[-1])
    if quote is not None and getattr(quote, "price", 0) and quote.price > 0:
        last = float(quote.price)

    ma5, ma10, ma20, ma60 = (_last(sma(close, n)) for n in (5, 10, 20, 60))
    if last > ma20 > ma60:
        trend = "bull"
    elif last < ma20 < ma60:
        trend = "bear"
    else:
        trend = "range"

    r = _last(rsi(close, 14))
    dif_s, dea_s, hist_s = macd(close)
    a = _last(atr(df, 14))
    atr_pct = a / last if last else float("nan")

    high20 = float(df["high"].tail(20).max())
    low20 = float(df["low"].tail(20).min())
    high60 = float(df["high"].tail(60).max())
    low60 = float(df["low"].tail(60).min())

    def ret(n: int) -> float:
        if len(close) <= n:
            return float("nan")
        return last / float(close.iloc[-1 - n]) - 1

    vol_ratio = float(df["volume"].iloc[-1] / df["volume"].tail(20).mean()) if len(df) >= 20 else float("nan")
    vol20 = float(close.pct_change().tail(20).std() * math.sqrt(252))
    dd60 = last / float(close.tail(60).max()) - 1

    rs20 = float("nan")
    if index_bars is not None and len(index_bars) > 21:
        idx = index_bars.sort_values("date").reset_index(drop=True)
        idx_ret = float(idx["close"].iloc[-1] / idx["close"].iloc[-21] - 1)
        rs20 = ret(20) - idx_ret

    bl, bm, bu = bollinger(close, 20, 2)
    bu, bl = _last(bu), _last(bl)
    pct_b = (last - bl) / (bu - bl) if bu > bl else float("nan")

    def q(attr: str, default: float = float("nan")) -> float:
        return float(getattr(quote, attr, default) or default) if quote else default

    chg = q("change_pct", 0.0)
    if quote is None and len(close) >= 2:
        chg = (last / float(close.iloc[-2]) - 1) * 100

    return Snapshot(
        symbol=symbol,
        name=name,
        date=str(df["date"].iloc[-1].date()),
        close=last,
        change_pct=chg,
        ma5=ma5,
        ma10=ma10,
        ma20=ma20,
        ma60=ma60,
        trend=trend,
        rsi14=r,
        dif=_last(dif_s),
        dea=_last(dea_s),
        macd_hist=_last(hist_s),
        atr14=a,
        atr_pct=atr_pct,
        high20=high20,
        low20=low20,
        high60=high60,
        low60=low60,
        ret5=ret(5),
        ret20=ret(20),
        ret60=ret(60),
        vol_ratio=vol_ratio,
        vol20=vol20,
        dd60=dd60,
        rs20=rs20,
        boll_upper=bu,
        boll_lower=bl,
        pct_b=pct_b,
        pe=q("pe"),
        pb=q("pb"),
        market_cap=q("total_cap"),
        turnover=q("turnover"),
        volume_ratio=q("volume_ratio"),
    )
