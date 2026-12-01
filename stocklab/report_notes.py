"""Deterministic report notes: risks, catalysts, checklist and data limits.

The notes only describe evidence that is already in the analysis result. They do
not change the score, stance, entry/stop levels or position sizing. Missing data
is reported as missing instead of being turned into a fake risk or catalyst.
"""
from __future__ import annotations

import re
from datetime import datetime
from typing import Any
from zoneinfo import ZoneInfo

from .news import classify, classify_event

LEVEL_ORDER = {"高": 0, "中": 1, "低": 2}
STATUS_ORDER = {"fail": 0, "warn": 1, "pass": 2, "unknown": 3}

HIGH_RISK_WORDS = (
    "减持", "立案", "处罚", "退市", "诉讼", "冻结", "质押",
    "亏损", "预亏", "暴雷", "违规", "业绩下滑",
)
MEDIUM_RISK_WORDS = (
    "下滑", "承压", "偏高", "风险", "跌破", "跑输", "流出",
    "不确定", "低于", "下降",
)
DATA_GAP_WORDS = (
    "没有最新财报", "未取得最新财报", "财报数据缺失", "无法取得最新财报",
)
COVERAGE_LIMITS = (
    ("财报", "增长和估值判断只能参考，建议仓位应下调。"),
    ("公告", "减持、诉讼、业绩预告等事件风险无法排查。"),
    ("公开新闻", "舆情和催化无法验证。"),
    ("资金流", "主力资金方向无法确认。"),
    ("板块", "相对板块强弱无法判断。"),
)
LEVEL_LABELS = {"pass": "通过", "warn": "需留意", "fail": "不通过", "unknown": "数据不足"}
INHERENT_LIMITS = (
    ("财报口径", "只有最新一期主要指标，不能做多年财务趋势和完整现金流判断；长期估值结论只能参考。"),
    ("公告/新闻", "公告只取标题和摘要，公开新闻为免费检索；全文和覆盖不保证，事件影响需核对原文。"),
    ("行情深度", "免费行情不是 Level-2；盘中成交量不完整，逐笔成交和筹码分布不可得。"),
)


def _num(value: Any) -> float | None:
    if value is None:
        return None
    try:
        x = float(value)
    except (TypeError, ValueError):
        return None
    return None if x != x else x


def _text(value: Any) -> str:
    return str(value or "").strip()


def _norm(text: str) -> str:
    return re.sub(r"[\s，。；：、,.;:!！?？|]+", "", text).lower()


def _add(items: list[dict], seen: set[str], item: dict) -> None:
    text = _text(item.get("text"))
    if not text:
        return
    key = _norm(text)
    if not key or key in seen:
        return
    seen.add(key)
    items.append(item)


def _is_data_gap(text: str) -> bool:
    return any(w in text for w in DATA_GAP_WORDS)


def _risk_level(text: str) -> str:
    if any(w in text for w in HIGH_RISK_WORDS):
        return "高"
    if any(w in text for w in MEDIUM_RISK_WORDS):
        return "中"
    return "低"


def _fmt_number(value: float | None, digits: int = 2) -> str:
    return "—" if value is None else f"{value:.{digits}f}"


def _fmt_money(value: float | None) -> str:
    if value is None:
        return "—"
    size = abs(value)
    if size >= 1e8:
        return f"{value / 1e8:.2f} 亿"
    if size >= 1e4:
        return f"{value / 1e4:.0f} 万"
    return f"{value:.0f} 元"


def _last_close(kline: list[dict]) -> float | None:
    for row in reversed(kline or []):
        close = _num(row.get("close"))
        if close is not None:
            return close
    return None


def _pct_change(kline: list[dict], days: int) -> float | None:
    closes = [_num(row.get("close")) for row in kline or []]
    closes = [x for x in closes if x is not None]
    if len(closes) <= days or closes[-days - 1] == 0:
        return None
    return (closes[-1] / closes[-days - 1] - 1) * 100


def _intraday_partial(kline: list[dict]) -> bool:
    """True when the latest daily bar is today's unfinished session."""
    if not kline:
        return False
    last = _text(kline[-1].get("date"))[:10]
    if not last:
        return False
    now = datetime.now(ZoneInfo("Asia/Shanghai"))
    return last == now.strftime("%Y-%m-%d") and (now.hour, now.minute) < (15, 5)


