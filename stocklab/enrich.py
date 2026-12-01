"""Enrich an analysis result with free evidence already available locally.

This does NOT change the deterministic score. It only adds evidence blocks for
the report: money flow, sector/market context, key levels and public news.
"""
from __future__ import annotations

from datetime import datetime

from .market import market_overview
from .money import fetch_money_flow
from .public_info import fetch_public_news
from .report_notes import build_notes
from .screener import sector_hint


def _ma(values: list[float], n: int) -> float | None:
    if len(values) < n:
        return None
    return sum(values[-n:]) / n


def _volume_ratio(bars: list[dict]) -> float | None:
    vols = [float(x.get("volume") or 0) for x in bars if x.get("volume")]
    if len(vols) < 6:
        return None
    baseline = sum(vols[-6:-1]) / 5
    if baseline <= 0:
        return None
    return vols[-1] / baseline


def _atr(bars: list[dict], n: int = 14) -> float | None:
    if len(bars) < 2:
        return None
    trs = []
    for i in range(1, len(bars)):
        h, l, pc = float(bars[i]["high"]), float(bars[i]["low"]), float(bars[i - 1]["close"])
        trs.append(max(h - l, abs(h - pc), abs(l - pc)))
    if not trs:
        return None
    return sum(trs[-n:]) / len(trs[-n:])


def market_phase() -> str:
    now = datetime.now()
    if now.weekday() >= 5:
        return "非交易日"
    hm = now.hour * 60 + now.minute
    if hm < 9 * 60 + 15:
        return "盘前"
    if hm < 9 * 60 + 30:
        return "集合竞价"
    if hm < 11 * 60 + 30:
        return "盘中"
    if hm < 13 * 60:
        return "午间"
    if hm < 15 * 60:
        return "盘中"
    return "收盘"


def enrich(symbol: str, result: dict, kline: list[dict]) -> dict:
    name = str(result.get("name") or symbol)
    closes = [float(x.get("close") or 0) for x in kline if x.get("close")]
    highs = [float(x.get("high") or 0) for x in kline if x.get("high")]
    lows = [float(x.get("low") or 0) for x in kline if x.get("low")]
    money = {}
    try:
        money = fetch_money_flow(symbol) or {}
    except Exception:  # noqa: BLE001
        pass
    news = []
    try:
        news = [x.__dict__ for x in fetch_public_news(symbol=symbol, name=name, limit=4)]
    except Exception:  # noqa: BLE001
        pass
    market = {}
    try:
        market = market_overview()
    except Exception:  # noqa: BLE001
        pass
    sector = sector_hint(name)
    sector_row = next(
        (x for x in (market.get("sectors") or []) if x.get("sector") == sector),
        None,
    )
    data = {
        "market_phase": market_phase(),
        "money": money,
        "public_news": news,
        "sector": {
            "name": sector,
            "avg_change": (sector_row or {}).get("avg_change"),
            "stock_change": result.get("change_pct"),
            "relative": (
                round(float(result.get("change_pct") or 0) - float((sector_row or {}).get("avg_change") or 0), 2)
                if sector_row and result.get("change_pct") is not None else None
            ),
        },
        "market": {
            "up": market.get("up"), "down": market.get("down"),
            "limit_up": market.get("limit_up"), "limit_down": market.get("limit_down"),
            "index": market.get("index"),
        },
        "levels": {
            "ma20": round(_ma(closes, 20), 2) if _ma(closes, 20) else None,
            "ma60": round(_ma(closes, 60), 2) if _ma(closes, 60) else None,
            "high20": round(max(highs[-20:]), 2) if len(highs) >= 20 else None,
            "low20": round(min(lows[-20:]), 2) if len(lows) >= 20 else None,
            "high60": round(max(highs[-60:]), 2) if len(highs) >= 60 else None,
            "low60": round(min(lows[-60:]), 2) if len(lows) >= 60 else None,
            "atr14": round(_atr(kline, 14), 2) if _atr(kline, 14) else None,
            "volume_ratio": round(_volume_ratio(kline), 2) if _volume_ratio(kline) else None,
        },
        "coverage": {
            "行情技术": bool(kline),
            "财报": bool((result.get("reports") or {}).get("基本面")),
            "公告": bool(result.get("news")),
            "公开新闻": bool(news),
            "资金流": bool(money),
            "板块": bool(sector_row),
        },
        "note": "免费数据增强：不改变规则评分；缺失项不会伪造。",
    }
    data["notes"] = build_notes(result, kline, data)
    return data
