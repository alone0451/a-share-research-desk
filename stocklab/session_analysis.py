"""Session-specific plans: auction / midday / tail, distinct from full daily."""
from __future__ import annotations

from datetime import datetime

from .brief import ACTION_LABEL, WATCH_LABEL, build_brief
from .config import load_config
from .data import fetch_minute_bars, fetch_quotes
from .strategy import apply_profile
from .service import RunBundle, bundle_payload, run_scan


def _market_context(session: str) -> dict:
    symbols = ("sh000001", "sz399001", "sz399006", "sh000688", "sh000016", "sh000300")
    indices = []
    try:
        quotes = fetch_quotes(list(symbols))
        for sym in symbols:
            q = quotes.get(sym)
            if q:
                indices.append({"symbol": sym, "name": q.name, "close": q.price,
                                "change_pct": q.change_pct, "open": q.open,
                                "prev_close": q.prev_close, "high": q.high, "low": q.low,
                                "volume_ratio": q.volume_ratio})
    except Exception:  # noqa: BLE001
        pass
    news = []
    try:
        from .public_info import fetch_public_news
        market_kw = ("A股", "沪指", "上证", "深证", "创业板", "科创板", "北证",
                     "板块", "涨停", "跌停", "个股", "央行", "证监会", "发改委",
                     "财政部", "北向", "融资", "两市")
        skip_kw = ("美股", "港股", "标普", "纳斯达克", "沙特", "原油", "黄金",
                   "比特币", "欧股", "日股", "日本股市", "欧洲股市")
        for x in fetch_public_news(limit=12):
            text = f"{x.title} {x.summary}"
            if any(k in text for k in skip_kw):
                continue
            if not any(k in text for k in market_kw):
                continue
            news.append({"date": x.date, "time": x.time, "title": x.title,
                         "source": x.source, "url": x.url})
            if len(news) >= 5:
                break
    except Exception:  # noqa: BLE001
        pass
    intraday = {}
    if session in ("午间", "收盘", "尾盘"):
        try:
            bars = fetch_minute_bars("sh000001", "m1", 240)
            if not bars.empty:
                today = bars["date"].dt.date.max()
                b = bars[bars["date"].dt.date == today]
                if not b.empty:
                    intraday = {"open": float(b["open"].iloc[0]), "high": float(b["high"].max()),
                                "low": float(b["low"].min()), "last": float(b["close"].iloc[-1]),
                                "bars": len(b)}
        except Exception:  # noqa: BLE001
            pass
    try:
        from .market import market_overview
        breadth = market_overview()
    except Exception:  # noqa: BLE001
        breadth = {}
    advice = {
        "集合竞价": "盘前只看竞价方向和竞价量，不追高；开盘后再确认。",
        "午间": "看上午区间、量能和持仓上午表现，下午再决定是否调整。",
        "尾盘": "看尾盘承接和明日预期，避免最后几分钟追涨杀跌。",
        "收盘": "复盘今日，生成明日计划。",
    }.get(session, "盘中观察。")
    note = "09:25 免费竞价快照 + 09:15–09:25 每 3 秒轨迹；不是逐笔委托。"
    return {"session": session, "indices": indices, "intraday": intraday,
            "breadth": breadth, "news": news, "advice": advice,
            "data_note": note if session == "集合竞价" else "",
            "as_of": datetime.now().isoformat(timespec="seconds")}


def _override(brief, session: str) -> None:
    for h in brief.holdings:
        chg = getattr(h, "change_pct", None)
        if session == "集合竞价":
            if h.action in ("ADD", "BUY"):
                h.action = "WAIT"; h.action_label = ACTION_LABEL["WAIT"]
                h.action_detail = "盘前不追，等开盘确认"
            if chg is not None and chg <= -3 and h.action in ("HOLD", "WAIT", "ADD"):
                h.action = "TRIM"; h.action_label = ACTION_LABEL["TRIM"]
                h.action_detail = f"竞价低开 {chg:.2f}%，先减风险"
        elif session in ("午间", "尾盘"):
            if h.action in ("ADD", "BUY") and chg is not None and chg > 3:
                h.action = "WAIT"; h.action_label = ACTION_LABEL["WAIT"]
                h.action_detail = "盘中已冲高，等回踩"
    for w in brief.watchlist:
        chg = getattr(w, "change_pct", None)
        if session == "集合竞价" and w.action == "BUY":
            w.action = "WAIT"; w.action_label = WATCH_LABEL["WAIT"]
            w.action_detail = "盘前等开盘确认"
        elif session in ("午间", "尾盘") and w.action == "BUY" and chg is not None and chg > 4:
            w.action = "WAIT"; w.action_label = WATCH_LABEL["WAIT"]
            w.action_detail = "盘中已冲高，等回踩"


