"""Import trade history, rebuild positions and summarize trading behavior."""
from __future__ import annotations

import csv
import io
from collections import defaultdict
from datetime import date, datetime

from .stock_search import resolve as resolve_stock
from .quant.universe import normalize


def _date(v: str) -> date | None:
    s = str(v or "").strip().replace("/", "-").replace(".", "-")
    for fmt in ("%Y-%m-%d", "%Y%m%d", "%Y-%m-%d %H:%M:%S"):
        try:
            return datetime.strptime(s[:19], fmt).date()
        except ValueError:
            pass
    return None


def _side(v: str) -> str | None:
    s = str(v or "").strip().lower()
    if s in ("买入", "买", "buy", "b", "buy_in", "in"):
        return "buy"
    if s in ("卖出", "卖", "sell", "s", "sell_out", "out"):
        return "sell"
    return None


def parse_text(text: str) -> tuple[list[dict], list[str]]:
    text = str(text or "").lstrip("\ufeff")
    rows = list(csv.reader(io.StringIO(text)))
    if not rows:
        return [], ["文件为空"]
    header = [str(x).strip().lower() for x in rows[0]]
    has_header = any(x in ("日期", "date", "代码", "code", "方向", "side", "数量", "qty", "price") for x in header)
    start = 1 if has_header else 0
    idx = {}
    if has_header:
        for i, h in enumerate(header):
            if h in ("日期", "date"): idx["date"] = i
            elif h in ("代码", "code", "股票", "symbol"): idx["code"] = i
            elif h in ("方向", "side", "买卖"): idx["side"] = i
            elif h in ("数量", "qty", "quantity", "股数"): idx["qty"] = i
            elif h in ("价格", "price", "成交价"): idx["price"] = i
            elif h in ("费用", "fee", "手续费"): idx["fee"] = i
    out, errors = [], []
    for n, row in enumerate(rows[start:], start=start + 1):
        if not any(str(x).strip() for x in row):
            continue
        def cell(key, fallback=None):
            if key in idx and idx[key] < len(row):
                return str(row[idx[key]]).strip()
            return str(row[fallback]).strip() if fallback is not None and fallback < len(row) else ""
        dt = _date(cell("date", 0))
        raw_code = cell("code", 1)
        side = _side(cell("side", 2))
        try:
            qty = float(cell("qty", 3))
            price = float(cell("price", 4))
        except ValueError:
            qty = price = 0.0
        if not dt or not side or qty <= 0 or price <= 0:
            errors.append(f"第 {n} 行格式不对"); continue
        found = resolve_stock(raw_code)
        if not found:
            errors.append(f"第 {n} 行无法识别代码：{raw_code}"); continue
        try:
            fee = float(cell("fee", 5) or 0)
        except ValueError:
            fee = 0.0
        out.append({"date": dt.isoformat(), "symbol": found["symbol"], "name": found["name"],
                    "side": side, "qty": qty, "price": price, "fee": max(0.0, fee)})
    out.sort(key=lambda x: x["date"])
    return out, errors


def rebuild(trades: list[dict]) -> dict:
    lots: dict[str, list[dict]] = defaultdict(list)
    closed = []
    realized = 0.0
    for t in sorted(trades, key=lambda x: x["date"]):
        sym, qty, price, side = t["symbol"], float(t["qty"]), float(t["price"]), t["side"]
        if side == "buy":
            lots[sym].append({"qty": qty, "price": price, "date": t["date"], "fee": float(t.get("fee") or 0)})
            continue
        remain = qty
        while remain > 1e-9 and lots[sym]:
            lot = lots[sym][0]
            take = min(remain, lot["qty"])
            pnl = (price - lot["price"]) * take - float(t.get("fee") or 0) * (take / qty)
            days = (date.fromisoformat(t["date"]) - date.fromisoformat(lot["date"])).days
            closed.append({"symbol": sym, "name": t.get("name", sym), "qty": take,
                           "buy": lot["price"], "sell": price, "pnl": round(pnl, 2), "hold_days": days})
            realized += pnl
            lot["qty"] -= take
            remain -= take
            if lot["qty"] <= 1e-9:
                lots[sym].pop(0)
        if remain > 1e-9:
            raise ValueError(f"{sym} 卖出数量超过持仓")
    positions = {}
    for sym, arr in lots.items():
        total_qty = sum(x["qty"] for x in arr)
        if total_qty <= 0:
            continue
        total_cost = sum(x["qty"] * x["price"] for x in arr)
        positions[sym] = {"quantity": round(total_qty, 2), "cost": round(total_cost / total_qty, 3),
                          "name": next((x.get("name") for x in trades if x["symbol"] == sym), sym)}
    wins = [x for x in closed if x["pnl"] > 0]
    losses = [x for x in closed if x["pnl"] < 0]
    avg_hold = sum(x["hold_days"] for x in closed) / len(closed) if closed else 0
    win_rate = len(wins) / len(closed) if closed else 0
    pf = (sum(x["pnl"] for x in wins) / abs(sum(x["pnl"] for x in losses))) if losses and sum(x["pnl"] for x in losses) != 0 else None
    counts = defaultdict(int)
    for t in trades: counts[t["symbol"]] += 1
    style = "短线交易" if avg_hold and avg_hold <= 7 else ("波段交易" if avg_hold and avg_hold <= 60 else "中长期持有")
    if not closed:
        style = "样本不足"
    advice = []
    if not closed:
        advice.append("还没有已平仓交易，先积累样本再判断风格。")
    else:
        if win_rate < 0.4: advice.append("胜率偏低，先减少交易频率，复盘亏损单。")
        if avg_hold <= 7 and realized < 0: advice.append("交易偏频繁，手续费和滑点可能侵蚀收益。")
        if pf is not None and pf < 1: advice.append("盈亏比不足，先控制单笔亏损。")
        if not advice: advice.append("交易节奏相对稳定，继续按纪律执行。")
    if positions and max((v["quantity"] * v["cost"] for v in positions.values()), default=0) > 0:
        total = sum(v["quantity"] * v["cost"] for v in positions.values())
        if total and max(v["quantity"] * v["cost"] for v in positions.values()) / total > 0.5:
            advice.append("持仓集中度偏高，注意单一标的风险。")
    return {
        "positions": positions, "closed": closed[-50:], "realized": round(realized, 2),
        "summary": {
            "trades": len(trades), "buys": sum(1 for t in trades if t["side"] == "buy"),
            "sells": sum(1 for t in trades if t["side"] == "sell"),
            "symbols": len(counts), "avg_hold_days": round(avg_hold, 1),
            "win_rate": round(win_rate, 4), "profit_factor": round(pf, 2) if pf is not None else None,
            "style": style, "advice": advice,
            "most_traded": max(counts.items(), key=lambda x: x[1])[0] if counts else None,
        },
    }
