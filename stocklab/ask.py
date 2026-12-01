"""Internal-first A-share Q&A. Rules fallback when LLM is disabled or fails."""
from __future__ import annotations

import json
import re
from dataclasses import replace
from datetime import datetime
from pathlib import Path

from .config import load_config
from .data import fetch_bars, fetch_quotes
from .indicators import snapshot
from .llm import LLMClient
from .market import market_overview
from .analysis_store import get_report, latest_for_symbol
from .news import fetch_announcements
from .public_info import fetch_public_news
from .stock_search import search as search_stocks
from .risk import build_risk
from .strategy_lab import active_strategy, latest_signal

ROOT = Path(__file__).resolve().parent.parent
LAST_RUN = ROOT / "reports" / "web_last_run.json"


def _detect_symbol(question: str, explicit: str, cfg) -> str | None:
    from .quant.universe import normalize
    if explicit:
        return normalize(explicit)
    m = re.search(r"(?:sh|sz|bj)?(\d{6})", question)
    if m:
        return normalize(m.group(1))
    names = {}
    for s, p in cfg.portfolio.positions.items():
        names[s] = s
    for s in cfg.watchlist:
        names[s] = s
    try:
        if LAST_RUN.exists():
            data = json.loads(LAST_RUN.read_text(encoding="utf-8"))
            for r in data.get("results", []):
                if r.get("symbol") and r.get("name"):
                    names[r["name"]] = r["symbol"]
    except Exception:  # noqa: BLE001
        pass
    for name, sym in sorted(names.items(), key=lambda x: -len(x[0])):
        if name and name in question:
            return sym
    # Full Chinese name not in the personal config: use the cached A-share list.
    try:
        from .screener import fetch_market_snapshot
        rows, _ = fetch_market_snapshot(offline=True)
        for r in sorted(rows, key=lambda x: -len(str(x.name or ""))):
            if r.name and str(r.name) in question:
                return r.symbol
    except Exception:  # noqa: BLE001
        pass
    # English / pinyin abbreviation, e.g. "maotai", "gzmt".
    for token in re.findall(r"[A-Za-z]{2,12}", question):
        try:
            found = search_stocks(token, 1)
            if found:
                return found[0]["symbol"]
        except Exception:  # noqa: BLE001
            continue
    return None



