from __future__ import annotations

import math
from dataclasses import dataclass, field

import numpy as np
import pandas as pd

from .factors import compute_factors, cross_section
from .metrics import oos_split, perf


@dataclass
class Trade:
    date: str
    side: str
    symbol: str
    shares: float
    price: float
    cost: float


@dataclass
class BacktestResult:
    equity: pd.DataFrame
    benchmark: pd.DataFrame
    metrics: dict
    train: dict
    test: dict
    ic: dict
    rolling: dict = field(default_factory=dict)
    holdings: list[dict] = field(default_factory=list)
    trades: list[Trade] = field(default_factory=list)
    params: dict = field(default_factory=dict)
    universe: list[str] = field(default_factory=list)
    limitations: list[str] = field(default_factory=list)

    def to_dict(self) -> dict:
        return {
            "params": self.params,
            "metrics": self.metrics,
            "train": self.train,
            "test": self.test,
            "ic": self.ic,
            "rolling": self.rolling,
            "holdings": self.holdings,
            "trades": [t.__dict__ for t in self.trades[-40:]],
            "universe": self.universe,
            "limitations": self.limitations,
            "equity": [
                {"date": str(d.date()), "value": round(float(v), 6)}
                for d, v in zip(self.equity["date"], self.equity["value"])
            ],
            "benchmark": [
                {"date": str(d.date()), "value": round(float(v), 6)}
                for d, v in zip(self.benchmark["date"], self.benchmark["value"])
            ],
        }


def _rank_ic(comp: pd.Series, fwd: pd.Series) -> float | None:
    df = pd.concat([comp, fwd], axis=1).dropna()
    if len(df) < 5:
        return None
    return float(df.iloc[:, 0].rank().corr(df.iloc[:, 1].rank()))


def _board_limit(symbol: str) -> float:
    if symbol.startswith(("sh688", "sz300")):
        return 0.20
    if symbol.startswith(("bj", "sh8", "sz4")):
        return 0.30
    return 0.10


def _snapshot_allowed(snapshots, dt) -> set[str] | None:
    if not snapshots:
        return None
    d = str(pd.Timestamp(dt).date())
    valid = [s for s in snapshots if s.get("as_of", "") <= d]
    if not valid:
        return set()
    valid.sort(key=lambda s: s.get("as_of", ""))
    return set(valid[-1].get("codes", []))


def _select_targets(
    cs: pd.DataFrame, positions: dict[str, float], top_n: int, buffer: int,
    sector_map: dict[str, str] | None, sector_max: int,
    allowed: set[str] | None, name_map: dict[str, str] | None,
    min_adv: float,
) -> list[str]:
    if cs.empty:
        return []
    cs = cs[cs["adv20"].fillna(0) >= min_adv]
    if cs.empty:
        return []
    rank = {s: i for i, s in enumerate(cs["symbol"])}
    target: list[str] = []
    counts: dict[str, int] = {}

    def allow(sym: str) -> bool:
        if allowed is not None and sym not in allowed:
            return False
        if name_map:
            n = name_map.get(sym, "").upper()
            if "ST" in n or "退" in n:
                return False
        return True

    def sector(sym: str) -> str:
        return (sector_map or {}).get(sym, "其他")

    for sym in positions:
        if sym in rank and rank[sym] <= top_n + buffer and allow(sym):
            target.append(sym)
            counts[sector(sym)] = counts.get(sector(sym), 0) + 1
    for sym in cs["symbol"]:
        if len(target) >= top_n:
            break
        if sym in target or not allow(sym):
            continue
        sec = sector(sym)
        if sector_map and counts.get(sec, 0) >= sector_max:
            continue
        target.append(sym)
        counts[sec] = counts.get(sec, 0) + 1
    return target[:top_n]


