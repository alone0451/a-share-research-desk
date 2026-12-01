"""Deterministic market review: score, chapters and a concrete next-day plan.

The review is intentionally rule-based.  It never invents news or sector
catalysts: when the free feeds do not provide enough evidence, the text says
so and the conclusion is limited to price/breadth structure.
"""
from __future__ import annotations

from statistics import mean


def _num(value) -> float | None:
    try:
        return float(value)
    except (TypeError, ValueError):
        return None


def _fmt_pct(value) -> str:
    n = _num(value)
    return "—" if n is None else f"{n:+.2f}%"


def _fmt_price(value) -> str:
    n = _num(value)
    return "—" if n is None else f"{n:.2f}"


def _clamp(value: float, low: float = 0.0, high: float = 100.0) -> float:
    return max(low, min(high, value))


def _index_amplitude(row: dict) -> float | None:
    high, low, prev = _num(row.get("high")), _num(row.get("low")), _num(row.get("prev_close"))
    if high is None or low is None or not prev:
        return None
    return round((high - low) / prev * 100, 2)


def _score(indices: list[dict], breadth: dict) -> tuple[int | None, str, str, list[str]]:
    changes = [c for c in (_num(q.get("change_pct")) for q in indices) if c is not None]
    up = int(_num(breadth.get("up")) or 0)
    down = int(_num(breadth.get("down")) or 0)
    limit_up = int(_num(breadth.get("limit_up")) or 0)
    limit_down = int(_num(breadth.get("limit_down")) or 0)
    total = up + down
    if not changes and not total:
        return None, "数据不足", "—", ["行情和涨跌家数都没有取到，今天不做方向判断。"]

    ratio = (up / total) if total else 0.5
    avg_change = mean(changes) if changes else 0.0
    # 50 is neutral.  Breadth is the most important, then index direction,
    # then the limit-up/down spread (sentiment tail).
    breadth_part = ratio * 100
    index_part = _clamp(50 + avg_change * 8)
    limit_part = _clamp(50 + (limit_up - limit_down) * 0.35)
    score = int(round(breadth_part * 0.55 + index_part * 0.30 + limit_part * 0.15))
    if score >= 75:
        label = "强势，可进攻"
    elif score >= 60:
        label = "偏强，持有为主"
    elif score >= 45:
        label = "震荡，控制仓位"
    elif score >= 30:
        label = "偏弱，防守"
    else:
        label = "弱势，轻仓/空仓"

    reasons = []
    if total:
        reasons.append(f"上涨 {up} / 下跌 {down}，上涨占比 {ratio:.0%}")
    if changes:
        reasons.append(f"主要指数平均 {avg_change:+.2f}%")
    if limit_up or limit_down:
        reasons.append(f"涨停 {limit_up} / 跌停 {limit_down}，差值 {limit_up - limit_down:+d}")
    return score, label, "", reasons


def _position_range(score: int | None) -> str:
    if score is None:
        return "以观察为主"
    if score >= 75:
        return "5-7成"
    if score >= 60:
        return "4-6成"
    if score >= 45:
        return "3-5成"
    if score >= 30:
        return "2-4成"
    return "0-2成"


def _tone(up: int, down: int, avg_change: float | None) -> str:
    total = up + down
    ratio = (up / total) if total else 0.5
    if ratio >= 0.7 and (avg_change is None or avg_change > 0.3):
        return "普涨，市场情绪偏强"
    if ratio <= 0.3 and (avg_change is None or avg_change < -0.3):
        return "普跌，市场情绪偏弱"
    if avg_change is not None and avg_change < 0:
        return "跌多涨少，情绪偏弱"
    if avg_change is not None and avg_change > 0:
        return "涨多跌少，情绪偏暖"
    return "涨跌分化，方向不算一致"


def _index_table(indices: list[dict]) -> list[dict]:
    rows = []
    for q in indices:
        close = _num(q.get("close"))
        if close is None:
            continue
        rows.append({
            "symbol": q.get("symbol"),
            "name": q.get("name") or "",
            "close": close,
            "change_pct": _num(q.get("change_pct")),
            "open": _num(q.get("open")),
            "high": _num(q.get("high")),
            "low": _num(q.get("low")),
            "prev_close": _num(q.get("prev_close")),
            "amplitude": _index_amplitude(q),
            "volume_ratio": _num(q.get("volume_ratio")),
        })
    return rows


