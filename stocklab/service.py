"""Service layer shared by CLI and the web console.

`run_scan` does the full pipeline (data -> indicators -> 4 analysts -> debate
-> trader -> risk) and returns a bundle that can be serialized to JSON.
"""
from __future__ import annotations

from dataclasses import asdict, dataclass, field
from datetime import date, datetime, timedelta
from typing import Callable

import pandas as pd

from .agents import Debate, ResearchPipeline, ResearchResult
from .backtest import run_backtest
from .brief import DailyBrief, build_brief
from .config import AppConfig
from .data import fetch_bars, fetch_index, fetch_quotes
from .fundamentals import fetch_fundamentals
from .indicators import Snapshot, snapshot
from .memory import MemoryStore
from .news import fetch_announcements
from .profiles import make_template_profile
from .screener import ScreenFilters, ScreenResult, screen_market
from .strategy import RiskProfile, apply_profile

Progress = Callable[[int, str], None] | None


@dataclass
class RunBundle:
    results: list[ResearchResult]
    debates: dict[str, Debate]
    index: Snapshot
    backtest: pd.DataFrame | None = None
    config: AppConfig | None = None
    llm_stats: dict | None = None
    screen: ScreenResult | None = None
    brief: DailyBrief | None = None
    generated_at: str = field(default_factory=lambda: datetime.now().isoformat(timespec="seconds"))


def run_scan(
    config: AppConfig,
    symbols: list[str] | None = None,
    offline: bool = False,
    no_cache: bool = False,
    rounds: int = 2,
    llm=None,
    progress: Progress = None,
    template: str = "neutral",
) -> RunBundle:
    symbols = symbols or config.active_symbols
    use_cache = not no_cache
    n = max(1, len(symbols))

    def p(pct: int, msg: str) -> None:
        if progress:
            progress(max(0, min(100, pct)), msg)

    p(2, "拉取实时报价")
    quotes = fetch_quotes(symbols + ["sh000001"], offline=offline)
    p(5, "拉取指数与历史 K 线")
    index_bars = fetch_index(use_cache=use_cache, offline=offline)
    index_snap = snapshot(index_bars, "sh000001", "上证指数", None, quotes.get("sh000001"))

    pipeline = ResearchPipeline(config)
    results: list[ResearchResult] = []
    debates: dict[str, Debate] = {}
    for i, sym in enumerate(symbols, 1):
        p(5 + int(75 * (i - 1) / n), f"分析 {sym}（{i}/{n}）")
        try:
            profile = config.universe.get(sym)
            if profile is None:
                q = quotes.get(sym)
                name = getattr(q, "name", sym) if q else sym
                profile = make_template_profile(sym, name, template)
                config.universe[sym] = profile
            bars = fetch_bars(sym, days=180, use_cache=use_cache, offline=offline)
            snap = snapshot(bars, sym, profile.name, index_bars, quotes.get(sym))
            target = config.portfolio.holdings.get(sym, 0.0)
            news_items = (
                fetch_announcements(sym, config.news.limit, use_cache=use_cache, offline=offline)
                if config.news.enabled else []
            )
            fund = fetch_fundamentals(sym, offline=offline, use_cache=use_cache)
            res = pipeline.run(snap, profile, target, news_items, fundamentals=fund, llm=llm)
            deb = Debate()
            deb.build(res, rounds=rounds, llm=llm)
            results.append(res)
            debates[sym] = deb
        except Exception as exc:  # noqa: BLE001
            p(5 + int(75 * i / n), f"[跳过] {sym}: {exc}")

    p(85, "生成研究结论")
    llm_stats = None
    if llm is not None:
        llm_stats = {
            "enabled": bool(getattr(llm, "enabled", False)),
            "calls": int(getattr(llm, "calls", 0)),
            "max_calls": int(getattr(getattr(llm, "cfg", None), "max_calls", 0)),
            "last_error": getattr(llm, "last_error", None),
        }
    return RunBundle(results=results, debates=debates, index=index_snap,
                     config=config, llm_stats=llm_stats)