def run_backtest(
    panel: dict[str, pd.DataFrame],
    bench: pd.DataFrame,
    top_n: int = 10,
    rebalance: int = 60,
    cost_buy: float = 0.0008,
    cost_sell: float = 0.0013,
    start: int = 120,
    regime: bool = True,
    fundamentals: dict | None = None,
    name_map: dict[str, str] | None = None,
    sector_map: dict[str, str] | None = None,
    buffer: int = 5,
    max_weight: float = 0.10,
    min_adv: float = 50_000_000,
    max_adv_pct: float = 0.05,
    sector_max: int = 2,
    universe_snapshots: list[dict] | None = None,
) -> BacktestResult:
    bench = bench.sort_values("date").reset_index(drop=True)
    dates = list(pd.to_datetime(bench["date"]))
    n = len(dates)
    if n < start + rebalance + 5:
        raise ValueError(f"数据不足：只有 {n} 个交易日，至少需要 {start + rebalance + 5}")

    bclose = bench["close"].astype(float)
    bma60 = bclose.rolling(60).mean()
    bclose_map = {d: float(v) for d, v in zip(dates, bclose)}
    maps: dict[str, dict[str, dict]] = {}
    for sym, df in panel.items():
        d = pd.to_datetime(df["date"])
        maps[sym] = {
            "open": {x: float(v) for x, v in zip(d, df["open"].astype(float))},
            "close": {x: float(v) for x, v in zip(d, df["close"].astype(float))},
        }

    def px(sym: str, date) -> float | None:
        m = maps.get(sym)
        return m["open"].get(date) if m else None

    def close_px(sym: str, date) -> float | None:
        m = maps.get(sym)
        return m["close"].get(date) if m else None

    cash = 1.0
    positions: dict[str, float] = {}
    eq: list[dict] = []
    trades: list[Trade] = []
    ics: list[float] = []
    turnovers: list[float] = []

    idxs = list(range(start, n - 2, rebalance))
    for i in idxs:
        asof = dates[i]
        exec_date = dates[i + 1]
        rows = {}
        for sym, df in panel.items():
            f = compute_factors(df, asof, (fundamentals or {}).get(sym))
            if f:
                rows[sym] = f
        cs = cross_section(rows)
        regime_on = True
        if regime and i < len(bma60) and not pd.isna(bma60.iloc[i]):
            regime_on = bool(bclose.iloc[i] > bma60.iloc[i])
        allowed = _snapshot_allowed(universe_snapshots, asof)
        target = (
            _select_targets(cs, positions, top_n, buffer, sector_map, sector_max,
                            allowed, name_map, min_adv)
            if regime_on else []
        )

        # IC: evaluation only, never used as a signal.
        j = min(i + rebalance, n - 1)
        if not cs.empty and j > i:
            comp = cs.set_index("symbol")["composite"]
            fwd = {}
            for sym in comp.index:
                c0 = close_px(sym, asof)
                c1 = close_px(sym, dates[j])
                if c0 and c1 and c0 > 0:
                    fwd[sym] = c1 / c0 - 1
            ic = _rank_ic(comp, pd.Series(fwd))
            if ic is not None:
                ics.append(ic)

        equity_open = cash
        for sym, sh in positions.items():
            p = px(sym, exec_date) or close_px(sym, asof) or 0.0
            equity_open += sh * p

        traded = 0.0
        for sym in list(positions):
            p = px(sym, exec_date)
            if p is None:
                continue
            prev = close_px(sym, asof)
            lim = _board_limit(sym)
            if prev and p <= prev * (1 - lim) * 1.001:
                continue  # limit-down: cannot sell
            sh = positions.pop(sym)
            proceeds = sh * p
            fee = proceeds * cost_sell
            cash += proceeds - fee
            traded += proceeds
            trades.append(Trade(str(exec_date.date()), "sell", sym, sh, p, fee))

        buy_list = []
        for s in target:
            p = px(s, exec_date)
            if p is None:
                continue
            prev = close_px(s, asof)
            lim = _board_limit(s)
            if prev and p >= prev * (1 + lim) * 0.999:
                continue  # limit-up: cannot buy
            adv = float(cs.set_index("symbol")["adv20"].get(s, 0) or 0)
            buy_list.append((s, p, adv))
        if buy_list:
            weight = min(1.0 / len(buy_list), max_weight)
            remaining = len(buy_list)
            for s, p, adv in buy_list:
                per = equity_open * weight
                if adv > 0:
                    per = min(per, adv * max_adv_pct)
                per = min(per, cash / (remaining * (1 + cost_buy)))
                if per <= 0:
                    remaining -= 1
                    continue
                sh = per / p
                fee = per * cost_buy
                cash -= per + fee
                positions[s] = positions.get(s, 0.0) + sh
                traded += per
                trades.append(Trade(str(exec_date.date()), "buy", s, sh, p, fee))
                remaining -= 1
        turnovers.append(traded / (2 * max(1e-9, equity_open)))

        end = min(i + 1 + rebalance, n)
        for d in range(i + 1, end):
            val = cash
            for sym, sh in positions.items():
                c = close_px(sym, dates[d])
                if c is None:
                    c = close_px(sym, dates[d - 1]) or 0.0
                val += sh * c
            eq.append({"date": dates[d], "value": val})

    equity = pd.DataFrame(eq)
    if equity.empty:
        raise ValueError("回测没有产生净值，请检查数据")
    equity = equity.drop_duplicates("date").sort_values("date").reset_index(drop=True)
    equity["value"] = equity["value"] / float(equity["value"].iloc[0])
    bench_df = pd.DataFrame({
        "date": equity["date"],
        "value": [bclose_map[d] / bclose_map[equity["date"].iloc[0]] for d in equity["date"]],
    })
    metrics = perf(equity, bench_df)
    train, test = oos_split(equity, bench_df, 0.7)
    ic_mean = float(np.mean(ics)) if ics else 0.0
    ic_std = float(np.std(ics, ddof=1)) if len(ics) > 1 else 0.0
    icir = float(ic_mean / ic_std * math.sqrt(12)) if ic_std else 0.0
    metrics["ic_mean"] = ic_mean
    metrics["ic_std"] = ic_std
    metrics["icir"] = icir
    metrics["ic_n"] = len(ics)
    metrics["turnover"] = float(np.mean(turnovers)) if turnovers else 0.0
    metrics["turnover_annual"] = float(metrics["turnover"] * 252 / rebalance)

    # Rolling windows (robustness, not parameter tuning).
    rolling_windows = []
    w, step = 120, 60
    for a in range(0, max(0, len(equity) - w + 1), step):
        sub = equity.iloc[a:a + w].reset_index(drop=True)
        subb = bench_df.iloc[a:a + w].reset_index(drop=True)
        pm = perf(sub, subb)
        if pm:
            rolling_windows.append({
                "start": str(sub["date"].iloc[0].date()),
                "end": str(sub["date"].iloc[-1].date()),
                "cagr": round(pm.get("cagr", 0), 4),
                "excess": round(pm.get("excess_cagr", 0), 4),
                "sharpe": round(pm.get("sharpe", 0), 3),
                "mdd": round(pm.get("max_drawdown", 0), 4),
            })
    pos_ratio = (float(np.mean([x["excess"] > 0 for x in rolling_windows]))
                 if rolling_windows else 0.0)
    median_excess = float(np.median([x["excess"] for x in rolling_windows])) if rolling_windows else 0.0
    rolling = {"windows": rolling_windows, "positive_excess_ratio": pos_ratio,
               "median_excess": median_excess, "n": len(rolling_windows)}

    last = equity["date"].iloc[-1]
    holdings = []
    total = float(equity["value"].iloc[-1])
    if total > 0:
        for sym, sh in positions.items():
            c = close_px(sym, last) or 0.0
            v = sh * c
            holdings.append({"symbol": sym, "weight": round(v / total, 4),
                             "value": round(v, 4)})
        holdings.sort(key=lambda x: x["weight"], reverse=True)

    return BacktestResult(
        equity=equity, benchmark=bench_df, metrics=metrics, train=train, test=test,
        ic={"mean": ic_mean, "std": ic_std, "icir": icir, "n": len(ics)},
        rolling=rolling,
        holdings=holdings, trades=trades,
        params={"top_n": top_n, "rebalance": rebalance, "cost_buy": cost_buy,
                "cost_sell": cost_sell, "start": start, "regime": regime,
                "buffer": buffer, "max_weight": max_weight, "min_adv": min_adv,
                "max_adv_pct": max_adv_pct, "sector_max": sector_max},
        universe=list(panel.keys()),
        limitations=[
            "票池默认是当前可交易股票，仍存在幸存者偏差；可通过历史快照文件补充历史成分股/退市股票。",
            "财报按 NOTICE_DATE 使用，已避免“最新财报”未来函数；但财报字段是主要指标，不是完整报表。",
            "涨跌停/停牌为近似处理；未建模冲击成本和真实成交量分布。",
            "回测结果不代表未来收益。",
        ],
    )


# Public alias for the paper-trading module.
select_targets = _select_targets
