"""A-share data layer.

Primary source: Tencent quote / kline endpoints (no key required).
Fallback: Sina kline endpoint.
All data is cached under data/cache/ for the same trading day.
"""
from __future__ import annotations

import json
import os
import time
import urllib.parse
import urllib.request
from dataclasses import dataclass
from datetime import date, datetime
from pathlib import Path
from typing import Iterable

import pandas as pd

ROOT = Path(__file__).resolve().parent.parent
CACHE = ROOT / "data" / "cache"
CACHE.mkdir(parents=True, exist_ok=True)
QUOTE_CACHE = CACHE / "quotes_latest.json"

UA = (
    "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) "
    "AppleWebKit/537.36 (KHTML, like Gecko) Chrome/120.0 Safari/537.36"
)


def _get(url: str, referer: str = "https://gu.qq.com/", timeout: int = 20) -> str:
    last = None
    for attempt in range(3):
        try:
            req = urllib.request.Request(
                url, headers={"User-Agent": UA, "Referer": referer}
            )
            with urllib.request.urlopen(req, timeout=timeout) as r:
                raw = r.read()
            # Tencent quote is GBK; kline JSON is UTF-8. Try UTF-8 first.
            try:
                return raw.decode("utf-8")
            except UnicodeDecodeError:
                return raw.decode("gbk", "ignore")
        except Exception as exc:  # noqa: BLE001
            last = exc
            time.sleep(0.8 * (attempt + 1))
    raise RuntimeError(f"GET failed: {url} ({last})")


@dataclass
class Quote:
    symbol: str
    name: str
    price: float
    prev_close: float
    open: float
    high: float
    low: float
    change: float
    change_pct: float
    turnover: float
    pe: float
    pb: float
    float_cap: float
    total_cap: float
    volume_ratio: float
    time: str
    volume: float = 0.0
    bid_vol: float = 0.0
    ask_vol: float = 0.0
    weibi: float = 0.0
    speed: float = 0.0

    @property
    def code(self) -> str:
        return self.symbol[2:]


def _load_quote_cache() -> dict[str, Quote]:
    if not QUOTE_CACHE.exists():
        return {}
    try:
        raw = json.loads(QUOTE_CACHE.read_text(encoding="utf-8"))
        return {k: Quote(**v) for k, v in raw.items() if isinstance(v, dict)}
    except Exception:  # noqa: BLE001
        return {}


def _save_quote_cache(quotes: dict[str, Quote]) -> None:
    """Merge into the existing cache so a single-symbol run does not wipe the rest."""
    try:
        from dataclasses import asdict
        merged = _load_quote_cache()
        merged.update(quotes)
        QUOTE_CACHE.write_text(
            json.dumps({k: asdict(v) for k, v in merged.items()}, ensure_ascii=False, indent=2),
            encoding="utf-8",
        )
    except Exception:  # noqa: BLE001
        pass


def fetch_quotes(symbols: Iterable[str], offline: bool = False) -> dict[str, Quote]:
    symbols = list(dict.fromkeys(symbols))
    if offline:
        cached = _load_quote_cache()
        return {s: cached[s] for s in symbols if s in cached}
    url = "https://qt.gtimg.cn/q=" + ",".join(symbols)
    try:
        text = _get(url, referer="https://gu.qq.com/")
    except Exception:
        cached = _load_quote_cache()
        if cached:
            return {s: cached[s] for s in symbols if s in cached}
        raise
    out: dict[str, Quote] = {}
    for line in text.split(";"):
        line = line.strip()
        if not line.startswith("v_"):
            continue
        try:
            head, payload = line.split("=", 1)
            symbol = head[2:]
            payload = payload.strip().strip('"')
            f = payload.split("~")
            if len(f) < 50:
                continue
            out[symbol] = Quote(
                symbol=symbol,
                name=f[1],
                price=float(f[3] or 0),
                prev_close=float(f[4] or 0),
                open=float(f[5] or 0),
                high=float(f[33] or 0),
                low=float(f[34] or 0),
                change=float(f[31] or 0),
                change_pct=float(f[32] or 0),
                turnover=float(f[38] or 0),
                pe=float(f[39] or 0),
                pb=float(f[46] or 0),
                float_cap=float(f[44] or 0),
                total_cap=float(f[45] or 0),
                volume_ratio=float(f[49] or 0),
                time=f[30],
                volume=float(f[36] or 0),
                bid_vol=sum(float(f[i] or 0) for i in (10, 12, 14, 16, 18)),
                ask_vol=sum(float(f[i] or 0) for i in (20, 22, 24, 26, 28)),
                weibi=(sum(float(f[i] or 0) for i in (10, 12, 14, 16, 18))
                       - sum(float(f[i] or 0) for i in (20, 22, 24, 26, 28)))
                      / max(1e-9, (sum(float(f[i] or 0) for i in (10, 12, 14, 16, 18))
                                   + sum(float(f[i] or 0) for i in (20, 22, 24, 26, 28)))) * 100,
                speed=float(f[56] or 0) if len(f) > 56 else 0.0,
            )
        except Exception:  # noqa: BLE001
            continue
    if out:
        _save_quote_cache(out)
    return out


def _cache_path(symbol: str) -> Path:
    return CACHE / f"{symbol}.csv"


def _fresh(path: Path) -> bool:
    if not path.exists():
        return False
    mtime = datetime.fromtimestamp(path.stat().st_mtime).date()
    return mtime == date.today()


