"""User-facing strategy workshop: templates, signals, and portfolio backtest.

This module is deliberately separate from the old factor-lab in quant/.
Users pick a template and a few parameters; the engine produces B/S signals,
a portfolio backtest, and a plain-language verdict.  LLM is not involved.
"""
from __future__ import annotations

import json
import math
import re
import time
from dataclasses import asdict, dataclass, field
from pathlib import Path
from typing import Any

import numpy as np
import pandas as pd

from .indicators import atr, rsi, sma
from .quant.data import load_panel
from .quant.fundamentals import load_histories
from .quant.metrics import oos_split, perf
from .quant.universe import load_universe, normalize

ROOT = Path(__file__).resolve().parent.parent
STRATEGY_DIR = ROOT / "data" / "strategies"
STRATEGY_DIR.mkdir(parents=True, exist_ok=True)


TEMPLATES: dict[str, dict[str, Any]] = {
    "trend": {
        "name": "趋势跟随",
        "category": "趋势",
        "description": "均线多头排列、价格站上快线时买入；跌破快线或止损卖出。适合趋势行情，能拿住。",
        "regimes": ["趋势上涨", "强势"],
        "params": [
            {"key": "fast", "label": "快均线", "default": 20, "min": 5, "max": 60, "step": 5, "unit": "日"},
            {"key": "slow", "label": "慢均线", "default": 60, "min": 20, "max": 120, "step": 10, "unit": "日"},
            {"key": "stop_pct", "label": "止损", "default": 8, "min": 3, "max": 20, "step": 1, "unit": "%"},
            {"key": "max_hold", "label": "最长持有", "default": 60, "min": 10, "max": 180, "step": 10, "unit": "日"},
        ],
    },
    "pullback": {
        "name": "回踩买入",
        "category": "趋势",
        "description": "上升趋势中回踩快线企稳买入；跌破慢线或止损卖出。适合不想追高的人。",
        "regimes": ["趋势上涨", "震荡"],
        "params": [
            {"key": "fast", "label": "快均线", "default": 20, "min": 5, "max": 60, "step": 5, "unit": "日"},
            {"key": "slow", "label": "慢均线", "default": 60, "min": 20, "max": 120, "step": 10, "unit": "日"},
            {"key": "pullback_pct", "label": "回踩幅度", "default": 3, "min": 1, "max": 10, "step": 1, "unit": "%"},
            {"key": "stop_pct", "label": "止损", "default": 8, "min": 3, "max": 20, "step": 1, "unit": "%"},
            {"key": "max_hold", "label": "最长持有", "default": 40, "min": 10, "max": 120, "step": 10, "unit": "日"},
        ],
    },
    "breakout": {
        "name": "突破",
        "category": "动量",
        "description": "突破 N 日新高且放量时买入；跌破快线或止损卖出。适合强势市，反应要快。",
        "regimes": ["强势", "趋势上涨"],
        "params": [
            {"key": "lookback", "label": "突破周期", "default": 20, "min": 10, "max": 120, "step": 10, "unit": "日"},
            {"key": "vol_mult", "label": "放量倍数", "default": 1.2, "min": 0.8, "max": 3.0, "step": 0.1, "unit": "x"},
            {"key": "stop_pct", "label": "止损", "default": 8, "min": 3, "max": 20, "step": 1, "unit": "%"},
            {"key": "max_hold", "label": "最长持有", "default": 30, "min": 10, "max": 120, "step": 10, "unit": "日"},
        ],
    },
    "oversold": {
        "name": "超跌反转",
        "category": "反转",
        "description": "RSI 从超卖区回升时买入；RSI 回到高位、止损或到期卖出。适合震荡市，逆势要轻仓。",
        "regimes": ["震荡", "超跌"],
        "params": [
            {"key": "rsi_buy", "label": "超卖线", "default": 30, "min": 15, "max": 45, "step": 5, "unit": ""},
            {"key": "rsi_sell", "label": "卖出线", "default": 60, "min": 45, "max": 80, "step": 5, "unit": ""},
            {"key": "stop_pct", "label": "止损", "default": 8, "min": 3, "max": 20, "step": 1, "unit": "%"},
            {"key": "max_hold", "label": "最长持有", "default": 20, "min": 5, "max": 60, "step": 5, "unit": "日"},
        ],
    },
    "value": {
        "name": "价值质量",
        "category": "价值",
        "description": "低 PE、低 PB、ROE 达标时买入；估值变贵或基本面转弱卖出。适合长持、低换手。",
        "regimes": ["震荡", "弱势"],
        "params": [
            {"key": "max_pe", "label": "PE 上限", "default": 20, "min": 5, "max": 60, "step": 1, "unit": ""},
            {"key": "max_pb", "label": "PB 上限", "default": 3, "min": 0.5, "max": 10, "step": 0.5, "unit": ""},
            {"key": "min_roe", "label": "ROE 下限", "default": 10, "min": 0, "max": 30, "step": 1, "unit": "%"},
            {"key": "max_hold", "label": "最长持有", "default": 120, "min": 20, "max": 250, "step": 10, "unit": "日"},
        ],
    },
    "custom": {
        "name": "自定义条件",
        "category": "自定义",
        "description": "用条件组合定义入场/出场：均线、RSI、量比、突破、PE/PB/ROE/增长。不写代码，回测和 B/S 共用同一套规则。",
        "regimes": ["任意"],
        "params": [
            {"key": "stop_pct", "label": "止损", "default": 8, "min": 3, "max": 20, "step": 1, "unit": "%"},
            {"key": "take_profit_pct", "label": "止盈", "default": 20, "min": 3, "max": 60, "step": 1, "unit": "%"},
            {"key": "max_hold", "label": "最长持有", "default": 60, "min": 5, "max": 250, "step": 5, "unit": "日"},
        ],
    },
}


