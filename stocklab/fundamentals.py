"""A-share fundamentals (Eastmoney F10 main financial data).

This is the data source behind the Research Agent: latest report's revenue /
profit growth, ROE, debt ratio, EPS/BPS and industry type.  It is cached per
symbol for the day; offline mode reads the cache only.
"""
from __future__ import annotations

import json
import time
import urllib.parse
import urllib.request
from dataclasses import asdict, dataclass
from datetime import datetime
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
CACHE = ROOT / "data" / "cache"
CACHE.mkdir(parents=True, exist_ok=True)

UA = (
    "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) "
    "AppleWebKit/537.36 (KHTML, like Gecko) Chrome/120.0 Safari/537.36"
)
ENDPOINT = "https://datacenter.eastmoney.com/securities/api/data/v1/get"
COLUMNS = (
    "SECUCODE,SECURITY_NAME_ABBR,REPORT_DATE,REPORT_TYPE,ORG_TYPE,"
    "TOTALOPERATEREVE,TOTALOPERATEREVETZ,PARENTNETPROFIT,PARENTNETPROFITTZ,"
    "ROEJQ,ZCFZL,EPSJB,BPS,XSMLL"
)


@dataclass
class Fundamentals:
    symbol: str
    name: str
    report_date: str
    report_type: str
    org_type: str
    revenue: float | None
    revenue_growth: float | None
    net_profit: float | None
    profit_growth: float | None
    roe: float | None
    debt_ratio: float | None
    eps: float | None
    bps: float | None
    gross_margin: float | None
    fetched_at: str = ""

    def to_dict(self) -> dict:
        return asdict(self)


def _num(v) -> float | None:
    try:
        if v is None or v == "":
            return None
        return float(v)
    except (TypeError, ValueError):
        return None


def _cache_path(symbol: str) -> Path:
    return CACHE / f"fund_{symbol.replace('.', '_')}.json"


def _read_cache(symbol: str) -> Fundamentals | None:
    p = _cache_path(symbol)
    if not p.exists():
        return None
    try:
        d = json.loads(p.read_text(encoding="utf-8"))
        return Fundamentals(**d)
    except Exception:  # noqa: BLE001
        return None


def _fresh(p: Path, max_age_seconds: int = 6 * 3600) -> bool:
    try:
        return (time.time() - p.stat().st_mtime) < max_age_seconds
    except OSError:
        return False


def _secu(symbol: str) -> str:
    code = symbol[2:]
    market = symbol[:2].lower()
    suffix = {"sh": "SH", "sz": "SZ", "bj": "BJ"}.get(market, "SH")
    return f"{code}.{suffix}"


def fetch_fundamentals(
    symbol: str, offline: bool = False, use_cache: bool = True
) -> Fundamentals | None:
    """Latest main financial report.  Returns None when unavailable."""
    p = _cache_path(symbol)
    cached = _read_cache(symbol)
    if offline or (use_cache and cached is not None and _fresh(p)):
        return cached

    params = {
        "reportName": "RPT_F10_FINANCE_MAINFINADATA",
        "columns": COLUMNS,
        "filter": f'(SECUCODE="{_secu(symbol)}")',
        "pageNumber": "1",
        "pageSize": "1",
        "sortColumns": "REPORT_DATE",
        "sortTypes": "-1",
    }
    url = ENDPOINT + "?" + urllib.parse.urlencode(params)
    last = None
    for attempt in range(2):
        try:
            req = urllib.request.Request(
                url, headers={"User-Agent": UA, "Referer": "https://data.eastmoney.com/"}
            )
            with urllib.request.urlopen(req, timeout=20) as r:
                d = json.loads(r.read().decode("utf-8", "ignore"))
            rows = ((d.get("result") or {}).get("data") or [])
            if not rows:
                return cached
            row = rows[0]
            f = Fundamentals(
                symbol=symbol,
                name=str(row.get("SECURITY_NAME_ABBR") or ""),
                report_date=str(row.get("REPORT_DATE") or "")[:10],
                report_type=str(row.get("REPORT_TYPE") or ""),
                org_type=str(row.get("ORG_TYPE") or ""),
                revenue=_num(row.get("TOTALOPERATEREVE")),
                revenue_growth=_num(row.get("TOTALOPERATEREVETZ")),
                net_profit=_num(row.get("PARENTNETPROFIT")),
                profit_growth=_num(row.get("PARENTNETPROFITTZ")),
                roe=_num(row.get("ROEJQ")),
                debt_ratio=_num(row.get("ZCFZL")),
                eps=_num(row.get("EPSJB")),
                bps=_num(row.get("BPS")),
                gross_margin=_num(row.get("XSMLL")),
                fetched_at=datetime.now().isoformat(timespec="seconds"),
            )
            p.write_text(json.dumps(f.to_dict(), ensure_ascii=False, indent=2), encoding="utf-8")
            return f
        except Exception as exc:  # noqa: BLE001
            last = exc
            time.sleep(0.5 * (attempt + 1))
    return cached