def _trade_calc(question: str, symbol: str, cfg) -> str | None:
    """Deterministic position math for questions like '40.5 卖出 300 股'."""
    q = question or ""
    action = None
    qty = None
    m_sell = re.search(r"(?:卖出|卖|减仓|止盈)\s*(\d+)\s*股", q)
    m_buy = re.search(r"(?:买入|买|加仓)\s*(\d+)\s*股", q)
    if m_sell:
        action, qty = "sell", int(m_sell.group(1))
    elif m_buy:
        action, qty = "buy", int(m_buy.group(1))
    if not action or not qty:
        return None
    price = None
    for pat in (
        r"(?:在|以|按)?\s*(\d+(?:\.\d+)?)\s*元\s*(?:的?价格)?\s*(?:卖出|卖|买入|买)",
        r"(\d+(?:\.\d+)?)\s*(?:的?价格|价位)\s*(?:卖出|卖|买入|买)",
        r"(?:价格|价位)\s*(\d+(?:\.\d+)?)",
        r"(\d+(?:\.\d+)?)\s*(?:卖出|卖|买入|买)",
    ):
        m = re.search(pat, q)
        if m:
            price = float(m.group(1))
            break
    if price is None:
        nums = [float(x) for x in re.findall(r"\d+(?:\.\d+)?", q)]
        nums = [x for x in nums if abs(x - qty) > 1e-9]
        if nums:
            price = nums[-1]
    if price is None:
        return "需要你给出成交价格（元），我才能算卖出后的成本。"
    cfg_pos = cfg.portfolio.positions.get(symbol)
    if cfg_pos is None or float(cfg_pos.quantity or 0) <= 0:
        return "系统里没有这只票的持仓记录；先在「设置 → 编辑持仓」录入数量和成本，或在问题里写清持仓股数和成本。"
    held = float(cfg_pos.quantity)
    cost = float(cfg_pos.cost)
    if action == "sell":
        if qty > held + 1e-9:
            return f"你目前只有 {held:.0f} 股，不能卖出 {qty} 股。"
        after = held - qty
        proceeds = price * qty
        realized = (price - cost) * qty
        remaining_basis = cost * after
        diluted = (cost * held - proceeds) / after if after > 0 else None
        lines = [
            "这是持仓成本计算，不需要大模型心算。",
            "",
            "按平均成本法：",
            f"- 卖出 {qty} 股，成交价 {price:.2f} 元，回款 {proceeds:,.2f} 元",
            f"- 剩余 {after:.0f} 股，成本价仍是 {cost:.2f} 元",
            f"- 已实现盈亏 {realized:+,.2f} 元（{(realized / (cost * qty) * 100) if cost else 0:+.2f}%）",
            f"- 剩余持仓的原始成本金额 {remaining_basis:,.2f} 元",
        ]
        if after > 0 and diluted is not None:
            lines += [
                "",
                "如果你的券商显示“摊薄成本/保本价”：",
                f"- 摊薄成本 = ({cost:.2f} × {held:.0f} − {price:.2f} × {qty}) ÷ {after:.0f} = {diluted:.2f} 元",
                f"- 之后股价高于 {diluted:.2f} 元，这笔剩余仓位整体才算不亏。",
            ]
        lines += ["", "注意：平均成本法下成本价不变；摊薄成本会因卖出价高于/低于成本而变化。"]
        return "\n".join(lines)
    else:
        after = held + qty
        new_cost = (cost * held + price * qty) / after
        return "\n".join([
            "这是持仓成本计算，不需要大模型心算。",
            "",
            f"- 买入 {qty} 股，成交价 {price:.2f} 元，投入 {price * qty:,.2f} 元",
            f"- 买入后共 {after:.0f} 股",
            f"- 新的平均成本 = ({cost:.2f} × {held:.0f} + {price:.2f} × {qty}) ÷ {after:.0f} = {new_cost:.2f} 元",
        ])


def _last_analysis(symbol: str, report_id: str = "") -> dict | None:
    # The saved report is the source of truth for "追问 AI", so scores match
    # exactly what the user is looking at. Only fall back to the last daily run.
    try:
        rep = get_report(report_id) if report_id else latest_for_symbol(symbol)
        if rep and (rep.get("result") or {}).get("symbol") == symbol:
            return rep["result"]
        # A stale/mismatched report id must not silently fall back to a different
        # daily run; use this symbol's latest saved report instead.
        rep = latest_for_symbol(symbol)
        if rep and (rep.get("result") or {}).get("symbol") == symbol:
            return rep["result"]
    except Exception:  # noqa: BLE001
        pass
    try:
        data = json.loads(LAST_RUN.read_text(encoding="utf-8"))
    except Exception:  # noqa: BLE001
        return None
    for r in data.get("results", []):
        if r.get("symbol") == symbol:
            return r
    return None