def template_public() -> list[dict[str, Any]]:
    return [{"id": k, **v} for k, v in TEMPLATES.items()]


def _coerce_params(template: str, raw: dict | None) -> dict[str, float]:
    meta = TEMPLATES[template]["params"]
    raw = raw or {}
    out: dict[str, float] = {}
    for p in meta:
        try:
            v = float(raw.get(p["key"], p["default"]))
        except (TypeError, ValueError):
            v = float(p["default"])
        if p["step"] >= 1:
            v = float(round(v))
        else:
            v = float(round(v, 2))
        out[p["key"]] = min(float(p["max"]), max(float(p["min"]), v))
    # Fast must stay below slow.
    if "fast" in out and "slow" in out and out["fast"] >= out["slow"]:
        out["fast"] = max(5.0, out["slow"] - 5.0)
    return out


def _features(df: pd.DataFrame, fund=None) -> pd.DataFrame:
    d = df.copy().sort_values("date").reset_index(drop=True)
    close = d["close"].astype(float)
    for n in (5, 10, 20, 60, 120):
        d[f"ma{n}"] = sma(close, n)
    d["rsi14"] = rsi(close, 14)
    d["vol20"] = d["volume"].rolling(20, min_periods=10).mean()
    d["vol_ratio"] = d["volume"] / d["vol20"].replace(0, np.nan)
    d["atr14"] = atr(d, 14)
    d["ret5"] = close.pct_change(5) * 100
    d["ret20"] = close.pct_change(20) * 100
    d["high20_prev"] = d["high"].shift(1).rolling(20, min_periods=10).max()
    d["high60_prev"] = d["high"].shift(1).rolling(60, min_periods=20).max()
    if fund is not None:
        pe, pb, roe, growth, rev = [], [], [], [], []
        for dt, c in zip(d["date"], close):
            r = fund.asof(dt)
            if r is None:
                pe.append(np.nan); pb.append(np.nan); roe.append(np.nan); growth.append(np.nan); rev.append(np.nan)
                continue
            eps = _annual_eps(r.report_type, r.eps)
            pe.append(c / eps if eps and eps > 0 else np.nan)
            pb.append(c / float(r.bps) if r.bps and r.bps > 0 else np.nan)
            roe.append(float(r.roe) if r.roe is not None else np.nan)
            growth.append(float(r.profit_growth) if r.profit_growth is not None else np.nan)
            rev.append(float(r.revenue_growth) if r.revenue_growth is not None else np.nan)
        d["pe"] = pe; d["pb"] = pb; d["roe"] = roe
        d["profit_growth"] = growth; d["revenue_growth"] = rev
    return d


def _annual_eps(report_type: str, eps: float | None) -> float | None:
    if eps is None or not math.isfinite(float(eps)):
        return None
    x = float(eps)
    t = report_type or ""
    if "一季" in t:
        return x * 4
    if "中报" in t or "半年" in t:
        return x * 2
    if "三季" in t:
        return x * 4 / 3
    return x


