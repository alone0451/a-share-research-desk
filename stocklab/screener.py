"""Market-wide screener: fetch A-share list, filter, pre-score, shortlist.

The expensive multi-agent research is only run on the top N shortlist, not on
thousands of names.  Data source: Sina market-center list (no key), cached
under data/cache/market_list.json.
"""
from __future__ import annotations

import json
import time
import urllib.parse
import urllib.request
from dataclasses import asdict, dataclass, field
from datetime import datetime
from pathlib import Path
from types import SimpleNamespace

from .agents import fundamental_analyst, risk_analyst, technical_analyst
from .data import fetch_bars, fetch_index
from .indicators import snapshot
from .profiles import make_template_profile

ROOT = Path(__file__).resolve().parent.parent
CACHE = ROOT / "data" / "cache"
CACHE.mkdir(parents=True, exist_ok=True)
MARKET_CACHE = CACHE / "market_list.json"

UA = (
    "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) "
    "AppleWebKit/537.36 (KHTML, like Gecko) Chrome/120.0 Safari/537.36"
)
BASE = "https://vip.stock.finance.sina.com.cn/quotes_service/api/json_v2.php/Market_Center.getHQNodeData"


@dataclass
class MarketRow:
    symbol: str
    name: str
    price: float
    change_pct: float
    pe: float
    pb: float
    mktcap_wan: float
    nmc_wan: float
    turnover: float

    @property
    def cap_yi(self) -> float:
        return self.mktcap_wan / 10000.0


@dataclass
class ScreenFilters:
    min_cap_yi: float = 50.0
    max_cap_yi: float = 0.0
    max_pe: float = 40.0
    max_pb: float = 8.0
    min_turnover: float = 0.5
    min_price: float = 2.0
    max_price: float = 0.0
    exclude_st: bool = True
    exclude_new: bool = True
    include_bj: bool = False
    prefilter_n: int = 60
    top_n: int = 8


@dataclass
class ScreenCandidate:
    symbol: str
    code: str
    name: str
    sector: str
    price: float
    pe: float
    pb: float
    cap_yi: float
    turnover: float
    technical: float
    fundamental: float
    risk: float
    score: float

    def to_dict(self) -> dict:
        return asdict(self)


@dataclass
class ScreenResult:
    scanned: int
    passed: int
    scored: int
    selected: list[ScreenCandidate] = field(default_factory=list)
    filters: dict = field(default_factory=dict)
    fetched_at: str = ""
    source: str = "sina"

    def to_dict(self) -> dict:
        return {
            "scanned": self.scanned,
            "passed": self.passed,
            "scored": self.scored,
            "selected": [c.to_dict() for c in self.selected],
            "filters": self.filters,
            "fetched_at": self.fetched_at,
            "source": self.source,
        }


def _num(v) -> float:
    try:
        if v in (None, "", "-", "—"):
            return 0.0
        return float(v)
    except (TypeError, ValueError):
        return 0.0


def _fresh(p: Path, seconds: int = 6 * 3600) -> bool:
    try:
        return (time.time() - p.stat().st_mtime) < seconds
    except OSError:
        return False


def _parse_row(d: dict) -> MarketRow | None:
    symbol = str(d.get("symbol") or "")
    name = str(d.get("name") or "")
    if not symbol or not name:
        return None
    return MarketRow(
        symbol=symbol,
        name=name,
        price=_num(d.get("trade")),
        change_pct=_num(d.get("changepercent")),
        pe=_num(d.get("per")),
        pb=_num(d.get("pb")),
        mktcap_wan=_num(d.get("mktcap")),
        nmc_wan=_num(d.get("nmc")),
        turnover=_num(d.get("turnoverratio")),
    )