def _volume_ratio(kline: list[dict]) -> float | None:
    vols = [_num(row.get("volume")) for row in (kline or []) if _num(row.get("volume"))]
    if len(vols) < 6:
        return None
    baseline = sum(vols[-6:-1]) / 5
    if baseline <= 0:
        return None
    return vols[-1] / baseline


def _technical_risks(result: dict, kline: list[dict], enriched: dict) -> list[dict]:
    out: list[dict] = []
    seen: set[str] = set()
    levels = enriched.get("levels") or {}
    price = _num(result.get("price")) or _last_close(kline)
    stop = _num(result.get("stop"))
    ma20 = _num(levels.get("ma20"))
    ma60 = _num(levels.get("ma60"))

    if price is not None and stop is not None and price < stop:
        _add(out, seen, {
            "level": "高", "source": "技术",
            "text": f"现价 {_fmt_number(price)} 已跌破止损参考 {_fmt_number(stop)}",
        })
    elif price is not None and ma20 is not None and price < ma20:
        _add(out, seen, {
            "level": "中", "source": "技术",
            "text": f"收盘 {_fmt_number(price)} 在 MA20 {_fmt_number(ma20)} 下方",
        })
    if ma20 is not None and ma60 is not None and ma20 < ma60:
        _add(out, seen, {
            "level": "中", "source": "技术",
            "text": f"MA20 {_fmt_number(ma20)} 低于 MA60 {_fmt_number(ma60)}，中期均线偏弱",
        })
    ret5 = _pct_change(kline, 5)
    if ret5 is not None and ret5 <= -5:
        _add(out, seen, {
            "level": "中", "source": "技术",
            "text": f"近 5 个交易日下跌 {ret5:.1f}%，短线走弱",
        })
    return out


def _event_lines(items: list[dict]) -> tuple[list[dict], list[dict]]:
    negative: list[dict] = []
    positive: list[dict] = []
    for raw in items or []:
        if not isinstance(raw, dict):
            continue
        title = _text(raw.get("title"))
        if not title:
            continue
        score = _num(raw.get("score"))
        event = _text(raw.get("event")) or classify_event(title)
        if score is None:
            # Public news has no explicit score; reuse the same keyword rules.
            score = classify(title + " " + _text(raw.get("summary")))
        item = {"title": title, "event": event, "score": score}
        if score < 0:
            negative.append(item)
        elif score > 0:
            positive.append(item)
    return negative, positive


def build_risks(result: dict, kline: list[dict], enriched: dict) -> list[dict]:
    risks: list[dict] = []
    seen: set[str] = set()
    memo = result.get("memo") or {}

    for raw in memo.get("risks") or []:
        text = _text(raw)
        if not text or _is_data_gap(text):
            continue
        _add(risks, seen, {
            "level": _risk_level(text),
            "source": "公告" if text.startswith("公告") else "财务",
            "text": text,
        })

    for raw in result.get("risk_flags") or []:
        text = _text(raw)
        if not text:
            continue
        close_stop = any(w in text for w in ("止损", "超限", "集中", "仓位"))
        _add(risks, seen, {
            "level": "高" if close_stop else "中",
            "source": "风控",
            "text": text,
        })

    for item in _technical_risks(result, kline, enriched):
        _add(risks, seen, item)

    money = enriched.get("money") or {}
    big_net = _num(money.get("big_net"))
    if big_net is not None and big_net < 0:
        _add(risks, seen, {
            "level": "中" if abs(big_net) >= 1e8 else "低",
            "source": "资金",
            "text": f"主力净流出 {_fmt_money(abs(big_net))}",
        })

    sector = enriched.get("sector") or {}
    relative = _num(sector.get("relative"))
    if relative is not None and relative <= -2:
        _add(risks, seen, {
            "level": "低", "source": "板块",
            "text": f"个股跑输所属板块 {abs(relative):.2f} 个百分点",
        })

    neg_ann, _ = _event_lines(result.get("news") or [])
    for item in neg_ann[:2]:
        _add(risks, seen, {
            "level": _risk_level(item["title"]),
            "source": "公告",
            "text": f"{item['event']}：{item['title']}",
        })
    neg_news, _ = _event_lines(enriched.get("public_news") or [])
    for item in neg_news[:1]:
        _add(risks, seen, {
            "level": _risk_level(item["title"]),
            "source": "新闻",
            "text": f"{item['event']}：{item['title']}",
        })

    risks.sort(key=lambda x: LEVEL_ORDER.get(x.get("level"), 9))
    return risks[:4]


