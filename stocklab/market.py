"""Market breadth, limit-up/down and sector rotation from the cached A-share list."""
from __future__ import annotations

import time
from datetime import datetime
from pathlib import Path

from .screener import fetch_market_snapshot, sector_hint

ROOT = Path(__file__).resolve().parent.parent
_CACHE: dict = {"at": 0.0, "data": None}
_TTL = 60.0


def _limit_pct(symbol: str, name: str) -> float:
    n = (name or "").upper().replace(" ", "")
    if "ST" in n:
        return 5.0
    code = symbol[2:] if symbol.startswith(("sh", "sz", "bj")) else symbol
    if symbol.startswith("bj"):
        return 30.0
    if code.startswith(("300", "301", "688")):
        return 20.0
    return 10.0


def market_overview(force: bool = False) -> dict:
    now = time.time()
    if not force and _CACHE["data"] and now - _CACHE["at"] < _TTL:
        return _CACHE["data"]
    # During the session, a six-hour-old snapshot can be yesterday's close.
    # A-share breadth must be refreshed quickly or it contradicts live indices.
    now_dt = datetime.now()
    hm = now_dt.hour * 60 + now_dt.minute
    trading = now_dt.weekday() < 5 and 9 * 60 + 15 <= hm < 15 * 60 + 5
    max_age = 90 if trading else 1800
    try:
        rows, source = fetch_market_snapshot(
            use_cache=True, offline=False, max_pages=40, max_age_sec=max_age
        )
    except Exception:  # noqa: BLE001
        rows, source = [], "error"
    up = down = flat = 0
    limit_up = limit_down = 0
    sectors: dict[str, dict] = {}
    for r in rows:
        chg = r.change_pct
        if chg is None:
            continue
        if chg > 0:
            up += 1
        elif chg < 0:
            down += 1
        else:
            flat += 1
        lim = _limit_pct(r.symbol, r.name)
        if chg >= lim - 0.2:
            limit_up += 1
        if chg <= -lim + 0.2:
            limit_down += 1
        s = sector_hint(r.name)
        bucket = sectors.setdefault(s, {"count": 0, "sum": 0.0})
        bucket["count"] += 1
        bucket["sum"] += chg
    ranked = [
        {"sector": k, "avg_change": round(v["sum"] / max(1, v["count"]), 2), "count": v["count"]}
        for k, v in sectors.items() if v["count"] >= 2
    ]
    ranked.sort(key=lambda x: x["avg_change"], reverse=True)
    ranked = [x for x in ranked if x["sector"] != "其他"]
    index = None
    try:
        from .data import fetch_quotes
        q = fetch_quotes(["sh000001"]).get("sh000001")
        if q:
            index = {"name": q.name, "close": q.price, "change_pct": q.change_pct,
                     "high": q.high, "low": q.low, "prev_close": q.prev_close}
    except Exception:  # noqa: BLE001
        pass
    data = {
        "as_of": datetime.now().isoformat(timespec="seconds"),
        "source": source,
        "breadth_fresh_seconds": max_age,
        "index": index,
        "total": up + down + flat,
        "up": up, "down": down, "flat": flat,
        "limit_up": limit_up, "limit_down": limit_down,
        "top_sectors": ranked[:5],
        "bottom_sectors": ranked[-3:] if ranked else [],
        "sectors": ranked,
        "auction_note": "09:25 采用腾讯实时竞价快照（价格/竞价量），不是交易所逐笔委托明细。",
    }
    _CACHE.update({"at": now, "data": data})
    return data