def screen_and_run(
    config: AppConfig,
    filters: ScreenFilters,
    offline: bool = False,
    no_cache: bool = False,
    rounds: int = 2,
    llm=None,
    progress: Progress = None,
) -> RunBundle:
    """Screen the market, then run the full pipeline on the shortlist only."""
    screen = screen_market(filters, offline=offline, use_cache=not no_cache, progress=progress)
    symbols = [c.symbol for c in screen.selected]
    for c in screen.selected:
        config.universe[c.symbol] = make_template_profile(
            c.symbol, c.name, "neutral", sector=c.sector
        )
    if not symbols:
        index_bars = fetch_index(use_cache=not no_cache, offline=offline)
        index_snap = snapshot(index_bars, "sh000001", "上证指数", None, None)
        bundle = RunBundle(results=[], debates={}, index=index_snap, config=config)
    else:
        if progress:
            progress(90, f"对 {len(symbols)} 只推荐票跑完整研究")
        bundle = run_scan(
            config, symbols=symbols, offline=offline, no_cache=no_cache,
            rounds=rounds, llm=llm, progress=progress, template="neutral",
        )
    bundle.screen = screen
    return bundle


def run_daily(
    config: AppConfig,
    profile_key: str | None = None,
    max_position_wan: float | None = None,
    offline: bool = False,
    no_cache: bool = False,
    rounds: int = 2,
    llm=None,
    use_strategy: bool = False,
    progress: Progress = None,
) -> RunBundle:
    """One post-close run: holdings actions + one new-position pick.

    use_strategy=True makes the new-position pick require a current strategy
    B signal. It does NOT change holdings actions or the rule-based score.
    """
    cfg, profile = apply_profile(config, profile_key, max_position_wan)
    held = [s for s, p in cfg.portfolio.positions.items() if p.quantity > 0]

    def mapped(lo: int, hi: int):
        def cb(pct: int, msg: str) -> None:
            if progress:
                progress(lo + int((hi - lo) * max(0, min(100, pct)) / 100), msg)
        return cb

    if held:
        if progress:
            progress(2, f"分析持仓 {len(held)} 只")
        holdings_bundle = run_scan(
            cfg, symbols=held, offline=offline, no_cache=no_cache,
            rounds=rounds, llm=llm, progress=mapped(2, 40), template="neutral",
        )
    else:
        index_bars = fetch_index(use_cache=not no_cache, offline=offline)
        index_snap = snapshot(index_bars, "sh000001", "上证指数", None, None)
        holdings_bundle = RunBundle(results=[], debates={}, index=index_snap, config=cfg)

    held_set = set(held)
    watch_symbols = [s for s in (cfg.watchlist or []) if s and s not in held_set]
    if watch_symbols:
        if progress:
            progress(38, f"分析自选 {len(watch_symbols)} 只")
        watch_bundle = run_scan(
            cfg, symbols=watch_symbols, offline=offline, no_cache=no_cache,
            rounds=rounds, llm=llm, progress=mapped(38, 52), template="neutral",
        )
    else:
        watch_bundle = RunBundle(results=[], debates={}, index=holdings_bundle.index, config=cfg)

    if progress:
        progress(54, "全市场选股 + 完整研究")
    screen_bundle = screen_and_run(
        cfg, profile.screen, offline=offline, no_cache=no_cache,
        rounds=rounds, llm=llm, progress=mapped(54, 90),
    )

    pick_results = [r for r in screen_bundle.results if r.snapshot.symbol not in held_set]
    strategy_filtered = False
    strategy_blocked = False
    if use_strategy:
        try:
            from .strategy_lab import active_strategy, latest_signal
            st = active_strategy()
            if st and st.get("template"):
                strategy_filtered = True
                before = len(pick_results)
                kept = []
                cutoff = date.today() - timedelta(days=7)
                for r in pick_results:
                    sig = latest_signal(
                        r.snapshot.symbol, st["template"], st.get("params"),
                        offline=offline, rules=st.get("rules"),
                    )
                    try:
                        fresh = bool(sig and date.fromisoformat(str(sig.get("date"))[:10]) >= cutoff)
                    except Exception:  # noqa: BLE001
                        fresh = bool(sig)
                    if sig and sig.get("type") == "B" and fresh:
                        kept.append(r)
                pick_results = kept
                strategy_blocked = before > 0 and not kept
        except Exception:  # noqa: BLE001
            strategy_filtered = False
    results = []
    seen = set()
    for r in holdings_bundle.results + watch_bundle.results + pick_results:
        sym = r.snapshot.symbol
        if sym not in seen:
            seen.add(sym)
            results.append(r)
    debates = dict(holdings_bundle.debates)
    for dct in (watch_bundle.debates, screen_bundle.debates):
        for sym, d in dct.items():
            if sym not in held_set:
                debates[sym] = d
    idx = screen_bundle.index
    market = f"上证 {idx.close:.2f}（{idx.change_pct:+.2f}%）"
    generated_at = datetime.now().isoformat(timespec="seconds")
    # Cash is derived from total stock-account capital and current position value
    # unless the user explicitly chose manual cash.
    by_sym = {r.snapshot.symbol: r for r in holdings_bundle.results}
    position_mv = 0.0
    for sym, pos in cfg.portfolio.positions.items():
        if pos.quantity <= 0:
            continue
        r = by_sym.get(sym)
        px = r.snapshot.close if r is not None else pos.cost
        position_mv += pos.quantity * px / 10000
    if cfg.portfolio.cash_mode == "manual":
        cash = float(cfg.portfolio.cash_wan)
    else:
        cash = max(0.0, float(cfg.portfolio.capital_wan) - position_mv)
    brief = build_brief(
        holdings_bundle.results, pick_results, cfg, profile,
        market=market, generated_at=generated_at, cash_wan=cash,
        watch_results=watch_bundle.results,
    )
    if strategy_filtered:
        if strategy_blocked:
            brief.no_pick_reason = "当前启用策略没有新的 B 信号，策略过滤后今天不建仓。"
            brief.summary = brief.summary.replace(
                "今天没有同时满足分数、风控和仓位的标的。",
                "当前策略没有新的 B 信号。",
            )
        elif brief.new_pick is not None:
            brief.summary = brief.summary.replace(
                "新仓：", "新仓（策略 B）："
            )
    if progress:
        progress(96, "生成今日建议")
    return RunBundle(
        results=results, debates=debates, index=idx, config=cfg,
        llm_stats=screen_bundle.llm_stats, screen=screen_bundle.screen,
        brief=brief,
    )