def fetch_market_snapshot(
    filters: ScreenFilters | None = None,
    offline: bool = False,
    use_cache: bool = True,
    max_pages: int = 30,
    progress=None,
    max_age_sec: int = 6 * 3600,
) -> tuple[list[MarketRow], str]:
    f = filters or ScreenFilters()
    if MARKET_CACHE.exists():
        try:
            cached = json.loads(MARKET_CACHE.read_text(encoding="utf-8"))
            rows = [MarketRow(**r) for r in cached.get("rows", [])]
            if offline or (use_cache and _fresh(MARKET_CACHE, max_age_sec)):
                return rows, "cache"
        except Exception:  # noqa: BLE001
            pass
    if offline:
        return [], "empty"

    markets = ["sh", "sz"] + (["bj"] if f.include_bj else [])
    rows: list[MarketRow] = []
    for market in markets:
        node = f"{market}_a"
        for page in range(1, max_pages + 1):
            params = {"page": page, "num": 100, "sort": "symbol", "asc": 1, "node": node}
            url = BASE + "?" + urllib.parse.urlencode(params)
            try:
                req = urllib.request.Request(
                    url, headers={"User-Agent": UA, "Referer": "https://finance.sina.com.cn/"}
                )
                with urllib.request.urlopen(req, timeout=20) as r:
                    data = json.loads(r.read().decode("utf-8", "ignore"))
            except Exception:  # noqa: BLE001
                break
            if not data:
                break
            for item in data:
                row = _parse_row(item)
                if row:
                    rows.append(row)
            if len(data) < 100:
                break
            time.sleep(0.05)
        if progress:
            progress(20, f"{market.upper()} 列表已拉取")
    rows = list({r.symbol: r for r in rows}.values())
    if rows:
        MARKET_CACHE.write_text(
            json.dumps(
                {"fetched_at": datetime.now().isoformat(timespec="seconds"),
                 "rows": [asdict(r) for r in rows]},
                ensure_ascii=False,
            ),
            encoding="utf-8",
        )
        return rows, "sina"
    try:
        cached = json.loads(MARKET_CACHE.read_text(encoding="utf-8"))
        return [MarketRow(**r) for r in cached.get("rows", [])], "cache"
    except Exception:  # noqa: BLE001
        return [], "empty"


def apply_filters(rows: list[MarketRow], f: ScreenFilters) -> list[MarketRow]:
    out = []
    for r in rows:
        if r.price <= 0:
            continue
        if f.exclude_st and ("ST" in r.name.upper() or "退" in r.name):
            continue
        if f.exclude_new and r.name.startswith(("N", "C")):
            continue
        if f.include_bj is False and r.symbol.startswith("bj"):
            continue
        if r.price < f.min_price:
            continue
        if f.max_price and r.price > f.max_price:
            continue
        if r.cap_yi < f.min_cap_yi:
            continue
        if f.max_cap_yi and r.cap_yi > f.max_cap_yi:
            continue
        if f.max_pe:
            if r.pe <= 0 or r.pe > f.max_pe:
                continue
        if f.max_pb:
            if r.pb <= 0 or r.pb > f.max_pb:
                continue
        if r.turnover < f.min_turnover:
            continue
        out.append(r)
    return out


SECTOR_KEYWORDS = (
    ("银行", "银行"), ("证券", "证券"), ("保险", "保险"),
    ("传媒", "传媒"), ("出版", "传媒"), ("影视", "传媒"),
    ("电力", "公用事业"), ("能源", "公用事业"), ("水务", "公用事业"), ("燃气", "公用事业"),
    ("医药", "医药"), ("药", "医药"), ("医疗", "医药"), ("生物", "医药"),
    ("白酒", "食品饮料"), ("食品", "食品饮料"), ("乳业", "食品饮料"), ("啤酒", "食品饮料"),
    ("半导体", "科技"), ("电子", "科技"), ("科技", "科技"), ("软件", "科技"), ("通信", "科技"),
    ("钢铁", "周期"), ("铝", "周期"), ("煤", "周期"), ("化工", "周期"), ("有色", "周期"),
    ("地产", "地产"), ("建筑", "建筑"), ("汽车", "汽车"), ("家电", "家电"),
    ("电器", "家电"), ("格力", "家电"), ("美的", "家电"), ("海尔", "家电"),
)


def sector_hint(name: str) -> str:
    for key, sector in SECTOR_KEYWORDS:
        if key in name:
            return sector
    return "其他"


def diversified_shortlist(rows: list[MarketRow], n: int, per_sector: int = 5) -> list[MarketRow]:
    """Round-robin by sector so low-PE banks do not crowd out everything else."""
    groups: dict[str, list[MarketRow]] = {}
    for r in rows:
        groups.setdefault(sector_hint(r.name), []).append(r)
    for items in groups.values():
        items.sort(key=_cheap_score, reverse=True)
    out: list[MarketRow] = []
    counts: dict[str, int] = {}
    while len(out) < n:
        added = False
        for sector, items in groups.items():
            if items and counts.get(sector, 0) < per_sector:
                out.append(items.pop(0))
                counts[sector] = counts.get(sector, 0) + 1
                added = True
                if len(out) >= n:
                    break
        if not added:
            break
    return out