def _auction_rows(symbols: list[str], brief) -> list[dict]:
    from .data import fetch_quotes
    try:
        from .auction_tracker import summarize as summarize_track
        track = summarize_track()
    except Exception:  # noqa: BLE001
        track = {}
    try:
        quotes = fetch_quotes(symbols) if symbols else {}
    except Exception:  # noqa: BLE001
        quotes = {}
    actions = {}
    for h in brief.holdings:
        actions[h.symbol] = (h.action_label, h.action_detail)
    for w in brief.watchlist:
        actions[w.symbol] = (w.action_label, w.action_detail)
    rows = []
    for sym in symbols:
        q = quotes.get(sym)
        if q is None:
            continue
        gap = float(q.change_pct or 0)
        vr = float(q.volume_ratio or 0)
        if gap >= 5:
            bias, plan = "高开过多", "不追高；防冲高回落，等回踩均价再判断"
        elif gap >= 2:
            bias, plan = "高开偏强", "看开盘 30 分钟能否站稳均价；不追第一波"
        elif gap >= 0.5:
            bias, plan = "小幅高开", "看承接；放量站稳昨收偏强"
        elif gap <= -5:
            bias, plan = "低开过深", "先看能否快速收回 3%；否则减风险"
        elif gap <= -2:
            bias, plan = "低开偏弱", "看承接；跌破昨低则弱"
        elif gap <= -0.5:
            bias, plan = "小幅低开", "看能否收回昨收；缩量止跌可等"
        else:
            bias, plan = "平开", "等方向；量能放大再跟随"
        if vr >= 1.5:
            plan += "；竞价量比偏高，波动会放大"
        label, detail = actions.get(sym, ("", ""))
        tr = track.get(sym) or {}
        path = tr.get("path") or ""
        if path == "冲高回落":
            bias = "冲高回落"
            plan += "；竞价轨迹冲高回落，开盘别追"
        elif path == "探底回升":
            bias = "探底回升"
            plan += "；竞价轨迹探底回升，看开盘承接"
        elif path == "震荡上行":
            plan += "；竞价轨迹逐步上行"
        elif path == "震荡下行":
            plan += "；竞价轨迹逐步下行"
        if tr.get("note"):
            plan += f"；{tr['note']}（{tr.get('last5_change', 0):+.2f}%）"
        rows.append({
            "symbol": sym, "name": q.name, "price": q.price, "prev_close": q.prev_close,
            "gap_pct": round(gap, 2), "volume_ratio": round(vr, 2),
            "bias": bias, "plan": plan, "action_label": label, "action_detail": detail,
            "track_path": path, "track_points": tr.get("points"),
            "track_last5": tr.get("last5_change"), "track_note": tr.get("note"),
            "track_high": tr.get("track_high"), "track_low": tr.get("track_low"),
        })
    return rows


def run_session(config_path, session: str, offline: bool = False) -> dict:
    cfg = load_config(config_path)
    cfg, profile = apply_profile(cfg, cfg.profile, None)
    held = [s for s, p in cfg.portfolio.positions.items() if p.quantity > 0]
    watch = [s for s in (cfg.watchlist or []) if s not in held]
    symbols = list(dict.fromkeys(held + watch))
    if symbols:
        bundle = run_scan(cfg, symbols=symbols, offline=offline, rounds=1, llm=None, template="neutral")
        by_sym = {r.snapshot.symbol: r for r in bundle.results}
        holdings_results = [by_sym[s] for s in held if s in by_sym]
        watch_results = [by_sym[s] for s in watch if s in by_sym]
    else:
        from .data import fetch_index
        from .indicators import snapshot
        idx = fetch_index(offline=offline)
        index_snap = snapshot(idx, "sh000001", "上证指数", None, None)
        bundle = RunBundle(results=[], debates={}, index=index_snap, config=cfg)
        holdings_results, watch_results = [], []
    by_sym = {r.snapshot.symbol: r for r in holdings_results}
    pos_mv = sum(p.quantity * (by_sym[s].snapshot.close if s in by_sym else p.cost)
                 for s, p in cfg.portfolio.positions.items() if p.quantity > 0)
    cash = max(0.0, cfg.portfolio.capital_wan - pos_mv / 10000)
    no_pick = ("盘前只做计划，不做新仓；开盘后再确认。" if session == "集合竞价"
               else "午间/尾盘不做新仓；等下一次确认。")
    brief = build_brief(
        holdings_results, [], cfg, profile,
        market=f"{session} · 指数见市场上下文",
        generated_at=datetime.now().isoformat(timespec="seconds"),
        cash_wan=cash, watch_results=watch_results,
    )
    brief.no_pick_reason = no_pick
    brief.watchlist = [w for w in brief.watchlist]
    _override(brief, session)
    # Rebuild the one-line summary after session overrides.
    hc = {}
    for h in brief.holdings:
        hc[h.action] = hc.get(h.action, 0) + 1
    wc = {}
    for w in brief.watchlist:
        wc[w.action] = wc.get(w.action, 0) + 1
    brief.summary = (
        f"{profile.label}｜{session}：持仓 {len(brief.holdings)} 只；"
        f"自选 {len(brief.watchlist)} 只；新仓：不建仓（{no_pick}）。"
    )
    bundle.brief = brief
    payload = bundle_payload(bundle)
    payload["session"] = session
    payload["mode"] = "session"
    payload["market_context"] = _market_context(session)
    payload["auction"] = _auction_rows(symbols, brief) if session == "集合竞价" else []
    return payload