def _index_section(indices: list[dict]) -> str:
    rows = [q for q in indices if q.get("change_pct") is not None]
    if not rows:
        return "指数数据缺失，今天无法判断权重与成长风格的相对强弱。"
    ordered = sorted(rows, key=lambda q: q["change_pct"])
    strongest, weakest = ordered[-1], ordered[0]
    spread = strongest["change_pct"] - weakest["change_pct"]
    if all(q["change_pct"] < 0 for q in rows):
        direction = "主要指数全线下跌"
    elif all(q["change_pct"] > 0 for q in rows):
        direction = "主要指数全线上涨"
    else:
        direction = "指数涨跌不一"
    text = (
        f"{direction}。最强 {strongest.get('name')} {_fmt_pct(strongest.get('change_pct'))}，"
        f"最弱 {weakest.get('name')} {_fmt_pct(weakest.get('change_pct'))}，首尾差 {spread:.2f} 个百分点。"
    )
    sh = next((q for q in rows if q.get("symbol") == "sh000001"), None)
    growth = next((q for q in rows if q.get("symbol") == "sz399006"), None)
    if sh and growth:
        diff = (growth["change_pct"] or 0) - (sh["change_pct"] or 0)
        if diff > 0.5:
            text += f" 创业板比上证强 {diff:.2f} 个百分点，成长风格占优。"
        elif diff < -0.5:
            text += f" 上证比创业板强 {abs(diff):.2f} 个百分点，权重风格占优。"
        else:
            text += " 上证与创业板表现接近，风格不明显。"
    amps = [q for q in indices if q.get("amplitude") is not None]
    if amps:
        largest = max(amps, key=lambda q: q["amplitude"])
        text += f" 振幅最大 {largest.get('name')} {largest['amplitude']:.2f}%，波动主要来自这里。"
    return text


def _sector_section(top: list[dict], bottom: list[dict]) -> str:
    if not top and not bottom:
        return "没有取到板块数据，今天不判断主线，只按指数和涨跌家数控制仓位。"
    top_txt = "、".join(
        f"{x.get('sector')} {_fmt_pct(x.get('avg_change'))}"
        for x in top[:3] if x.get("sector")
    ) or "—"
    bottom_rows = [x for x in bottom[:2] if x.get("sector")]
    bottom_txt = "、".join(f"{x.get('sector')} {_fmt_pct(x.get('avg_change'))}" for x in bottom_rows) or "—"
    text = f"按个股名称粗分，领涨：{top_txt}；相对落后：{bottom_txt}。"
    if top:
        text += " 先看领涨方向能否连续两天走强；只有一天冲高，按轮动对待。"
    if bottom_rows and any((_num(x.get("avg_change")) or 0) < 0 for x in bottom_rows):
        text += " 领跌方向不急着抄底，等它先止跌。"
    return text


def _money_section(score: int | None, label: str, reasons: list[str], breadth: dict) -> str:
    up = int(_num(breadth.get("up")) or 0)
    down = int(_num(breadth.get("down")) or 0)
    limit_up = int(_num(breadth.get("limit_up")) or 0)
    limit_down = int(_num(breadth.get("limit_down")) or 0)
    ratio = (up / down) if down else None
    parts = []
    if ratio is not None:
        parts.append(f"涨跌比 {ratio:.2f}")
    parts.append(f"涨停 {limit_up} 家 / 跌停 {limit_down} 家")
    if score is not None:
        parts.append(f"盘面信号 {score}/100（{label}）")
    text = "，".join(parts) + "。"
    if up and down and up > down * 1.8:
        text += " 上涨家数明显占优，赚钱效应扩散；但普涨日次日容易出现分化，不追高。"
    elif up and down and down > up * 1.8:
        text += " 下跌家数明显占优，赚钱效应偏弱；先控制仓位，等涨跌家数改善。"
    elif limit_down > limit_up:
        text += " 跌停多于涨停，短线风险偏好偏低，别接加速下跌的票。"
    elif limit_up > limit_down * 3 and limit_up >= 40 and up < down:
        text += " 涨停不少、但上涨家数偏少，属于少数方向的结构性情绪，不是全面转强；只做有承接的强势方向，别把局部热度当普涨。"
    elif limit_up > limit_down * 3 and limit_up >= 40:
        text += " 涨停明显多于跌停，短线情绪偏热；只做有承接的主线，不追一致性高潮。"
    else:
        text += " 多空都不极端，属于震荡结构；仓位比方向更重要。"
    return text