def _value_metrics(fund, dt, close: float) -> dict[str, float] | None:
    if fund is None:
        return None
    r = fund.asof(dt)
    if r is None:
        return None
    eps = _annual_eps(r.report_type, r.eps)
    if not eps or eps <= 0 or not r.bps or r.bps <= 0:
        return None
    return {
        "pe": close / eps,
        "pb": close / float(r.bps),
        "roe": float(r.roe) if r.roe is not None else float("nan"),
        "growth": float(r.profit_growth) if r.profit_growth is not None else float("nan"),
    }


def _limit(symbol: str) -> float:
    if symbol.startswith(("sh688", "sz300")):
        return 0.20
    if symbol.startswith(("bj", "sh8", "sz4")):
        return 0.30
    return 0.10


BOOL_FIELDS = {
    "close_above_ma20", "close_above_ma60", "ma20_above_ma60",
    "close_below_ma20", "close_below_ma60", "breakout20", "breakout60",
}
NUM_FIELDS = {
    "close", "ma5", "ma10", "ma20", "ma60", "rsi14", "vol_ratio",
    "ret5", "ret20", "pe", "pb", "roe", "profit_growth", "revenue_growth",
}
RULE_FIELDS = BOOL_FIELDS | NUM_FIELDS
RULE_OPS = {">", ">=", "<", "<=", "cross_above", "cross_below", "is_true"}


def validate_rules(raw: dict | None) -> dict:
    if not isinstance(raw, dict):
        raise ValueError("自定义策略缺少 rules")
    out = {"entry_mode": "all", "entry": [], "exit_mode": "any", "exit": []}
    for side in ("entry", "exit"):
        mode = str(raw.get(f"{side}_mode", "all" if side == "entry" else "any"))
        out[f"{side}_mode"] = mode if mode in ("all", "any") else ("all" if side == "entry" else "any")
        items = raw.get(side) or []
        if not isinstance(items, list):
            raise ValueError(f"{side} 条件必须是数组")
        for item in items[:12]:
            if not isinstance(item, dict):
                continue
            field = str(item.get("field") or "")
            op = str(item.get("op") or "is_true")
            if field not in RULE_FIELDS or op not in RULE_OPS:
                continue
            if field in BOOL_FIELDS:
                op = "is_true"
                value = None
            else:
                if op == "is_true":
                    continue
                try:
                    value = float(item.get("value"))
                except (TypeError, ValueError):
                    continue
            out[side].append({"field": field, "op": op, "value": value})
    if not out["entry"]:
        raise ValueError("自定义策略至少需要一个入场条件")
    return out


def _rule_value(row, field: str) -> float | bool:
    if field == "close_above_ma20":
        return bool(pd.notna(row.get("ma20")) and row["close"] > row["ma20"])
    if field == "close_above_ma60":
        return bool(pd.notna(row.get("ma60")) and row["close"] > row["ma60"])
    if field == "ma20_above_ma60":
        return bool(pd.notna(row.get("ma20")) and pd.notna(row.get("ma60")) and row["ma20"] > row["ma60"])
    if field == "close_below_ma20":
        return bool(pd.notna(row.get("ma20")) and row["close"] < row["ma20"])
    if field == "close_below_ma60":
        return bool(pd.notna(row.get("ma60")) and row["close"] < row["ma60"])
    if field == "breakout20":
        return bool(pd.notna(row.get("high20_prev")) and row["close"] > row["high20_prev"])
    if field == "breakout60":
        return bool(pd.notna(row.get("high60_prev")) and row["close"] > row["high60_prev"])
    v = row.get(field)
    try:
        return float(v)
    except (TypeError, ValueError):
        return float("nan")


def _eval_condition(row, prev, c: dict) -> bool:
    field, op = c["field"], c["op"]
    cur = _rule_value(row, field)
    if field in BOOL_FIELDS:
        return bool(cur)
    if not math.isfinite(float(cur)):
        return False
    if op in (">", ">=", "<", "<="):
        v = float(c["value"])
        return {">": cur > v, ">=": cur >= v, "<": cur < v, "<=": cur <= v}[op]
    if op in ("cross_above", "cross_below"):
        old = _rule_value(prev, field)
        if not math.isfinite(float(old)):
            return False
        v = float(c["value"])
        return cur > v >= old if op == "cross_above" else cur < v <= old
    return False