def run_bt(config: AppConfig, symbols: list[str] | None = None, offline: bool = False) -> pd.DataFrame:
    symbols = symbols or config.active_symbols
    index_bars = fetch_index(days=config.backtest.history_days, use_cache=True, offline=offline)
    bars = {}
    for sym in symbols:
        try:
            bars[sym] = fetch_bars(
                sym, days=config.backtest.history_days, use_cache=True, offline=offline
            )
        except Exception:  # noqa: BLE001
            continue
    return run_backtest(bars, index_bars, forward_days=config.backtest.forward_days)


def save_decisions(results: list[ResearchResult], config: AppConfig) -> None:
    if not (config.memory.enabled and config.memory.auto_save):
        return
    store = MemoryStore(config.memory)
    for r in results:
        store.save(r, config.source)


def review_decisions(config: AppConfig, offline: bool = False) -> int:
    if not (config.memory.enabled and config.memory.auto_review):
        return 0
    return len(MemoryStore(config.memory).review_all(config.memory.horizon_days, offline))


def result_payload(r: ResearchResult, debate: Debate | None = None, position=None) -> dict:
    s, p = r.snapshot, r.proposal
    reports = {
        k: {
            "score": round(v.score, 1),
            "positives": v.positives,
            "negatives": v.negatives,
        }
        for k, v in r.reports.items()
    }
    pos_payload = None
    if position is not None and getattr(position, "quantity", 0) > 0:
        qty = float(position.quantity)
        cost = float(position.cost)
        mv = qty * s.close
        pnl = mv - qty * cost if cost > 0 else None
        pnl_pct = pnl / (qty * cost) if (cost > 0 and qty * cost) else None
        pos_payload = {
            "quantity": qty,
            "cost": cost,
            "market_value": round(mv, 2),
            "pnl": round(pnl, 2) if pnl is not None else None,
            "pnl_pct": round(pnl_pct, 4) if pnl_pct is not None else None,
            "cost_stop": round(cost * 0.92, 2) if cost > 0 else None,
        }

    if debate is not None:
        bull = [a.text for a in debate.bull_args[:4]]
        bear = [a.text for a in debate.bear_args[:4]]
    else:
        bull = (r.reports["技术面"].positives[:2] + r.reports["基本面"].positives[:2]) or list(r.profile.bull)
        bear = (r.reports["技术面"].negatives[:2] + r.reports["基本面"].negatives[:2]) or list(r.profile.bear)
    return {
        "symbol": s.symbol,
        "code": s.symbol[2:],
        "name": s.name,
        "sector": r.profile.sector,
        "role": r.profile.role,
        "composite": round(r.composite, 1),
        "raw_composite": round(r.raw_composite, 1),
        "stance": r.stance,
        "research_stance": r.research_stance or r.stance,
        "risk_decision": asdict(r.risk_decision) if r.risk_decision else None,
        "confidence": round(r.confidence, 2),
        "price": round(s.close, 2),
        "change_pct": round(float(s.change_pct), 2),
        "trend": s.trend,
        "entry_low": round(p.entry_low, 2),
        "entry_high": round(p.entry_high, 2),
        "stop": round(p.stop, 2),
        "stop_pct": round(p.stop_pct, 4),
        "tp1": round(p.tp1, 2),
        "tp2": round(p.tp2, 2),
        "rr": round(p.rr, 2) if p.rr == p.rr else None,
        "position_wan": round(p.position_wan, 1),
        "target_wan": round(r.target_wan, 1),
        "overlap_penalty": round(r.overlap_penalty, 1),
        "risk_flags": r.risk_flags,
        "bull": bull,
        "bear": bear,
        "news": r.news[:5],
        "invalidation": r.profile.invalidation,
        "profile_source": r.profile.source,
        "position": pos_payload,
        "reports": reports,
        "memo": r.memo.to_dict() if r.memo else None,
        "rationale": r.rationale,
        "debate": [
            {"round": sp.round, "side": sp.side, "text": sp.text,
             "source": getattr(sp, "source", "rule")}
            for sp in (debate.transcript if debate else [])
        ],
        "debate_verdict": (
            debate.verdict.to_dict()
            if debate is not None and debate.verdict is not None else None
        ),
    }