def _news_section(news: list[dict]) -> str:
    rows = [x for x in news if isinstance(x, dict) and x.get("title")]
    if not rows:
        return "本次没有取得可核验的市场新闻。下面的判断只基于指数、涨跌家数和板块相对强弱，不把涨跌归因于具体消息，避免编造催化。"
    picked = rows[:3]
    lines = []
    for x in picked:
        stamp = " ".join(str(x.get(k) or "").strip() for k in ("date", "time")).strip()
        src = f"（{x.get('source')}）" if x.get("source") else ""
        lines.append(f"{stamp} {x.get('title')}{src}".strip())
    return "公开快讯：" + "；".join(lines) + "。这些只是资讯标题，是否构成催化要回看原文，不能直接当买卖依据。"


def _plan_section(score: int | None, label: str, indices: list[dict], top: list[dict], bottom: list[dict]) -> str:
    pos = _position_range(score)
    if score is None:
        bias = "数据不足，今天以观察为主，不新增仓位。"
    elif score >= 75:
        bias = "可以进攻，但不追高；优先做有持续性的主线，分批建仓。"
    elif score >= 60:
        bias = "偏强，持有为主；回踩不破关键位再考虑加，不追一致性高潮。"
    elif score >= 45:
        bias = "震荡，控制仓位；等指数和涨跌家数同向再提高仓位。"
    elif score >= 30:
        bias = "偏弱，防守优先；减少新开仓，持仓跌破止损先执行。"
    else:
        bias = "弱势，轻仓或空仓；不接飞刀，等止跌信号。"
    text = f"结论：{bias} 建议仓位 {pos}。"
    focus = [x.get("sector") for x in top[:2] if x.get("sector") and (_num(x.get("avg_change")) or 0) > 0]
    avoid = [x.get("sector") for x in bottom[:2] if x.get("sector") and (_num(x.get("avg_change")) or 0) < 0]
    if focus:
        text += f" 重点关注：{'、'.join(focus)}能否延续。"
    if avoid:
        text += f" 回避：{'、'.join(avoid)}的短线杀跌。"
    sh = next((q for q in indices if q.get("symbol") == "sh000001"), None)
    low = _num((sh or {}).get("low"))
    if low:
        text += f" 失效条件：上证跌破今日低点 {low:.2f}，且涨跌家数继续恶化，视为弱势延续，仓位再降一档。"
    return text


def _risks(score: int | None, indices: list[dict], breadth: dict, news: list[dict]) -> list[str]:
    up = int(_num(breadth.get("up")) or 0)
    down = int(_num(breadth.get("down")) or 0)
    limit_up = int(_num(breadth.get("limit_up")) or 0)
    limit_down = int(_num(breadth.get("limit_down")) or 0)
    rows = [q for q in indices if q.get("change_pct") is not None]
    out = []
    if rows and all((q.get("change_pct") or 0) < 0 for q in rows) and up > down:
        out.append("指数全线下跌但上涨家数更多，可能是权重拖累；这种背离若持续，指数还有补跌风险。")
    if rows and all((q.get("change_pct") or 0) > 0 for q in rows) and down > up:
        out.append("指数上涨但下跌家数更多，赚钱效应没有跟上，谨防指数冲高回落。")
    if rows and all((q.get("change_pct") or 0) < 0 for q in rows):
        out.append("主要指数全线下跌，权重和成长都没有扛住；反弹首先要看指数能否收回今日开盘附近。")
    if up and down and down > up * 1.3:
        out.append(f"下跌 {down} 家、上涨 {up} 家，亏钱面偏大；弱市里个股反弹的持续性通常有限。")
    if limit_up > limit_down * 3 and up and down and up < down and limit_up >= 40:
        out.append(f"涨停 {limit_up} 家但上涨家数只有 {up} 家，热度集中在少数方向；追高容易买在分歧点。")
    if limit_down >= 20:
        out.append(f"跌停 {limit_down} 家，局部流动性风险仍在；持仓要先看止损，不补弱势票。")
    if limit_up >= 80 and limit_down <= 5:
        out.append(f"涨停 {limit_up} 家、跌停 {limit_down} 家，情绪处于高分位；次日高开分化概率不低。")
    if score is not None and score < 50:
        out.append("盘面信号低于 50，反弹持续性需要次日确认；不要把单日反抽当反转。")
    if not news:
        out.append("新闻数据缺失，板块涨跌的具体催化无法验证；本报告不对消息面做强归因。")
    out.append("板块按个股名称粗分，只能看相对强弱，不能替代行业/概念板块的精确排名。")
    return out[:5]