def _eval_rules(row, prev, rules: list[dict], mode: str) -> bool:
    if not rules:
        return False
    vals = [_eval_condition(row, prev, c) for c in rules]
    return all(vals) if mode == "all" else any(vals)


def generate_signals(df: pd.DataFrame, template: str, params: dict | None = None,
                     fund=None, rules: dict | None = None) -> dict[str, Any]:
    """Generate stateful B/S signals for one stock.  Signal is at close; execution is next open."""
    p = _coerce_params(template, params)
    d = _features(df, fund)
    close = d["close"].astype(float)
    for n_ in (int(p.get("fast", 20)), int(p.get("slow", 60))):
        if n_ > 0 and f"ma{n_}" not in d.columns:
            d[f"ma{n_}"] = sma(close, n_)
    n = len(d)
    points: list[dict[str, Any]] = []
    in_pos = False
    entry_i = 0
    entry_price = 0.0
    entry_reason = ""
    last_exit_reason = ""
    custom_rules = validate_rules(rules) if template == "custom" else None

    def put(i: int, typ: str, reason: str) -> None:
        points.append({
            "date": str(pd.Timestamp(d["date"].iloc[i]).date()),
            "type": typ,
            "price": round(float(close.iloc[i]), 2),
            "reason": reason,
        })

    for i in range(1, n):
        row = d.iloc[i]
        prev = d.iloc[i - 1]
        c = float(row["close"])
        pc = float(prev["close"])
        if not math.isfinite(c) or c <= 0:
            continue
        entry = False
        reason = ""
        if template == "custom":
            if not in_pos and _eval_rules(row, prev, custom_rules["entry"], custom_rules["entry_mode"]):
                entry = True
                reason = "满足自定义入场条件"
        elif template == "trend":
            fast, slow = p["fast"], p["slow"]
            mf, ms = row.get(f"ma{int(fast)}"), row.get(f"ma{int(slow)}")
            pmf, pms = prev.get(f"ma{int(fast)}"), prev.get(f"ma{int(slow)}")
            if all(pd.notna(x) for x in (mf, ms, pmf, pms)):
                cross_up = pc <= float(pmf) and c > float(mf)
                trend_turn = float(pmf) <= float(pms) and float(mf) > float(ms)
                entry = (cross_up or trend_turn) and c > float(mf) and float(mf) > float(ms)
                reason = f"MA{int(fast)} 上穿/趋势转多，收盘 {c:.2f} 站上快线"
        elif template == "pullback":
            fast, slow = p["fast"], p["slow"]
            mf, ms = row.get(f"ma{int(fast)}"), row.get(f"ma{int(slow)}")
            if all(pd.notna(x) for x in (mf, ms)):
                near = float(row["low"]) <= float(mf) * (1 + p["pullback_pct"] / 100)
                stable = c >= float(mf) * 0.99 and c > pc
                entry = float(mf) > float(ms) and near and stable
                reason = f"上升趋势回踩 MA{int(fast)} 后企稳"
        elif template == "breakout":
            lb = int(p["lookback"])
            prev_high = d["high"].shift(1).rolling(lb, min_periods=lb).max().iloc[i]
            vr = row.get("vol_ratio")
            if pd.notna(prev_high) and pd.notna(vr):
                entry = c > float(prev_high) and float(vr) >= p["vol_mult"]
                reason = f"突破 {lb} 日新高，量比 {float(vr):.2f}"
        elif template == "oversold":
            r_now, r_prev = row.get("rsi14"), prev.get("rsi14")
            if pd.notna(r_now) and pd.notna(r_prev):
                entry = float(r_prev) < p["rsi_buy"] <= float(r_now) and c > pc
                reason = f"RSI 从超卖区回升（{float(r_prev):.0f}→{float(r_now):.0f}）"
        elif template == "value":
            vm = _value_metrics(fund, row["date"], c)
            if vm is not None:
                entry = (vm["pe"] <= p["max_pe"] and vm["pb"] <= p["max_pb"]
                         and math.isfinite(vm["roe"]) and vm["roe"] >= p["min_roe"])
                reason = f"PE {vm['pe']:.1f} / PB {vm['pb']:.2f} / ROE {vm['roe']:.1f}%"

        if not in_pos and entry:
            in_pos = True
            entry_i = i
            entry_price = c
            entry_reason = reason
            put(i, "B", reason)
            continue

        if not in_pos:
            continue

        exit_reason = ""
        held = i - entry_i
        stop_price = entry_price * (1 - p.get("stop_pct", 8) / 100)
        if c <= stop_price:
            exit_reason = f"跌破止损 {stop_price:.2f}"
        elif held >= int(p.get("max_hold", 60)):
            exit_reason = f"持有满 {int(p.get('max_hold', 60))} 日"
        elif template == "custom":
            if c >= entry_price * (1 + p.get("take_profit_pct", 20) / 100):
                exit_reason = f"达到止盈 {entry_price * (1 + p.get('take_profit_pct', 20) / 100):.2f}"
            elif _eval_rules(row, prev, custom_rules["exit"], custom_rules["exit_mode"]):
                exit_reason = "满足自定义出场条件"
        elif template == "trend":
            mf = row.get(f"ma{int(p['fast'])}")
            if pd.notna(mf) and c < float(mf):
                exit_reason = f"跌破 MA{int(p['fast'])}"
        elif template == "pullback":
            ms = row.get(f"ma{int(p['slow'])}")
            if pd.notna(ms) and c < float(ms):
                exit_reason = f"跌破 MA{int(p['slow'])}"
        elif template == "breakout":
            mf = row.get("ma20")
            if pd.notna(mf) and c < float(mf):
                exit_reason = "跌破 MA20"
        elif template == "oversold":
            r_now = row.get("rsi14")
            if pd.notna(r_now) and float(r_now) >= p["rsi_sell"]:
                exit_reason = f"RSI 回到 {float(r_now):.0f}"
        elif template == "value":
            vm = _value_metrics(fund, row["date"], c)
            if vm is None:
                exit_reason = "估值数据缺失"
            elif vm["pe"] > p["max_pe"] * 1.5 or vm["pb"] > p["max_pb"] * 1.5:
                exit_reason = "估值变贵"
            elif math.isfinite(vm["roe"]) and vm["roe"] < p["min_roe"] * 0.5:
                exit_reason = "ROE 转弱"

        if exit_reason:
            in_pos = False
            last_exit_reason = exit_reason
            put(i, "S", exit_reason)

    latest = points[-1] if points else None
    return {
        "points": points,
        "in_pos": in_pos,
        "entry_date": str(pd.Timestamp(d["date"].iloc[entry_i]).date()) if in_pos and n else None,
        "entry_price": round(float(entry_price), 2) if in_pos else None,
        "entry_reason": entry_reason if in_pos else None,
        "last_exit_reason": last_exit_reason,
        "latest": latest,
        "last_date": str(pd.Timestamp(d["date"].iloc[-1]).date()) if n else None,
        "last_close": round(float(close.iloc[-1]), 2) if n else None,
    }