def bundle_payload(bundle: RunBundle) -> dict:
    bt = []
    if bundle.backtest is not None and not bundle.backtest.empty:
        bt = bundle.backtest.where(pd.notnull(bundle.backtest), None).to_dict("records")
    idx = bundle.index
    positions = bundle.config.portfolio.positions if bundle.config else {}
    results_payload = []
    total_mv = 0.0
    total_cost = 0.0
    held = 0
    for r in sorted(bundle.results, key=lambda x: x.composite, reverse=True):
        pos = positions.get(r.snapshot.symbol)
        results_payload.append(result_payload(r, bundle.debates.get(r.snapshot.symbol), pos))
        if pos is not None and getattr(pos, "quantity", 0) > 0:
            held += 1
            total_mv += pos.quantity * r.snapshot.close
            total_cost += pos.quantity * pos.cost
    portfolio = {
        "positions_count": held,
        "market_value": round(total_mv, 2),
        "cost": round(total_cost, 2),
        "pnl": round(total_mv - total_cost, 2),
        "pnl_pct": round((total_mv - total_cost) / total_cost, 4) if total_cost > 0 else None,
    }
    return {
        "generated_at": bundle.generated_at,
        "index": {
            "close": round(idx.close, 2),
            "change_pct": round(idx.change_pct, 2),
            "ret20": round(idx.ret20, 4),
            "dd60": round(idx.dd60, 4),
        },
        "portfolio": portfolio,
        "llm": bundle.llm_stats,
        "screen": bundle.screen.to_dict() if bundle.screen else None,
        "brief": bundle.brief.to_dict() if bundle.brief else None,
        "results": results_payload,
        "backtest": bt,
    }
