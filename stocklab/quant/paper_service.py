from __future__ import annotations

import pandas as pd

from .data import fetch_names, load_panel
from .engine import select_targets
from .factors import compute_factors, cross_section
from .fundamentals import load_histories
from .paper import PaperAccount
from .universe import load_universe, normalize
from ..screener import sector_hint


def run_paper_update(
    account: PaperAccount,
    codes: list[str] | None = None,
    top: int = 10,
    max_weight: float = 0.10,
    offline: bool = False,
    regime: bool = True,
) -> dict:
    raw = codes or load_universe()
    codes = [normalize(c) for c in raw]
    codes = [c for c in codes if c]
    panel, bench = load_panel(codes, days=520, offline=offline)
    if len(panel) < 5:
        raise ValueError("有效数据不足 5 只")
    names = fetch_names(codes, offline=offline)
    fundamentals = load_histories(codes, offline=offline)
    sectors = {}
    for s in codes:
        h = fundamentals.get(s)
        org = h.reports[0].org_type if (h and h.reports) else ""
        sectors[s] = org if org and org != "通用" else sector_hint(names.get(s, s))

    latest = bench["date"].iloc[-1]
    b = bench.sort_values("date").reset_index(drop=True)
    ma60 = b["close"].rolling(60).mean().iloc[-1]
    regime_on = bool(b["close"].iloc[-1] > ma60) if not pd.isna(ma60) else True

    rows = {}
    for s, df in panel.items():
        f = compute_factors(df, latest, fundamentals.get(s))
        if f:
            rows[s] = f
    cs = cross_section(rows)
    effective_regime = True if not regime else regime_on
    targets = (select_targets(cs, account.positions, top, 5, sectors, 2, None, names, 5e7)
               if effective_regime else [])

    prices = {}
    for s in set(targets) | set(account.positions):
        df = panel.get(s)
        if df is None:
            continue
        sub = df[df["date"] <= latest]
        if not sub.empty:
            prices[s] = float(sub["close"].iloc[-1])
    rec = account.rebalance(targets, prices, str(latest.date()), max_weight=max_weight)
    return {"record": rec, "targets": targets, "date": str(latest.date()),
            "regime_on": effective_regime, "account": account.to_dict()}


def _strategy_snapshot(raw: dict | None) -> dict:
    if not isinstance(raw, dict):
        return {}
    snap = {
        "id": str(raw.get("id") or raw.get("strategy_id") or ""),
        "name": str(raw.get("name") or ""),
        "template": str(raw.get("template") or ""),
        "params": dict(raw.get("params") or {}),
    }
    if isinstance(raw.get("rules"), dict):
        snap["rules"] = raw["rules"]
    return snap


def run_strategy_paper_update(account, strategy: dict | None = None,
                              offline: bool = False, config_path: str | None = None) -> dict:
    """Update paper account from a bound strategy, or the currently enabled strategy."""
    from ..config import load_config
    from ..strategy_lab import active_strategy, scan_symbol
    from .universe import load_universe, normalize

    incoming = _strategy_snapshot(strategy)
    current = _strategy_snapshot(account.strategy)
    if incoming.get("template"):
        if not current.get("template") and (account.positions or account.history):
            raise ValueError("模拟盘已有交易记录但还没有绑定策略；请先重置模拟盘再切换策略")
        if current.get("template") and (account.positions or account.history):
            same = (incoming.get("template") == current.get("template") and
                    incoming.get("params") == current.get("params") and
                    (incoming.get("id") or "") == (current.get("id") or ""))
            if not same:
                raise ValueError("模拟盘已有其他策略的记录；切换策略前请先重置模拟盘")
        st = incoming
        account.strategy = st
        account.save()
    elif current.get("template"):
        st = current
    else:
        active = active_strategy()
        if not active:
            raise ValueError("还没有选择模拟盘策略；先到「策略」回测并点「用这套策略开模拟盘」，或在「策略选股」启用策略")
        st = _strategy_snapshot(active)
        account.strategy = st
        account.save()

    cfg = load_config(config_path) if config_path else load_config()
    codes = [normalize(s) for s in list(cfg.watchlist) + list(cfg.portfolio.positions.keys()) if normalize(s)]
    codes = list(dict.fromkeys(codes))
    if not codes:
        codes = load_universe()
    targets = []
    prices = {}
    latest_date = ""
    for sym in codes:
        try:
            res = scan_symbol(sym, st["template"], st["params"], days=520, offline=offline, rules=st.get("rules"))
        except Exception:  # noqa: BLE001
            continue
        px = res.get("last_close")
        if px:
            prices[sym] = float(px)
        if res.get("in_pos") and px:
            targets.append(sym)
        latest_date = max(latest_date, res.get("last_date") or "")
    # Existing positions not in the scan list still need a price to be sold.
    for sym in account.positions:
        if sym not in prices:
            try:
                res = scan_symbol(sym, st["template"], st["params"], days=520, offline=offline, rules=st.get("rules"))
                if res.get("last_close"):
                    prices[sym] = float(res["last_close"])
            except Exception:  # noqa: BLE001
                continue
    rec = account.apply_targets(targets, prices, latest_date or account.last_date,
                                max_weight=min(0.20, 1.0 / max(1, len(targets) or 1)))
    return {"record": rec, "targets": targets, "date": latest_date,
            "strategy": st, "skipped": bool(rec.get("skipped")),
            "account": account.to_dict()}
