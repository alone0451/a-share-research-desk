"""Portfolio-level risk and data-quality snapshot for the dashboard."""
from __future__ import annotations

from datetime import datetime
from pathlib import Path

from .config import load_config
from .data import fetch_quotes
from .screener import sector_hint
from .strategy_lab import active_strategy

ROOT = Path(__file__).resolve().parent.parent
CACHE = ROOT / "data" / "cache"


def _cache_exists(kind: str, symbol: str) -> bool:
    if kind == "fund":
        return (CACHE / f"fund_hist_{symbol}.json").exists()
    return (CACHE / f"news_{symbol}.json").exists()


def build_risk(config_path: str | Path | None = None) -> dict:
    cfg = load_config(config_path) if config_path else load_config()
    positions = {s: p for s, p in cfg.portfolio.positions.items() if p.quantity > 0}
    quotes = fetch_quotes(list(positions.keys())) if positions else {}
    rows = []
    total_mv = 0.0
    total_cost = 0.0
    for sym, pos in positions.items():
        q = quotes.get(sym)
        price = q.price if q and q.price > 0 else pos.cost
        mv = pos.quantity * price
        cost = pos.quantity * pos.cost
        total_mv += mv
        total_cost += cost
        rows.append({
            "symbol": sym, "name": getattr(q, "name", sym), "price": round(price, 2),
            "quantity": pos.quantity, "cost": pos.cost, "market_value": round(mv, 2),
            "pnl": round(mv - cost, 2),
            "pnl_pct": round((mv - cost) / cost, 4) if cost else None,
            "change_pct": getattr(q, "change_pct", None),
            "sector": sector_hint(getattr(q, "name", sym)),
        })
    total_value = total_mv + max(0.0, cfg.portfolio.capital_wan * 10000 - total_mv) if cfg.portfolio.cash_mode == "auto" else total_mv + cfg.portfolio.cash_wan * 10000
    for r in rows:
        r["weight"] = round(r["market_value"] / total_value, 4) if total_value else 0.0
    rows.sort(key=lambda x: x["market_value"], reverse=True)
    max_weight = rows[0]["weight"] if rows else 0.0
    top3 = sum(r["weight"] for r in rows[:3])
    sectors: dict[str, float] = {}
    for r in rows:
        sectors[r["sector"]] = sectors.get(r["sector"], 0.0) + r["weight"]
    max_sector = max(sectors.values()) if sectors else 0.0
    cash = cfg.portfolio.capital_wan * 10000 - total_mv if cfg.portfolio.cash_mode == "auto" else cfg.portfolio.cash_wan * 10000

    quote_ok = bool(positions) and all(quotes.get(s) is not None for s in positions)
    quote_times = [getattr(quotes[s], "time", "") for s in positions if quotes.get(s)]
    fund_ok = bool(positions) and all(_cache_exists("fund", s) for s in positions)
    news_ok = bool(positions) and any(_cache_exists("news", s) for s in positions)
    st = active_strategy()

    warnings = []
    if not positions:
        warnings.append("当前空仓；组合风险为 0，但无法评估持仓集中度。")
    if max_weight > 0.35:
        warnings.append(f"单票最大 {max_weight:.0%}，超过 35% 集中度阈值。")
    if top3 > 0.60:
        warnings.append(f"前三大持仓合计 {top3:.0%}，集中度偏高。")
    if max_sector > 0.50:
        warnings.append(f"行业最大暴露 {max_sector:.0%}，超过 50%。")
    if cash < 0:
        warnings.append("自动现金为负：持仓市值超过总资金，请检查总资金/持仓是否填全。")
    if positions and not quote_ok:
        warnings.append("部分持仓缺少实时行情，今日买入结论应降级。")
    if positions and not fund_ok:
        warnings.append("部分持仓缺少 PIT 财报缓存，基本面分数可能不完整。")
    if not st:
        warnings.append("当前未启用策略，K线/看盘没有 B/S 信号。")

    quality = 100
    if positions:
        quality -= 0 if quote_ok else 25
        quality -= 0 if fund_ok else 15
        quality -= 0 if news_ok else 10
    quality -= 0 if st else 10
    quality = max(0, min(100, quality))
    return {
        "as_of": datetime.now().isoformat(timespec="seconds"),
        "positions": rows,
        "total_value": round(total_value, 2),
        "market_value": round(total_mv, 2),
        "cash": round(cash, 2),
        "pnl": round(total_mv - total_cost, 2),
        "max_weight": round(max_weight, 4),
        "top3_weight": round(top3, 4),
        "max_sector": round(max_sector, 4),
        "sectors": {k: round(v, 4) for k, v in sorted(sectors.items(), key=lambda x: -x[1])},
        "data_quality": {
            "score": quality,
            "quote": "ok" if quote_ok else ("missing" if positions else "empty"),
            "quote_time": quote_times[0] if quote_times else None,
            "fundamentals": "ok" if fund_ok else ("missing" if positions else "empty"),
            "news": "ok" if news_ok else ("missing" if positions else "empty"),
            "strategy": (st or {}).get("name") if st else None,
        },
        "warnings": warnings,
        "core_ok": (quote_ok if positions else True) and fund_ok if positions else True,
    }