def _symbol_context(symbol: str, cfg, question: str = "", report_id: str = "") -> tuple[list[str], dict]:
    lines, src = [], {}
    q = fetch_quotes([symbol]).get(symbol)
    if q:
        src["quote"] = "腾讯实时"
        lines.append(f"[内部-行情] {q.name} 现价 {q.price:.2f}，涨跌 {q.change_pct:+.2f}%，量比 {q.volume_ratio:.2f}，换手 {q.turnover:.2f}%")
    else:
        lines.append("[内部-行情] 缺少实时行情")
    try:
        bars = fetch_bars(symbol, days=160, use_cache=True, offline=False)
        snap = snapshot(bars, symbol, getattr(q, "name", symbol), None, q)
        src["technical"] = "日线技术"
        lines.append(
            f"[内部-技术] 趋势 {snap.trend}，MA20 {snap.ma20:.2f}，MA60 {snap.ma60:.2f}，"
            f"RSI14 {snap.rsi14:.1f}，20日涨幅 {snap.ret20:+.2f}%，60日回撤 {snap.dd60:.2f}%"
        )
    except Exception:  # noqa: BLE001
        lines.append("[内部-技术] 技术数据不可用")
    try:
        from .money import fetch_money_flow
        mf = fetch_money_flow(symbol) or {}
        big = mf.get("big_net")
        total = mf.get("total_net")
        if big is not None or total is not None:
            src["money"] = "资金流"
            lines.append(
                f"[内部-资金] 主力净额 {big/1e8:+.2f} 亿" if big is not None else "[内部-资金] 主力净额缺失"
            )
            if total is not None:
                lines[-1] += f"，总净额 {total/1e8:+.2f} 亿"
    except Exception:  # noqa: BLE001
        pass
    try:
        from .market import market_overview
        from .screener import sector_hint
        sec = sector_hint(getattr(q, "name", ""))
        m = market_overview()
        secs = (m.get("top_sectors") or []) + (m.get("bottom_sectors") or [])
        hit = next((x for x in secs if x.get("sector") == sec), None)
        if hit:
            src["sector"] = "板块"
            lines.append(f"[内部-板块] {sec} 平均 {hit.get('avg_change'):+.2f}%，个股 {getattr(q, 'change_pct', 0):+.2f}%")
    except Exception:  # noqa: BLE001
        pass
    pos = cfg.portfolio.positions.get(symbol)
    if pos and pos.quantity > 0:
        pnl = (q.price - pos.cost) / pos.cost * 100 if (q and pos.cost) else 0
        lines.append(f"[内部-持仓] 持仓 {pos.quantity:.0f} 股，成本 {pos.cost:.2f}，浮动 {pnl:+.2f}%")
    else:
        lines.append("[内部-持仓] 当前未持有")
    st = active_strategy()
    if st:
        try:
            sig = latest_signal(symbol, st["template"], st["params"], rules=st.get("rules"))
            if sig and sig.get("latest"):
                l = sig["latest"]
                lines.append(f"[内部-策略] {st.get('name')} 最新 {l.get('type')}（{l.get('date')}，{l.get('price')}）")
                src["strategy"] = "策略信号"
        except Exception:  # noqa: BLE001
            pass
    ana = _last_analysis(symbol, report_id)
    if ana:
        src["analysis"] = "系统分析"
        lines.append(
            f"[内部-研究] 综合 {ana.get('composite')}，结论 {ana.get('stance')}，"
            f"买区 {ana.get('entry_low')}-{ana.get('entry_high')}，止损 {ana.get('stop')}；"
            f"理由：{str(ana.get('rationale') or '')[:240]}"
        )
        flags = ana.get("risk_flags") or []
        if flags:
            lines.append("[内部-风险] " + "；".join(str(x) for x in flags[:5]))
        reports = ana.get("reports") or {}
        scores = "；".join(f"{k}{v.get('score')}" for k, v in reports.items() if isinstance(v, dict))
        if scores:
            lines.append(f"[内部-评分] {scores}")
    else:
        lines.append("[内部-研究] 还没有这只票的完整研究，只能给行情/技术/策略快照")
    try:
        anns = fetch_announcements(symbol, limit=3)
        if anns:
            src["public"] = "公开公告"
            lines.append("[公开-公告] " + "；".join(f"{a.date} {a.title}" for a in anns))
    except Exception:  # noqa: BLE001
        pass
    try:
        name = getattr(q, "name", "") if q else ""
        pubs = fetch_public_news(symbol=symbol, name=name, query=question, limit=4)
        if pubs:
            src["public_news"] = "公开新闻"
            lines.append("[公开-新闻] " + "；".join(
                f"{x.date} {x.time} {x.title}（{x.source} {x.url}）" for x in pubs
            ))
    except Exception:  # noqa: BLE001
        pass
    return lines, src


