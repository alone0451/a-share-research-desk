"""Free public news for the Q&A context: Eastmoney 7x24 + Sina finance feed.

No API key. Public pages may change/limit; failures return an empty list.
"""
from __future__ import annotations

import html
import json
import re
import time
import urllib.parse
import urllib.request
from dataclasses import asdict, dataclass
from datetime import datetime
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
CACHE = ROOT / "data" / "cache" / "public_news.json"
CACHE.parent.mkdir(parents=True, exist_ok=True)
_LAST: dict = {"at": 0.0, "items": []}
_SEARCH: dict[str, tuple[float, list["PublicNews"]]] = {}
_TTL = 180.0
UA = "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/537.36"


@dataclass
class PublicNews:
    date: str
    time: str
    title: str
    summary: str
    source: str
    url: str


def _get(url: str, referer: str = "https://finance.eastmoney.com/") -> str:
    req = urllib.request.Request(url, headers={"User-Agent": UA, "Referer": referer})
    return urllib.request.urlopen(req, timeout=15).read().decode("utf-8", "ignore")


def _eastmoney() -> list[PublicNews]:
    raw = _get("https://newsapi.eastmoney.com/kuaixun/v1/getlist_102_ajaxResult_50_1_.html")
    start, end = raw.find("{"), raw.rfind("}")
    data = json.loads(raw[start:end + 1])
    out = []
    for x in data.get("LivesList", []) or []:
        title = str(x.get("title") or x.get("simtitle") or "").strip()
        if not title:
            continue
        ts = str(x.get("showtime") or "")
        out.append(PublicNews(
            date=ts[:10], time=ts[11:16], title=title,
            summary=str(x.get("digest") or x.get("simdigest") or "").strip()[:180],
            source="东方财富", url=str(x.get("url_w") or x.get("url_m") or ""),
        ))
    return out


def _search(keyword: str, limit: int = 8) -> list[PublicNews]:
    now = time.time()
    hit = _SEARCH.get(keyword)
    if hit and now - hit[0] < 300:
        return hit[1]
    param = {
        "uid": "", "keyword": keyword, "type": ["cmsArticleWebOld"],
        "client": "web", "clientType": "web", "clientVersion": "curr",
        "param": {"cmsArticleWebOld": {
            "searchScope": "default", "sort": "time", "pageIndex": 1, "pageSize": limit,
            "preTag": "<em>", "postTag": "</em>",
        }},
    }
    q = urllib.parse.quote(json.dumps(param, ensure_ascii=False, separators=(",", ":")))
    url = f"https://search-api-web.eastmoney.com/search/jsonp?cb=jQuery&param={q}&_={int(now*1000)}"
    raw = _get(url, referer="https://so.eastmoney.com/")
    start, end = raw.find("{"), raw.rfind("}")
    data = json.loads(raw[start:end + 1])
    rows = data.get("result", {}).get("cmsArticleWebOld", []) or []
    out = []
    for x in rows:
        title = re.sub(r"<[^>]+>", "", str(x.get("title") or "")).strip()
        if not title:
            continue
        content = re.sub(r"<[^>]+>", "", str(x.get("content") or ""))
        ts = str(x.get("date") or "")
        out.append(PublicNews(
            date=ts[:10], time=ts[11:16], title=html.unescape(title),
            summary=html.unescape(content.strip())[:180],
            source=str(x.get("mediaName") or "东方财富"), url=str(x.get("url") or ""),
        ))
    _SEARCH[keyword] = (now, out)
    return out


def _sina() -> list[PublicNews]:
    raw = _get("https://zhibo.sina.com.cn/api/zhibo/feed?page=1&page_size=50&zhibo_id=152&tag_id=0",
               referer="https://finance.sina.com.cn/")
    data = json.loads(raw)
    lst = data.get("result", {}).get("data", {}).get("feed", {}).get("list", []) or []
    out = []
    for x in lst:
        text = re.sub(r"<[^>]+>", "", str(x.get("rich_text") or "")).strip()
        if not text:
            continue
        # Prefer the 【标题】 prefix, keep the rest as summary.
        title = text
        summary = ""
        m = re.match(r"【([^】]{4,80})】(.+)", text, re.S)
        if m:
            title, summary = m.group(1), m.group(2)[:180]
        ts = str(x.get("create_time") or "")
        out.append(PublicNews(
            date=ts[:10], time=ts[11:16], title=title[:100],
            summary=summary, source="新浪财经", url=str(x.get("docurl") or ""),
        ))
    return out


def _load_cache() -> list[PublicNews]:
    if not CACHE.exists():
        return []
    try:
        raw = json.loads(CACHE.read_text(encoding="utf-8"))
        if time.time() - float(raw.get("saved_at") or 0) > 600:
            return []
        return [PublicNews(**x) for x in raw.get("items", [])]
    except Exception:  # noqa: BLE001
        return []


def _save_cache(items: list[PublicNews]) -> None:
    try:
        CACHE.write_text(json.dumps(
            {"saved_at": time.time(), "items": [asdict(x) for x in items[:100]]},
            ensure_ascii=False, indent=1,
        ), encoding="utf-8")
    except Exception:  # noqa: BLE001
        pass


def _all(force: bool = False) -> list[PublicNews]:
    now = time.time()
    if not force and _LAST["items"] and now - _LAST["at"] < _TTL:
        return _LAST["items"]
    items = _load_cache()
    if not items or force:
        gathered = []
        for fn in (_eastmoney, _sina):
            try:
                gathered.extend(fn())
            except Exception:  # noqa: BLE001
                continue
        seen = set()
        items = []
        for x in sorted(gathered, key=lambda z: (z.date, z.time), reverse=True):
            key = x.title.strip()
            if not key or key in seen:
                continue
            seen.add(key)
            items.append(x)
        if items:
            _save_cache(items)
    _LAST.update({"at": now, "items": items})
    return items


def fetch_public_news(symbol: str | None = None, name: str | None = None,
                      query: str | None = None, limit: int = 6) -> list[PublicNews]:
    items = _all()
    if not items:
        return []
    if name:
        needle = name.strip()
        filtered = [x for x in items if needle and needle in (x.title + x.summary)]
        if len(filtered) < 2:
            try:
                extra = _search(needle, limit=max(limit, 6))
                filtered.extend(extra)
            except Exception:  # noqa: BLE001
                pass
        seen = set()
        unique = []
        for x in sorted(filtered, key=lambda z: (z.date, z.time), reverse=True):
            if x.title in seen:
                continue
            seen.add(x.title)
            unique.append(x)
        return unique[:limit]
    if query:
        # Keep only 2+ char tokens that are useful; fall back to latest macro news.
        toks = [t for t in re.split(r"[\s，。！？、,.!?：:；;]+", query) if len(t) >= 2]
        filtered = [x for x in items if any(t in (x.title + x.summary) for t in toks)]
        if filtered:
            return filtered[:limit]
    return items[:limit]
