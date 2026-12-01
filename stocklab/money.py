"""Sina money flow: super-large order net inflow (大单净额)."""
from __future__ import annotations

import json
import time
import urllib.parse
import urllib.request
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
CACHE = ROOT / "data" / "cache"
CACHE.mkdir(parents=True, exist_ok=True)
UA = "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/537.36 Chrome/120.0 Safari/537.36"
BASE = "https://vip.stock.finance.sina.com.cn/quotes_service/api/json_v2.php/MoneyFlow.ssi_ssfx_flzjtj"


def _num(v) -> float | None:
    try:
        return float(v)
    except (TypeError, ValueError):
        return None


def fetch_money_flow(symbol: str, use_cache: bool = True) -> dict | None:
    p = CACHE / f"money_{symbol.replace('.', '_')}.json"
    if use_cache and p.exists() and (time.time() - p.stat().st_mtime) < 60:
        try:
            return json.loads(p.read_text(encoding="utf-8"))
        except Exception:  # noqa: BLE001
            pass
    url = BASE + "?" + urllib.parse.urlencode({"daima": symbol})
    try:
        req = urllib.request.Request(url, headers={"User-Agent": UA, "Referer": "https://finance.sina.com.cn/"})
        with urllib.request.urlopen(req, timeout=10) as r:
            d = json.loads(r.read().decode("utf-8", "ignore"))
        r0_in = _num(d.get("r0_in"))
        r0_out = _num(d.get("r0_out"))
        big_net = (r0_in - r0_out) if (r0_in is not None and r0_out is not None) else None
        out = {
            "big_net": big_net,
            "total_net": _num(d.get("netamount")),
            "big_ratio": _num(d.get("r0x_ratio")),
            "source": "sina",
        }
        p.write_text(json.dumps(out, ensure_ascii=False), encoding="utf-8")
        return out
    except Exception:  # noqa: BLE001
        if p.exists():
            try:
                return json.loads(p.read_text(encoding="utf-8"))
            except Exception:  # noqa: BLE001
                pass
        return None