def _trade_stats(trades: list[dict]) -> dict[str, Any]:
    closed = [t for t in trades if t.get("exit_date")]
    n = len(closed)
    wins = [t for t in closed if t.get("pnl", 0) > 0]
    losses = [t for t in closed if t.get("pnl", 0) < 0]
    gross_win = sum(t["pnl"] for t in wins)
    gross_loss = abs(sum(t["pnl"] for t in losses))
    return {
        "trades": n,
        "win_rate": round(len(wins) / n, 4) if n else None,
        "profit_factor": round(gross_win / gross_loss, 3) if gross_loss > 0 else None,
        "avg_return": round(float(np.mean([t.get("return_pct", 0) for t in closed])), 4) if n else None,
        "avg_hold_days": round(float(np.mean([t.get("hold_days", 0) for t in closed])), 1) if n else None,
        "sample_sufficient": n >= 30,
    }


def _verdict(metrics: dict, stats: dict) -> tuple[str, str]:
    n = stats.get("trades", 0)
    if n < 30:
        return "样本不足", f"只有 {n} 笔已平仓交易，少于 30 笔；不能判断策略好坏，建议拉长历史或放宽条件。"
    excess = metrics.get("excess_cagr", 0)
    mdd = metrics.get("max_drawdown", 0)
    sharpe = metrics.get("sharpe", 0)
    if excess > 0 and mdd > -0.25 and sharpe >= 0.6:
        return "可进入模拟盘", "样本足够，且跑赢沪深300、回撤和夏普在可接受范围；先模拟盘，不直接实盘。"
    if excess > 0:
        return "有超额但风险偏高", "跑赢基准，但回撤/夏普不达标；需要降仓或改参数，不建议直接实盘。"
    return "不建议实盘", "跑输沪深300，当前规则没有证明有效；不要用实盘资金验证。"