def _cheap_score(r: MarketRow) -> float:
    score = 0.0
    if 0 < r.pe <= 12:
        score += 30
    elif r.pe <= 20:
        score += 22
    elif r.pe <= 30:
        score += 12
    elif r.pe <= 40:
        score += 5
    if 0 < r.pb <= 1.2:
        score += 20
    elif r.pb <= 2:
        score += 14
    elif r.pb <= 3:
        score += 8
    if r.turnover >= 1:
        score += 10
    if r.cap_yi >= 100:
        score += 10
    return score


def screen_market(
    filters: ScreenFilters | None = None,
    offline: bool = False,
    use_cache: bool = True,
    progress=None,
) -> ScreenResult:
    f = filters or ScreenFilters()
    def p(pct: int, msg: str) -> None:
        if progress:
            progress(max(0, min(100, pct)), msg)

    p(2, "拉取全市场列表")
    rows, source = fetch_market_snapshot(f, offline=offline, use_cache=use_cache, progress=p)
    passed = apply_filters(rows, f)
    p(30, f"过滤后 {len(passed)} 只，预筛 {min(f.prefilter_n, len(passed))} 只")
    passed.sort(key=_cheap_score, reverse=True)
    shortlist = diversified_shortlist(passed, max(1, f.prefilter_n))

    try:
        index_bars = fetch_index(days=180, use_cache=True, offline=offline)
    except Exception:  # noqa: BLE001
        index_bars = None

    candidates: list[ScreenCandidate] = []
    n = max(1, len(shortlist))
    for i, r in enumerate(shortlist, 1):
        p(30 + int(55 * (i - 1) / n), f"预评分 {r.name}（{i}/{n}）")
        try:
            bars = fetch_bars(r.symbol, days=180, use_cache=True, offline=offline)
            q = SimpleNamespace(
                price=r.price, change_pct=r.change_pct, pe=r.pe, pb=r.pb,
                total_cap=r.mktcap_wan, float_cap=r.nmc_wan,
                turnover=r.turnover, volume_ratio=1.0,
            )
            snap = snapshot(bars, r.symbol, r.name, index_bars, q)
            profile = make_template_profile(r.symbol, r.name, "neutral")
            tech = technical_analyst(snap).score
            fund = fundamental_analyst(snap, profile).score
            risk = risk_analyst(snap, profile).score
            score = 0.45 * tech + 0.30 * fund + 0.25 * risk
            candidates.append(ScreenCandidate(
                symbol=r.symbol, code=r.symbol[2:], name=r.name,
                sector=sector_hint(r.name), price=r.price,
                pe=r.pe, pb=r.pb, cap_yi=round(r.cap_yi, 1), turnover=r.turnover,
                technical=round(tech, 1), fundamental=round(fund, 1),
                risk=round(risk, 1), score=round(score, 1),
            ))
        except Exception:  # noqa: BLE001
            continue

    candidates.sort(key=lambda c: c.score, reverse=True)
    selected: list[ScreenCandidate] = []
    counts: dict[str, int] = {}
    for c in candidates:
        cap = 1 if c.sector in ("银行", "证券", "保险") else 2
        if counts.get(c.sector, 0) >= cap:
            continue
        selected.append(c)
        counts[c.sector] = counts.get(c.sector, 0) + 1
        if len(selected) >= max(1, f.top_n):
            break
    if len(selected) < f.top_n:
        chosen = {c.symbol for c in selected}
        for c in candidates:
            if c.symbol not in chosen:
                selected.append(c)
                chosen.add(c.symbol)
            if len(selected) >= f.top_n:
                break
    p(88, f"预评分 {len(candidates)} 只，推荐 {len(selected)} 只")
    return ScreenResult(
        scanned=len(rows), passed=len(passed), scored=len(candidates),
        selected=selected, filters=asdict(f),
        fetched_at=datetime.now().isoformat(timespec="seconds"), source=source,
    )


def parse_filters(raw: dict | None) -> ScreenFilters:
    f = ScreenFilters()
    for name, val in (raw or {}).items():
        if not hasattr(f, name):
            continue
        default = getattr(f, name)
        try:
            if isinstance(default, bool):
                setattr(f, name, bool(val))
            elif isinstance(default, int):
                setattr(f, name, int(float(val)))
            else:
                setattr(f, name, float(val))
        except (TypeError, ValueError):
            continue
    f.prefilter_n = max(5, min(200, int(f.prefilter_n)))
    f.top_n = max(1, min(30, int(f.top_n)))
    return f