def _rule_answer(question: str, symbol: str | None, lines: list[str], risk: dict, report_id: str = "") -> str:
    if symbol:
        ana = _last_analysis(symbol, report_id)
        name = next((ln.split("] ")[1].split(" 现价")[0] for ln in lines if "[内部-行情]" in ln and "现价" in ln), symbol)
        if ana:
            stance = str(ana.get("stance") or "")
            comp = ana.get("composite")
            head = f"{name}：系统研究结论为 {stance}（综合 {comp}）。"
        else:
            head = f"{name}：目前没有完整研究，先按行情/技术/策略快照判断。"
        body = []
        for ln in lines:
            if ln.startswith(("[内部-技术]", "[内部-持仓]", "[内部-策略]", "[内部-资金]", "[内部-板块]")):
                body.append(ln.split("] ", 1)[-1])
        warn = "；".join((risk.get("warnings") or [])[:3]) or "组合层面暂无硬告警"
        pub = [ln.split("] ", 1)[-1] for ln in lines if ln.startswith("[公开-")]
        return (
            f"{head}\n\n【系统内依据】\n" + "\n".join(f"- {x}" for x in body) +
            (f"\n\n【公开信息】\n" + "\n".join(f"- {x}" for x in pub) if pub else "") +
            f"\n\n【组合风险】\n- {warn}\n\n【结论】\n"
            "要执行的话，先看买区、止损和单票仓位上限。"
        )
    idx = next((x for x in (risk.get("warnings") or []) if "现金" in x), "")
    market = next((ln.split("] ", 1)[-1] for ln in lines if ln.startswith("[内部-市场]")), "")
    strategy_lines = [ln.split("] ", 1)[-1] for ln in lines if ln.startswith("[内部-策略")]
    research_lines = [ln.split("] ", 1)[-1] for ln in lines if ln.startswith("[内部-研究]")]
    pub = [ln.split("] ", 1)[-1] for ln in lines if ln.startswith("[公开-")]
    extra = ""
    if pub:
        extra += "\n- 公开信息：" + "；".join(pub[:3])
    if strategy_lines:
        extra += "\n- 策略：" + "；".join(strategy_lines[:4])
    if research_lines:
        extra += "\n- 最近研究：" + "；".join(research_lines[:3])
    return (
        f"先看市场和组合，不追单一结论。\n\n"
        f"- 市场：{market or '数据暂缺'}\n"
        f"- 总资产 {risk.get('total_value', 0):,.0f} 元，仓位约 {risk.get('market_value', 0)/max(1, risk.get('total_value', 1))*100:.1f}%\n"
        f"- 单票最大 {risk.get('max_weight', 0)*100:.1f}%，行业最大 {risk.get('max_sector', 0)*100:.1f}%\n"
        f"- 组合告警：{'；'.join((risk.get('warnings') or [])[:3]) or '暂无'}\n"
        f"{('- ' + idx) if idx else ''}{extra}\n"
        "需要具体标的或买卖计算，直接继续问。"
    )