def run_strategy_backtest(
    template: str,
    params: dict | None,
    universe: list[str] | None = None,
    days: int = 700,
    max_positions: int = 5,
    cost_buy: float = 0.0008,
    cost_sell: float = 0.0013,
    offline: bool = False,
    rules: dict | None = None,
) -> dict[str, Any]:
    if template not in TEMPLATES:
        raise ValueError(f"unknown template: {template}")
    p = _coerce_params(template, params)
    codes = [normalize(s) for s in (universe or load_universe()) if normalize(s)]
    codes = list(dict.fromkeys(codes))
    if len(codes) < 1:
        raise ValueError("股票池至少需要 1 只")
    panel, bench = load_panel(codes, days=days, offline=offline)
    if len(panel) < 1:
        raise ValueError("有效行情不足 1 只，无法回测")
    if template == "custom":
        validate_rules(rules)
    fundamentals = load_histories(list(panel.keys()), offline=offline) if template in ("value", "custom") else {}

    signals: dict[str, dict[str, dict]] = {}
    skipped: list[str] = []
    total_signals = 0
    for sym, df in panel.items():
        res = generate_signals(df, template, p, fundamentals.get(sym), rules)
        by_date = {x["date"]: x for x in res["points"]}
        signals[sym] = by_date
        total_signals += len(by_date)
        if template == "value" and not by_date:
            skipped.append(sym)

    b = bench.sort_values("date").reset_index(drop=True)
    dates = list(pd.to_datetime(b["date"]))
    n = len(dates)
    start = min(120, max(30, n // 4))
    if n < start + 20:
        raise ValueError("历史数据不足，至少需要约 140 个交易日")

    maps: dict[str, dict] = {}
    for sym, df in panel.items():
        d = pd.to_datetime(df["date"])
        maps[sym] = {
            "open": {x: float(v) for x, v in zip(d, df["open"].astype(float))},
            "close": {x: float(v) for x, v in zip(d, df["close"].astype(float))},
        }

    def price(sym: str, dt, kind: str = "open") -> float | None:
        m = maps.get(sym)
        return m[kind].get(dt) if m else None

    effective_positions = min(int(max_positions), len(panel))
    cash = 1.0
    positions: dict[str, dict] = {}
    trades: list[dict] = []
    eq: list[dict] = []
    exposures: list[float] = []
    traded_total = 0.0

    for i in range(start + 1, n):
        today = dates[i]
        prev = dates[i - 1]
        prev_key = str(pd.Timestamp(prev).date())
        # signals at previous close, executed at today's open
        sells = [s for s, sh in positions.items() if signals.get(s, {}).get(prev_key, {}).get("type") == "S"]
        for s in sells:
            op = price(s, today, "open")
            if op is None:
                continue
            pc = price(s, prev, "close")
            lim = _limit(s)
            if pc and op <= pc * (1 - lim) * 1.001:
                continue
            pos = positions.pop(s)
            fee = pos["shares"] * op * cost_sell
            proceeds = pos["shares"] * op - fee
            cash += proceeds
            traded_total += pos["shares"] * op
            cost = pos["shares"] * pos["entry_price"] + pos["fee"]
            pnl = proceeds - cost
            trades.append({
                "symbol": s, "entry_date": pos["entry_date"], "exit_date": str(today.date()),
                "entry_price": round(pos["entry_price"], 2), "exit_price": round(op, 2),
                "shares": round(pos["shares"], 2), "pnl": round(pnl, 4),
                "return_pct": round(pnl / cost, 4) if cost else 0,
                "hold_days": (today - pd.Timestamp(pos["entry_date"])).days,
                "entry_reason": pos["reason"], "exit_reason": signals[s][prev_key]["reason"],
            })

        equity_open = cash + sum(
            pos["shares"] * (price(s, today, "open") or price(s, prev, "close") or 0)
            for s, pos in positions.items()
        )
        buy_candidates = []
        for s in panel:
            sig = signals.get(s, {}).get(prev_key)
            if not sig or sig.get("type") != "B" or s in positions:
                continue
            op = price(s, today, "open")
            if op is None:
                continue
            pc = price(s, prev, "close")
            lim = _limit(s)
            if pc and op >= pc * (1 + lim) * 0.999:
                continue
            buy_candidates.append((s, op, sig.get("reason", "")))
        slots = max(0, effective_positions - len(positions))
        if buy_candidates and slots:
            per = equity_open / max(1, effective_positions)
            for s, op, reason in buy_candidates[:slots]:
                budget = min(per, cash)
                if budget <= 0:
                    break
                shares = budget / (op * (1 + cost_buy))
                fee = shares * op * cost_buy
                cash -= shares * op + fee
                positions[s] = {"shares": shares, "entry_price": op, "entry_date": str(today.date()),
                                "fee": fee, "reason": reason}
                traded_total += shares * op

        value = cash
        for s, pos in positions.items():
            c = price(s, today, "close") or price(s, prev, "close") or 0
            value += pos["shares"] * c
        eq.append({"date": today, "value": value})
        exposures.append((value - cash) / value if value else 0.0)

    if len(eq) < 5:
        raise ValueError("回测没有产生足够净值")
    equity = pd.DataFrame(eq)
    equity["value"] = equity["value"] / float(equity["value"].iloc[0])
    bclose = {d: float(v) for d, v in zip(dates, b["close"])}
    bench_df = pd.DataFrame({
        "date": equity["date"],
        "value": [bclose[d] / bclose[equity["date"].iloc[0]] for d in equity["date"]],
    })
    metrics = perf(equity, bench_df)
    stats = _trade_stats(trades)
    verdict, plain = _verdict(metrics, stats)
    train, test = oos_split(equity, bench_df, 0.7)
    avg_exp = float(np.mean(exposures)) if exposures else 0.0
    turnover_annual = float(traded_total / max(1e-9, 2 * len(equity)) * 252)

    return {
        "template": template,
        "template_name": TEMPLATES[template]["name"],
        "params": p,
        "rules": validate_rules(rules) if template == "custom" else None,
        "days": days,
        "max_positions": int(max_positions),
        "effective_positions": effective_positions,
        "universe_size": len(panel),
        "signals_count": total_signals,
        "skipped": skipped[:20],
        "metrics": metrics,
        "train": train,
        "test": test,
        "trade_stats": stats,
        "verdict": verdict,
        "plain": plain,
        "exposure": round(avg_exp, 4),
        "turnover_annual": round(turnover_annual, 2),
        "trades": trades[-120:],
        "equity": [{"date": str(pd.Timestamp(d).date()), "value": round(float(v), 6)}
                   for d, v in zip(equity["date"], equity["value"])],
        "benchmark": [{"date": str(pd.Timestamp(d).date()), "value": round(float(v), 6)}
                      for d, v in zip(bench_df["date"], bench_df["value"])],
        "limitations": [
            "回测使用当前 A 股票池，存在幸存者偏差；默认不含已退市股票。",
            "成交按次日开盘价估算，未建模涨跌停排队、滑点、停牌和冲击成本。",
            "财报按公告日使用；数据缺失时该票不产生价值信号。",
            "回测不代表未来收益；样本少于 30 笔不判断策略好坏。",
        ],
    }


def scan_symbol(symbol: str, template: str, params: dict | None = None,
                days: int = 520, offline: bool = False,
                rules: dict | None = None) -> dict[str, Any]:
    from .data import fetch_bars
    sym = normalize(symbol)
    df = fetch_bars(sym, days=days, use_cache=True, offline=offline)
    fund = load_histories([sym], offline=offline).get(sym) if template in ("value", "custom") else None
    res = generate_signals(df, template, params, fund, rules)
    return {"symbol": sym, "signals": res["points"], **res}


def _strategy_path(sid: str) -> Path:
    return STRATEGY_DIR / f"{sid}.json"


def _safe_id(name: str) -> str:
    slug = re.sub(r"[^a-zA-Z0-9]+", "_", name).strip("_").lower()[:30]
    return f"s_{slug or 'strategy'}_{int(time.time())}"


def list_strategies() -> list[dict[str, Any]]:
    out = []
    for p in sorted(STRATEGY_DIR.glob("*.json")):
        try:
            out.append(json.loads(p.read_text(encoding="utf-8")))
        except Exception:  # noqa: BLE001
            continue
    out.sort(key=lambda x: (not x.get("active", False), x.get("updated_at", "")), reverse=False)
    return out


def get_strategy(sid: str) -> dict | None:
    p = _strategy_path(sid)
    if not p.exists():
        return None
    try:
        return json.loads(p.read_text(encoding="utf-8"))
    except Exception:  # noqa: BLE001
        return None


def active_strategy() -> dict | None:
    for s in list_strategies():
        if s.get("active"):
            return s
    return None


def save_strategy(payload: dict) -> dict:
    template = str(payload.get("template") or "trend")
    if template not in TEMPLATES:
        raise ValueError("未知策略模板")
    name = str(payload.get("name") or TEMPLATES[template]["name"]).strip()[:40]
    params = _coerce_params(template, payload.get("params") or {})
    days = int(payload.get("days", 700))
    days = min(1200, max(300, days))
    max_positions = min(20, max(1, int(payload.get("max_positions", 5))))
    universe = payload.get("universe")
    if universe == "default" or not universe:
        codes = load_universe()
    elif universe == "watchlist":
        from .config import load_config
        c = load_config()
        codes = list(c.watchlist) + list(c.portfolio.positions.keys())
    else:
        codes = [normalize(s) for s in universe if normalize(s)]
    codes = list(dict.fromkeys(codes))
    rules = validate_rules(payload.get("rules")) if template == "custom" else None
    sid = str(payload.get("id") or "").strip() or _safe_id(name)
    old = get_strategy(sid) or {}
    now = time.strftime("%Y-%m-%dT%H:%M:%S")
    item = {
        "id": sid, "name": name, "template": template,
        "params": params, "rules": rules, "days": days, "max_positions": max_positions,
        "universe": "default" if universe in (None, "", "default") else ("watchlist" if universe == "watchlist" else codes),
        "status": old.get("status", "draft"),
        "active": bool(old.get("active", False)),
        "created_at": old.get("created_at", now),
        "updated_at": now,
        "last_result": payload.get("last_result") or old.get("last_result"),
    }
    _strategy_path(sid).write_text(json.dumps(item, ensure_ascii=False, indent=2), encoding="utf-8")
    return item


def activate_strategy(sid: str) -> dict | None:
    target = get_strategy(sid)
    if target is None:
        return None
    for s in list_strategies():
        s["active"] = s["id"] == sid
        s["status"] = "active" if s["active"] else ("draft" if s.get("status") != "disabled" else "disabled")
        _strategy_path(s["id"]).write_text(json.dumps(s, ensure_ascii=False, indent=2), encoding="utf-8")
    return get_strategy(sid)


def save_backtest_summary(sid: str, result: dict) -> dict | None:
    s = get_strategy(sid)
    if s is None:
        return None
    s["last_result"] = {
        "verdict": result.get("verdict"),
        "plain": result.get("plain"),
        "metrics": result.get("metrics"),
        "trade_stats": result.get("trade_stats"),
        "at": time.strftime("%Y-%m-%dT%H:%M:%S"),
    }
    s["updated_at"] = s["last_result"]["at"]
    _strategy_path(sid).write_text(json.dumps(s, ensure_ascii=False, indent=2), encoding="utf-8")
    return s


_SIGNAL_CACHE: dict[tuple, tuple[float, dict]] = {}


def latest_signal(symbol: str, template: str, params: dict | None = None,
                  ttl: int = 60, offline: bool = False,
                  rules: dict | None = None) -> dict | None:
    """Cached current strategy state for a watchlist row (board polling)."""
    sym = normalize(symbol)
    p = _coerce_params(template, params)
    key = (sym, template, json.dumps(p, sort_keys=True), json.dumps(rules or {}, sort_keys=True))
    now = time.time()
    hit = _SIGNAL_CACHE.get(key)
    if hit and now - hit[0] < ttl:
        return hit[1]
    try:
        res = scan_symbol(sym, template, p, days=520, offline=offline, rules=rules)
        latest = res.get("latest") or {}
        latest_payload = {
            "type": latest.get("type"),
            "date": latest.get("date"),
            "price": latest.get("price"),
            "reason": latest.get("reason"),
        }
        out = {
            "type": latest.get("type"),
            "date": latest.get("date"),
            "price": latest.get("price"),
            "reason": latest.get("reason"),
            "latest": latest_payload,
            "in_pos": res.get("in_pos"),
            "entry_date": res.get("entry_date"),
            "entry_price": res.get("entry_price"),
            "entry_reason": res.get("entry_reason"),
            "last_exit_reason": res.get("last_exit_reason"),
            "as_of": res.get("last_date"),
        }
        _SIGNAL_CACHE[key] = (now, out)
        return out
    except Exception:  # noqa: BLE001
        return None