def _data_notes(indices: list[dict], breadth: dict, news: list[dict]) -> list[str]:
    notes = []
    if not indices:
        notes.append("指数行情缺失，指数结构判断不可用。")
    if not breadth.get("up") and not breadth.get("down"):
        notes.append("涨跌家数缺失，市场宽度判断不可用。")
    elif breadth.get("as_of"):
        notes.append(f"涨跌家数时间：{breadth.get('as_of')}（{breadth.get('source') or '免费行情'}）。")
    notes.append("免费行情不含 Level-2 逐笔成交和筹码分布；盘中成交量也可能不完整。")
    if not news:
        notes.append("公开新闻未取到，消息催化一节只能留空说明，不能补写。")
    return notes


def build_market_review(payload: dict) -> dict:
    mc = (payload or {}).get("market_context") or {}
    indices = _index_table(mc.get("indices") or [])
    breadth = mc.get("breadth") or {}
    news = mc.get("news") or []
    up = int(_num(breadth.get("up")) or 0)
    down = int(_num(breadth.get("down")) or 0)
    changes = [q["change_pct"] for q in indices if q.get("change_pct") is not None]
    avg_change = mean(changes) if changes else None
    score, label, _, reasons = _score(indices, breadth)
    tone = _tone(up, down, avg_change)
    top = breadth.get("top_sectors") or []
    bottom = breadth.get("bottom_sectors") or []
    idx_txt = "、".join(
        f"{q.get('name')}{_fmt_pct(q.get('change_pct'))}" for q in indices[:3]
    )
    summary = tone + "。"
    if idx_txt:
        summary += f" 指数：{idx_txt}。"
    if up or down:
        summary += f" 上涨 {up} 家，下跌 {down} 家；涨停 {int(_num(breadth.get('limit_up')) or 0)} 家，"
        summary += f"跌停 {int(_num(breadth.get('limit_down')) or 0)} 家。"
    if top:
        summary += " 领涨：" + "、".join(
            f"{x.get('sector')}{_fmt_pct(x.get('avg_change'))}" for x in top[:3]
        ) + "。"
    if bottom:
        summary += " 领跌：" + "、".join(
            f"{x.get('sector')}{_fmt_pct(x.get('avg_change'))}" for x in bottom[:2]
        ) + "。"

    sections = [
        {
            "key": "overview",
            "title": "一、盘面总览",
            "body": (
                f"今天是「{tone}」。"
                + (f" 主要指数平均 {avg_change:+.2f}%。" if avg_change is not None else "")
                + f" 全市场上涨 {up} 家、下跌 {down} 家，涨停 {int(_num(breadth.get('limit_up')) or 0)} 家、"
                  f"跌停 {int(_num(breadth.get('limit_down')) or 0)} 家。"
                + (" 这是普涨结构，重点看次日能否延续。" if up > down * 1.8 else "")
                + (" 这是普跌结构，先防守，不急着抄底。" if down > up * 1.8 else "")
            ),
        },
        {"key": "indices", "title": "二、指数结构", "body": _index_section(indices)},
        {"key": "sectors", "title": "三、板块主线", "body": _sector_section(top, bottom)},
        {"key": "money", "title": "四、资金与情绪", "body": _money_section(score, label, reasons, breadth)},
        {"key": "news", "title": "五、消息催化", "body": _news_section(news)},
        {"key": "plan", "title": "六、明日计划", "body": _plan_section(score, label, indices, top, bottom)},
    ]
    return {
        "headline": tone,
        "summary": summary,
        "score": score,
        "score_label": label,
        "score_reasons": reasons,
        "position_range": _position_range(score),
        "indices": indices,
        "breadth": breadth,
        "top_sectors": top,
        "bottom_sectors": bottom,
        "news": news,
        "sections": sections,
        "risks": _risks(score, indices, breadth, news),
        "data_notes": _data_notes(indices, breadth, news),
    }
