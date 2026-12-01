"""Backtest of the *technical* score, with an explicit no-look-ahead contract.

At bar t the score uses only bars <= t (rolling/ewm indicators are causal).
The forward return is used only for evaluation after the fact, never as an
input to the score.

Caveat: overlapping forward windows are not independent; this is a sanity
check, not a strategy performance claim.  The universe is today's universe,
so survivorship bias remains and is disclosed.
"""
from __future__ import annotations

from pathlib import Path

import numpy as np
import pandas as pd

from .indicators import macd, rsi, sma


def technical_score_series(
    bars: pd.DataFrame,
    index_bars: pd.DataFrame,
    forward_days: int = 20,
) -> pd.DataFrame:
    df = bars.sort_values("date").reset_index(drop=True).copy()
    idx = (
        index_bars.sort_values("date").reset_index(drop=True)[["date", "close"]]
        .rename(columns={"close": "idx_close"})
    )
    df = df.merge(idx, on="date", how="left")
    df["idx_close"] = df["idx_close"].ffill()

    close = df["close"]
    ma20, ma60 = sma(close, 20), sma(close, 60)
    r = rsi(close, 14)
    _, _, hist = macd(close)
    ret20 = close.pct_change(20)
    rs20 = ret20 - df["idx_close"].pct_change(20)
    vol_ratio = df["volume"] / df["volume"].rolling(20).mean()

    score = pd.Series(0.0, index=df.index)
    score += np.select(
        [(close > ma20) & (ma20 > ma60), (close < ma20) & (ma20 < ma60)],
        [25, 0],
        default=12,
    )
    score += np.where(close > ma20, 10, 0)
    score += np.where(close > ma60, 8, 0)
    score += np.select(
        [
            (r >= 45) & (r <= 65),
            (r >= 35) & (r < 45),
            (r >= 30) & (r < 35),
            (r > 65) & (r <= 75),
            r > 75,
            r < 30,
        ],
        [15, 8, 5, 5, 0, 3],
        default=0,
    )
    score += np.where(hist > 0, 12, 0)
    score += np.where(ret20 > 0, 10, 0)
    score += np.where(rs20 > 0, 10, 0)
    score += np.select(
        [(vol_ratio >= 1) & (vol_ratio <= 2), (vol_ratio >= 0.7) & (vol_ratio < 1), vol_ratio > 2.5],
        [5, 3, -3],
        default=0,
    )
    df["score"] = score.clip(0, 100)
    # Evaluation only: the score above never sees this.
    df["fwd"] = close.shift(-forward_days) / close - 1
    return df


def run_backtest(
    bars_by_symbol: dict[str, pd.DataFrame],
    index_bars: pd.DataFrame,
    forward_days: int = 20,
) -> pd.DataFrame:
    frames = []
    for sym, bars in bars_by_symbol.items():
        d = technical_score_series(bars, index_bars, forward_days=forward_days)
        d["symbol"] = sym
        frames.append(d[["date", "symbol", "score", "fwd"]])
    if not frames:
        return pd.DataFrame()
    all_df = pd.concat(frames, ignore_index=True).dropna(subset=["score", "fwd"])
    all_df["bucket"] = pd.cut(
        all_df["score"], bins=[-1, 40, 55, 70, 100],
        labels=["<40", "40-55", "55-70", ">70"],
    )
    out = (
        all_df.groupby("bucket", observed=True)
        .agg(
            n=("fwd", "size"),
            avg_fwd=("fwd", "mean"),
            median_fwd=("fwd", "median"),
            win_rate=("fwd", lambda s: float((s > 0).mean())),
        )
        .reset_index()
    )
    out["avg_fwd"] = out["avg_fwd"].map(lambda x: f"{x*100:+.2f}%")
    out["median_fwd"] = out["median_fwd"].map(lambda x: f"{x*100:+.2f}%")
    out["win_rate"] = out["win_rate"].map(lambda x: f"{x*100:.1f}%")
    return out


def write_backtest_report(stats: pd.DataFrame, out_path: str | Path, forward_days: int = 20) -> Path:
    out = Path(out_path)
    out.parent.mkdir(parents=True, exist_ok=True)
    lines = [
        "# 技术评分回测校验",
        "",
        f"> 只验证技术分与未来 {forward_days} 日收益的关系；不含基本面/逻辑分。"
        "信号只用 t 日及以前的数据，未来收益只用于评估。"
        f"{forward_days} 日窗口重叠，统计不独立；universe 为当前票池，仍有幸存者偏差。仅作 sanity check。",
        "",
        f"| 分数区间 | 样本数 | 未来{forward_days}日均值 | 中位数 | 胜率 |",
        "|---|---:|---:|---:|---:|",
    ]
    for _, row in stats.iterrows():
        lines.append(
            f"| {row['bucket']} | {row['n']} | {row['avg_fwd']} | {row['median_fwd']} | {row['win_rate']} |"
        )
    lines += [
        "",
        "## 怎么读",
        "",
        "- 高分组的未来收益/胜率明显高于低分组，说明技术分有区分度。",
        "- 如果差别不大，说明技术分只能做“位置参考”，不能单独作为买卖依据。",
        "- 真正的选股仍应结合基本面、逻辑、估值和组合重叠。",
        "",
        "## 防未来函数",
        "",
        "- 每个交易日的分数只用当日及以前的 OHLCV 计算（rolling/ewm 均为因果）。",
        "- `close.shift(-forward_days)` 只用于评估，不进入评分。",
        "- `tests/test_no_lookahead.py` 用“截断到 t 日重算”的方式验证这一点。",
        "",
    ]
    out.write_text("\n".join(lines), encoding="utf-8")
    return out