def build_catalysts(result: dict, kline: list[dict], enriched: dict) -> list[dict]:
    out: list[dict] = []
    seen: set[str] = set()
    memo = result.get("memo") or {}

    for raw in memo.get("catalysts") or []:
        text = _text(raw)
        if not text:
            continue
        if text.startswith("公告"):
            source = "公告"
        elif any(w in text for w in ("PE", "PB", "估值", "股息", "ROE")):
            source = "财务"
        else:
            source = "研究"
        _add(out, seen, {"source": source, "text": text})

    _, pos_news = _event_lines(enriched.get("public_news") or [])
    for item in pos_news[:1]:
        _add(out, seen, {
            "source": "新闻",
            "text": f"{item['event']}：{item['title']}",
        })

    money = enriched.get("money") or {}
    big_net = _num(money.get("big_net"))
    if big_net is not None and big_net > 0:
        _add(out, seen, {"source": "资金", "text": f"主力净流入 {_fmt_money(big_net)}"})

    levels = enriched.get("levels") or {}
    price = _num(result.get("price")) or _last_close(kline)
    ma20 = _num(levels.get("ma20"))
    ma60 = _num(levels.get("ma60"))
    if price is not None and ma20 is not None and ma60 is not None and price > ma20 and ma20 > ma60:
        _add(out, seen, {
            "source": "技术",
            "text": f"站上 MA20 {_fmt_number(ma20)}，且 MA20 高于 MA60 {_fmt_number(ma60)}",
        })

    sector = enriched.get("sector") or {}
    relative = _num(sector.get("relative"))
    if relative is not None and relative >= 2:
        _add(out, seen, {
            "source": "板块",
            "text": f"个股跑赢所属板块 {relative:.2f} 个百分点",
        })
    return out[:4]


def _check(name: str, status: str, note: str, source: str) -> dict:
    return {"name": name, "status": status, "note": note,
            "source": source, "label": LEVEL_LABELS.get(status, "")}


