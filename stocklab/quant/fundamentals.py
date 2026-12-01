"""Point-in-time fundamentals for the quant engine.

Every report carries a NOTICE_DATE (announcement date).  A backtest at date t
may only use reports with NOTICE_DATE <= t.  This is the core defence against
the "latest financial statement" look-ahead bug.
"""
from __future__ import annotations

import json
import urllib.parse
import urllib.request
from dataclasses import dataclass
from datetime import date, datetime
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent.parent
CACHE = ROOT / "data" / "cache"
CACHE.mkdir(parents=True, exist_ok=True)
UA = "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/537.36 Chrome/120.0 Safari/537.36"
ENDPOINT = "https://datacenter.eastmoney.com/securities/api/data/v1/get"
COLUMNS = (
    "SECUCODE,SECURITY_NAME_ABBR,REPORT_DATE,NOTICE_DATE,REPORT_TYPE,ORG_TYPE,"
    "ROEJQ,TOTALOPERATEREVETZ,PARENTNETPROFITTZ,EPSJB,BPS,ZCFZL"
)


@dataclass
class Report:
    report_date: str
    notice_date: str
    report_type: str
    org_type: str
    roe: float | None
    revenue_growth: float | None
    profit_growth: float | None
    eps: float | None
    bps: float | None
    debt_ratio: float | None

    def to_dict(self) -> dict:
        return self.__dict__


@dataclass
class FundamentalsHistory:
    symbol: str
    name: str
    reports: list[Report]

    def asof(self, dt) -> Report | None:
        d = dt.date() if isinstance(dt, datetime) else dt
        if not isinstance(d, date):
            d = datetime.fromisoformat(str(dt)[:10]).date()
        usable = []
        for r in self.reports:
            try:
                nd = datetime.fromisoformat(r.notice_date[:10]).date()
            except Exception:  # noqa: BLE001
                continue
            if nd <= d:
                usable.append(r)
        if not usable:
            return None
        return max(usable, key=lambda r: r.report_date)

    def to_dict(self) -> dict:
        return {"symbol": self.symbol, "name": self.name,
                "reports": [r.to_dict() for r in self.reports]}


def _num(v) -> float | None:
    try:
        if v is None or v == "":
            return None
        return float(v)
    except (TypeError, ValueError):
        return None


def _cache_path(symbol: str) -> Path:
    return CACHE / f"fund_hist_{symbol.replace('.', '_')}.json"


def _read(symbol: str) -> FundamentalsHistory | None:
    p = _cache_path(symbol)
    if not p.exists():
        return None
    try:
        d = json.loads(p.read_text(encoding="utf-8"))
        return FundamentalsHistory(
            symbol=d["symbol"], name=d.get("name", ""),
            reports=[Report(**r) for r in d.get("reports", [])],
        )
    except Exception:  # noqa: BLE001
        return None


def _secu(symbol: str) -> str:
    suffix = {"sh": "SH", "sz": "SZ", "bj": "BJ"}.get(symbol[:2].lower(), "SH")
    return f"{symbol[2:]}.{suffix}"


def fetch_history(symbol: str, offline: bool = False, use_cache: bool = True) -> FundamentalsHistory | None:
    cached = _read(symbol)
    p = _cache_path(symbol)
    if offline or (use_cache and cached is not None and p.exists()):
        # Cached histories are immutable enough for backtests; refresh only if missing.
        return cached
    params = {
        "reportName": "RPT_F10_FINANCE_MAINFINADATA",
        "columns": COLUMNS,
        "filter": f'(SECUCODE="{_secu(symbol)}")',
        "pageNumber": "1", "pageSize": "24",
        "sortColumns": "REPORT_DATE", "sortTypes": "-1",
    }
    url = ENDPOINT + "?" + urllib.parse.urlencode(params)
    try:
        req = urllib.request.Request(url, headers={"User-Agent": UA, "Referer": "https://data.eastmoney.com/"})
        with urllib.request.urlopen(req, timeout=20) as r:
            d = json.loads(r.read().decode("utf-8", "ignore"))
        rows = ((d.get("result") or {}).get("data") or [])
        if not rows:
            return cached
        reports = []
        for row in rows:
            reports.append(Report(
                report_date=str(row.get("REPORT_DATE") or "")[:10],
                notice_date=str(row.get("NOTICE_DATE") or "")[:10],
                report_type=str(row.get("REPORT_TYPE") or ""),
                org_type=str(row.get("ORG_TYPE") or ""),
                roe=_num(row.get("ROEJQ")),
                revenue_growth=_num(row.get("TOTALOPERATEREVETZ")),
                profit_growth=_num(row.get("PARENTNETPROFITTZ")),
                eps=_num(row.get("EPSJB")),
                bps=_num(row.get("BPS")),
                debt_ratio=_num(row.get("ZCFZL")),
            ))
        hist = FundamentalsHistory(symbol, str(rows[0].get("SECURITY_NAME_ABBR") or ""), reports)
        p.write_text(json.dumps(hist.to_dict(), ensure_ascii=False, indent=2), encoding="utf-8")
        return hist
    except Exception:  # noqa: BLE001
        return cached


def load_histories(codes, offline: bool = False) -> dict[str, FundamentalsHistory]:
    out = {}
    for code in codes:
        h = fetch_history(code, offline=offline, use_cache=True)
        if h is not None:
            out[code] = h
    return out
