"""Announcement / news layer (Eastmoney announcements).

The analyst only uses public announcements (title + date).  Sentiment is a
transparent keyword score, not a black-box NLP model.  If the endpoint fails,
the layer returns an empty list and the technical/fundamental evidence still
works.
"""
from __future__ import annotations

import json
import urllib.request
from dataclasses import dataclass, asdict
from datetime import date
from pathlib import Path

from .data import CACHE, _get

POSITIVE = (
    "回购", "增持", "中标", "预增", "扭亏", "分红", "签约", "获批",
    "突破", "涨价", "战略合作", "股权激励", "增资", "投产", "订单",
)
NEGATIVE = (
    "减持", "亏损", "预亏", "立案", "处罚", "退市", "诉讼", "下调",
    "降价", "事故", "风险提示", "质押", "冻结", "终止", "问询",
)


@dataclass
class NewsItem:
    date: str
    title: str
    source: str = "公告"
    score: int = 0
    url: str = ""
    event: str = "其他"


EVENT_RULES = (
    ("回购", ("回购",)),
    ("增持", ("增持", "一致行动人增持")),
    ("减持", ("减持", "清仓")),
    ("业绩预增", ("预增", "扭亏", "业绩增长")),
    ("业绩预亏", ("预亏", "亏损", "业绩下滑")),
    ("中标/订单", ("中标", "订单", "签约", "合同")),
    ("分红", ("分红", "派息", "利润分配")),
    ("立案/处罚", ("立案", "处罚", "问询", "警示")),
    ("诉讼/风险", ("诉讼", "冻结", "质押", "退市", "事故")),
    ("重组/并购", ("重组", "并购", "收购", "资产注入")),
    ("股权激励", ("股权激励", "员工持股")),
)


def classify_event(title: str) -> str:
    for event, keys in EVENT_RULES:
        if any(k in title for k in keys):
            return event
    return "其他"


def classify(title: str) -> int:
    pos = sum(1 for k in POSITIVE if k in title)
    neg = sum(1 for k in NEGATIVE if k in title)
    if pos and not neg:
        return 2
    if neg and not pos:
        return -2
    return 0


def news_score(items: list[NewsItem]) -> int:
    return max(-10, min(10, sum(i.score for i in items)))


def summarize(items: list[NewsItem], limit: int = 5) -> list[str]:
    out = []
    for i in items[:limit]:
        flag = "正向" if i.score > 0 else ("负向" if i.score < 0 else "中性")
        out.append(f"{i.date} [{i.event}] {i.title}（{flag}）")
    return out


def _cache_path(symbol: str) -> Path:
    return CACHE / f"news_{symbol}.json"


def _load_cache(path: Path) -> list[NewsItem]:
    if not path.exists():
        return []
    try:
        raw = json.loads(path.read_text(encoding="utf-8"))
        return [NewsItem(**x) for x in raw.get("items", [])]
    except Exception:  # noqa: BLE001
        return []


def fetch_announcements(
    symbol: str, limit: int = 8, use_cache: bool = True, offline: bool = False
) -> list[NewsItem]:
    path = _cache_path(symbol)
    if offline:
        return _load_cache(path)[:limit]
    if use_cache and path.exists():
        try:
            raw = json.loads(path.read_text(encoding="utf-8"))
            if raw.get("saved_at") == date.today().isoformat():
                return [NewsItem(**x) for x in raw.get("items", [])][:limit]
        except Exception:  # noqa: BLE001
            pass

    code = symbol[2:]
    url = (
        "https://np-anotice-stock.eastmoney.com/api/security/ann?"
        f"sr=-1&page_size={limit}&page_index=1&ann_type=A&client_source=web&stock_list={code}"
    )
    try:
        text = _get(url, referer="https://data.eastmoney.com/")
        data = json.loads(text)
        rows = data.get("data", {}).get("list", []) or []
        items: list[NewsItem] = []
        for it in rows:
            title = (it.get("title") or it.get("title_ch") or "").strip()
            if not title:
                continue
            d = (it.get("notice_date") or "")[:10]
            art = it.get("art_code", "")
            items.append(
                NewsItem(
                    date=d,
                    title=title,
                    source="公告",
                    score=classify(title),
                    url=f"https://data.eastmoney.com/notices/detail/{code}/{art}.html",
                    event=classify_event(title),
                )
            )
        path.write_text(
            json.dumps({"saved_at": date.today().isoformat(), "items": [asdict(x) for x in items]},
                       ensure_ascii=False, indent=2),
            encoding="utf-8",
        )
        return items[:limit]
    except Exception:  # noqa: BLE001
        return _load_cache(path)[:limit]