def answer(question: str, explicit_symbol: str = "", config_path=None, report_id: str = "") -> dict:
    q = (question or "").strip()
    if not q:
        raise ValueError("问题不能为空")
    cfg = load_config(config_path) if config_path else load_config()
    symbol = _detect_symbol(q, explicit_symbol, cfg)
    if not symbol:
        # If only one holding exists, infer it; otherwise ask for the ticker.
        held = [s for s, p in cfg.portfolio.positions.items() if p.quantity > 0]
        if len(held) == 1 and re.search(r"(卖出|买入|加仓|减仓)", q):
            symbol = held[0]
    if symbol:
        calc = _trade_calc(q, symbol, cfg)
        if calc:
            return {
                "ok": True, "mode": "calc", "symbol": symbol, "answer": calc,
                "sources": ["持仓计算"], "context": "",
                "as_of": datetime.now().isoformat(timespec="seconds"), "model": None,
            }
    lines: list[str] = []
    sources: list[str] = []
    risk = {}
    try:
        risk = build_risk(config_path)
        sources.append("组合风控")
        lines.append(
            f"[内部-组合] 总资产 {risk.get('total_value', 0):,.0f}，持仓市值 {risk.get('market_value', 0):,.0f}，"
            f"现金 {risk.get('cash', 0):,.0f}，最大单票 {risk.get('max_weight', 0)*100:.1f}%，"
            f"最大行业 {risk.get('max_sector', 0)*100:.1f}%"
        )
        for p in (risk.get("positions") or [])[:10]:
            lines.append(
                f"[内部-持仓明细] {p.get('name')}({p.get('symbol')}) {p.get('quantity'):.0f} 股，"
                f"成本 {p.get('cost')}，现价 {p.get('price')}，浮动 {p.get('pnl_pct')}，"
                f"权重 {p.get('weight', 0)*100:.1f}%，行业 {p.get('sector')}"
            )
        if risk.get("warnings"):
            lines.append("[内部-组合风险] " + "；".join(risk["warnings"][:5]))
    except Exception:  # noqa: BLE001
        pass
    try:
        m = market_overview()
        idx = m.get("index") or {}
        sources.append("市场广度")
        lines.append(
            f"[内部-市场] 上证 {idx.get('close')}（{idx.get('change_pct')}%），涨 {m.get('up')} / 跌 {m.get('down')}，"
            f"涨停 {m.get('limit_up')} / 跌停 {m.get('limit_down')}，"
            "领涨 " + "、".join(f"{x['sector']}{x['avg_change']:+.2f}%" for x in (m.get("top_sectors") or [])[:3])
        )
    except Exception:  # noqa: BLE001
        pass
    if symbol:
        sl, src = _symbol_context(symbol, cfg, q, report_id)
        lines.extend(sl)
        sources.extend(src.values())
    else:
        st = active_strategy()
        if st:
            lines.append(f"[内部-策略] 已启用：{st.get('name')}（{st.get('template')}）")
            for s in list(cfg.portfolio.positions)[:4] + list(cfg.watchlist)[:6]:
                try:
                    sig = latest_signal(s, st["template"], st["params"], rules=st.get("rules"))
                    if sig and sig.get("latest"):
                        l = sig["latest"]
                        lines.append(f"[内部-策略信号] {s} {l.get('type')}（{l.get('date')}，{l.get('price')}）")
                except Exception:  # noqa: BLE001
                    continue
            sources.append("策略信号")
        try:
            data = json.loads(LAST_RUN.read_text(encoding="utf-8"))
            for r in (data.get("results") or [])[:6]:
                lines.append(
                    f"[内部-研究] {r.get('name')}({r.get('code')}) {r.get('stance')}，综合 {r.get('composite')}，"
                    f"现价 {r.get('price')}，理由：{str(r.get('rationale') or '')[:160]}"
                )
            if data.get("generated_at"):
                sources.append("最近一次研究")
        except Exception:  # noqa: BLE001
            pass
        try:
            pubs = fetch_public_news(query=q, limit=6)
            if pubs:
                sources.append("公开新闻")
                lines.append("[公开-新闻] " + "；".join(
                    f"{x.date} {x.time} {x.title}（{x.source} {x.url}）" for x in pubs
                ))
        except Exception:  # noqa: BLE001
            pass
    context = "\n".join(lines)
    # Q&A is independent from the "LLM debate" switch: if a key exists, use it;
    # otherwise fall back to local rules. This keeps the feature usable either way.
    llm = LLMClient(replace(cfg.llm, enabled=True))
    if llm.enabled:
        system = (
            "你是A股研究助手。必须优先使用给出的[内部]数据，内部不够时才用[公开]公告；"
            "不得编造数据，不得给具体买卖指令，只给研究判断、风险和观察点。"
            "回答用中文，先给结论，再给依据，最后给风险/观察点。关键结论标注[内部]或[公开]。"
        )
        user = f"用户问题：{q}\n\n可用数据：\n{context}\n\n如果数据不足，直接说明缺什么。"
        out = llm.chat(system, user)
        if out:
            return {
                "ok": True, "mode": "llm", "symbol": symbol, "answer": out,
                "sources": list(dict.fromkeys(sources)), "context": context,
                "as_of": datetime.now().isoformat(timespec="seconds"),
                "model": cfg.llm.model,
            }
    return {
        "ok": True, "mode": "rules", "symbol": symbol,
        "answer": _rule_answer(q, symbol, lines, risk, report_id),
        "sources": list(dict.fromkeys(sources)), "context": context,
        "as_of": datetime.now().isoformat(timespec="seconds"),
        "model": None,
    }