def _bars_meta_path(symbol: str) -> Path:
    return _cache_path(symbol).with_suffix(".meta.json")


def _bars_requested(symbol: str) -> int:
    try:
        d = json.loads(_bars_meta_path(symbol).read_text(encoding="utf-8"))
        return int(d.get("days", 0))
    except Exception:  # noqa: BLE001
        return 0


def fetch_bars(symbol: str, days: int = 160, use_cache: bool = True, offline: bool = False) -> pd.DataFrame:
    """Daily adjusted OHLCV. Index = date (ascending)."""
    path = _cache_path(symbol)
    df = None
    if offline:
        if not path.exists():
            raise RuntimeError(f"offline mode: no cache for {symbol}")
        df = pd.read_csv(path, parse_dates=["date"])
    elif use_cache and _fresh(path):
        df = pd.read_csv(path, parse_dates=["date"])
        # A shorter cached history must not silently satisfy a longer request
        # (e.g. 180-day cache for a 520-day quant backtest).
        if _bars_requested(symbol) < days and len(df) < days:
            df = None
    if df is None:
        df = _fetch_bars_tencent(symbol, days)
        if df is None or df.empty:
            df = _fetch_bars_sina(symbol, days)
        if df is None or df.empty:
            raise RuntimeError(f"no kline data for {symbol}")
        df.to_csv(path, index=False)
        try:
            _bars_meta_path(symbol).write_text(
                json.dumps({"days": days, "fetched_at": datetime.now().isoformat(timespec="seconds")}),
                encoding="utf-8",
            )
        except Exception:  # noqa: BLE001
            pass
    df = df.dropna(subset=["close"]).sort_values("date").reset_index(drop=True)
    return df


def _fetch_bars_tencent(symbol: str, days: int = 160) -> pd.DataFrame | None:
    url = (
        "https://web.ifzq.gtimg.cn/appstock/app/fqkline/get?"
        f"param={symbol},day,,,{days},qfq"
    )
    try:
        text = _get(url, referer="https://gu.qq.com/")
        data = json.loads(text)
        block = data["data"][symbol]
        rows = block.get("qfqday") or block.get("day") or []
        parsed = []
        for r in rows:
            if not isinstance(r, list) or len(r) < 5:
                continue
            # Tencent: [date, open, close, high, low, volume]
            parsed.append(
                {
                    "date": r[0],
                    "open": float(r[1]),
                    "close": float(r[2]),
                    "high": float(r[3]),
                    "low": float(r[4]),
                    "volume": float(r[5]) if len(r) > 5 else 0.0,
                }
            )
        df = pd.DataFrame(parsed)
        if not df.empty:
            df["date"] = pd.to_datetime(df["date"])
        return df
    except Exception:  # noqa: BLE001
        return None


def _fetch_bars_sina(symbol: str, days: int = 160) -> pd.DataFrame | None:
    url = (
        "https://money.finance.sina.com.cn/quotes_service/api/json_v2.php/"
        "CN_MarketData.getKLineData?"
        + urllib.parse.urlencode({"symbol": symbol, "scale": 240, "ma": "no", "datalen": days})
    )
    try:
        text = _get(url, referer="https://finance.sina.com.cn/")
        rows = json.loads(text)
        df = pd.DataFrame(rows)
        df = df.rename(columns={"day": "date"})
        for c in ("open", "high", "low", "close", "volume"):
            df[c] = pd.to_numeric(df[c], errors="coerce")
        df["date"] = pd.to_datetime(df["date"])
        return df[["date", "open", "high", "low", "close", "volume"]]
    except Exception:  # noqa: BLE001
        return None


def fetch_index(days: int = 160, symbol: str = "sh000001", use_cache: bool = True, offline: bool = False) -> pd.DataFrame:
    return fetch_bars(symbol, days=days, use_cache=use_cache, offline=offline)


def fetch_minute_bars(symbol: str, period: str = "m5", limit: int = 120) -> pd.DataFrame:
    """Intraday minute bars from Tencent.

    period: m1 / m5 / m15 / m30 / m60.
    Free data is recent-only; do not use it for multi-year backtests.
    """
    period = period if period in {"m1", "m5", "m15", "m30", "m60"} else "m5"
    limit = max(10, min(300, int(limit)))
    url = (
        "https://ifzq.gtimg.cn/appstock/app/kline/mkline?"
        f"param={symbol},{period},,{limit}"
    )
    req = urllib.request.Request(url, headers={
        "User-Agent": "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) "
                      "AppleWebKit/537.36 Chrome/120.0 Safari/537.36",
        "Referer": "https://gu.qq.com/",
    })
    with urllib.request.urlopen(req, timeout=10) as r:
        data = json.loads(r.read().decode("utf-8", "ignore"))
    block = (data.get("data") or {}).get(symbol) or {}
    rows = block.get(period) or []
    parsed = []
    for row in rows:
        if not isinstance(row, list) or len(row) < 6:
            continue
        try:
            dt = datetime.strptime(str(row[0]), "%Y%m%d%H%M")
            parsed.append({
                "date": dt,
                "open": float(row[1]),
                "close": float(row[2]),
                "high": float(row[3]),
                "low": float(row[4]),
                "volume": float(row[5]),
            })
        except Exception:  # noqa: BLE001
            continue
    return pd.DataFrame(parsed).sort_values("date").reset_index(drop=True)