def build_checks(result: dict, kline: list[dict], enriched: dict) -> list[dict]:
    checks: list[dict] = []
    memo = result.get("memo") or {}
    levels = enriched.get("levels") or {}
    price = _num(result.get("price")) or _last_close(kline)
    ma20 = _num(levels.get("ma20"))
    ma60 = _num(levels.get("ma60"))

    if price is None or ma20 is None or ma60 is None:
        checks.append(_check("趋势", "unknown", "缺少收盘价或 MA20/MA60 数据", "技术"))
    elif price > ma20 and ma20 > ma60:
        checks.append(_check(
            "趋势", "pass",
            f"收盘 {_fmt_number(price)} 在 MA20 {_fmt_number(ma20)} 上方，MA20 高于 MA60 {_fmt_number(ma60)}",
            "技术",
        ))
    elif price > ma20:
        checks.append(_check(
            "趋势", "warn",
            f"站上 MA20 {_fmt_number(ma20)}，但 MA20 低于 MA60 {_fmt_number(ma60)}",
            "技术",
        ))
    else:
        checks.append(_check(
            "趋势", "fail",
            f"收盘 {_fmt_number(price)} 在 MA20 {_fmt_number(ma20)} 下方",
            "技术",
        ))

    money = enriched.get("money") or {}
    big_net = _num(money.get("big_net"))
    if big_net is None:
        checks.append(_check("资金", "unknown", "资金流数据缺失，无法确认主力方向", "资金"))
    elif big_net > 0:
        checks.append(_check("资金", "pass", f"主力净流入 {_fmt_money(big_net)}", "资金"))
    else:
        checks.append(_check("资金", "warn", f"主力净流出 {_fmt_money(abs(big_net))}", "资金"))

    ratio = _num(levels.get("volume_ratio")) or _volume_ratio(kline)
    if _intraday_partial(kline):
        checks.append(_check("量能", "unknown", "盘中成交量不完整，量比等收盘后再看", "技术"))
    elif ratio is None:
        checks.append(_check("量能", "unknown", "缺少成交量数据", "技术"))
    elif ratio >= 1.0:
        checks.append(_check("量能", "pass", f"最新量是前 5 日均量的 {ratio:.2f} 倍", "技术"))
    elif ratio >= 0.8:
        checks.append(_check("量能", "warn", f"量比 {ratio:.2f}，量能一般", "技术"))
    else:
        checks.append(_check("量能", "warn", f"量比 {ratio:.2f}，明显缩量", "技术"))

    valuation = _text(memo.get("valuation"))
    growth = _text(memo.get("growth"))
    growth_weak = bool(re.search(r"同比\s*-\d", growth)) or any(
        w in growth for w in ("下滑", "承压", "下降", "负增长")
    )
    if not valuation:
        checks.append(_check("估值/增长", "unknown", "没有财报或估值数据", "财务"))
    elif "偏高" in valuation:
        checks.append(_check("估值/增长", "fail", valuation, "财务"))
    elif "偏低" in valuation:
        if growth_weak:
            checks.append(_check("估值/增长", "warn", f"{valuation}；但增长为负，低估值需验证", "财务"))
        else:
            checks.append(_check("估值/增长", "pass", valuation, "财务"))
    elif "中性" in valuation:
        checks.append(_check("估值/增长", "warn", valuation, "财务"))
    else:
        checks.append(_check("估值/增长", "unknown", valuation, "财务"))

    ann_neg, ann_pos = _event_lines(result.get("news") or [])
    pub_neg, pub_pos = _event_lines(enriched.get("public_news") or [])
    neg_count = len(ann_neg) + len(pub_neg)
    pos_count = len(ann_pos) + len(pub_pos)
    if neg_count:
        first = (ann_neg or pub_neg)[0]
        checks.append(_check(
            "事件面", "fail",
            f"发现 {neg_count} 条负向事件，最近：{first['event']}：{first['title']}",
            "公告/新闻",
        ))
    elif pos_count:
        checks.append(_check(
            "事件面", "pass", f"公告/新闻正向 {pos_count} 条，未发现负向事件", "公告/新闻",
        ))
    else:
        checks.append(_check("事件面", "unknown", "没有可判定的正向或负向公告/新闻", "公告/新闻"))

    coverage = enriched.get("coverage") or {}
    essential = ("行情技术", "财报", "公告", "资金流")
    missing = [name for name in essential if not coverage.get(name)]
    if not missing:
        checks.append(_check("数据完整", "pass", "行情、财报、公告、资金流均已纳入", "数据"))
    elif len(missing) >= 3:
        checks.append(_check("数据完整", "fail", f"缺少：{'、'.join(missing)}", "数据"))
    else:
        checks.append(_check("数据完整", "warn", f"缺少：{'、'.join(missing)}", "数据"))

    return checks


def build_data_limits(result: dict, kline: list[dict], enriched: dict) -> list[dict]:
    limits: list[dict] = []
    coverage = enriched.get("coverage") or {}
    for name, impact in COVERAGE_LIMITS:
        if not coverage.get(name):
            limits.append({"item": name, "impact": impact})
    for item, impact in INHERENT_LIMITS:
        if item == "财报口径" and not coverage.get("财报"):
            continue
        if item == "公告/新闻" and not coverage.get("公告") and not coverage.get("公开新闻"):
            continue
        if item == "行情深度" and not coverage.get("行情技术"):
            continue
        limits.append({"item": item, "impact": impact})
    if len(kline or []) < 60:
        limits.append({
            "item": "历史 K 线",
            "impact": "不足 60 日，MA60 和 60 日高低点不可用",
        })
    if not coverage.get("行情技术"):
        limits.append({
            "item": "Level-2 / 筹码",
            "impact": "免费数据不含逐笔成交和筹码分布，获利盘、机构成本无法验证",
        })
    return limits

def build_notes(result: dict, kline: list[dict], enriched: dict) -> dict:
    """Build all report notes from data already present in the result."""
    return {
        "risk_alerts": build_risks(result, kline, enriched),
        "catalysts": build_catalysts(result, kline, enriched),
        "checks": build_checks(result, kline, enriched),
        "data_limits": build_data_limits(result, kline, enriched),
    }
