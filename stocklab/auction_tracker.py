"""Free 3-second auction tracker (09:15-09:25, snapshot only)."""
from __future__ import annotations

import json
import threading
import time
from datetime import datetime, timedelta
from pathlib import Path

from .data import fetch_quotes

ROOT = Path(__file__).resolve().parent.parent
TRACK_DIR = ROOT / "data" / "auction"
TRACK_DIR.mkdir(parents=True, exist_ok=True)


def _path(date: str | None = None) -> Path:
    return TRACK_DIR / f"{(date or datetime.now().strftime('%Y-%m-%d'))}.json"


def _load(date: str | None = None) -> dict:
    p = _path(date)
    if not p.exists():
        return {"date": date or datetime.now().strftime("%Y-%m-%d"), "samples": {}}
    try:
        return json.loads(p.read_text(encoding="utf-8"))
    except Exception:  # noqa: BLE001
        return {"date": date or datetime.now().strftime("%Y-%m-%d"), "samples": {}}


def _save(data: dict) -> None:
    p = _path(data.get("date"))
    tmp = p.with_suffix(".tmp")
    tmp.write_text(json.dumps(data, ensure_ascii=False), encoding="utf-8")
    tmp.replace(p)


def _in_window(now: datetime | None = None) -> bool:
    now = now or datetime.now()
    return now.weekday() < 5 and (9 * 60 + 15) <= (now.hour * 60 + now.minute) < (9 * 60 + 26)


def _sample(config_path: str) -> None:
    from .config import load_config
    cfg = load_config(config_path)
    symbols = list(dict.fromkeys(list(cfg.watchlist) + [s for s, p in cfg.portfolio.positions.items() if p.quantity > 0]))
    if not symbols:
        return
    quotes = fetch_quotes(symbols)
    if not quotes:
        return
    now = datetime.now()
    date = now.strftime("%Y-%m-%d")
    data = _load(date)
    samples = data.setdefault("samples", {})
    stamp = now.strftime("%H:%M:%S")
    for sym, q in quotes.items():
        if not q.price or q.price <= 0:
            continue
        arr = samples.setdefault(sym, [])
        # Do not append duplicate/near-duplicate samples.
        if arr and arr[-1].get("t") == stamp:
            continue
        arr.append({
            "t": stamp, "price": round(float(q.price), 3), "prev_close": round(float(q.prev_close or 0), 3),
            "change_pct": round(float(q.change_pct or 0), 3), "volume": float(q.volume or 0),
            "volume_ratio": round(float(q.volume_ratio or 0), 3),
            "high": round(float(q.high or 0), 3), "low": round(float(q.low or 0), 3),
        })
        if len(arr) > 260:
            del arr[: len(arr) - 260]
    _save(data)


def start_tracker(config_path: str) -> threading.Thread:
    def loop():
        while True:
            try:
                if _in_window():
                    _sample(config_path)
                    # keep 3s cadence, but avoid drift if a request is slow
                    time.sleep(3)
                else:
                    time.sleep(15)
            except Exception:  # noqa: BLE001
                time.sleep(5)

    t = threading.Thread(target=loop, name="auction-tracker", daemon=True)
    t.start()
    return t


def summarize(date: str | None = None) -> dict:
    """Per-symbol auction path summary.  Snapshot series, not tick data."""
    data = _load(date)
    out = {}
    for sym, arr in (data.get("samples") or {}).items():
        if len(arr) < 2:
            continue
        first, last = arr[0], arr[-1]
        prices = [float(x.get("price") or 0) for x in arr if x.get("price")]
        if not prices:
            continue
        high, low = max(prices), min(prices)
        first_p, last_p = float(first.get("price") or 0), float(last.get("price") or 0)
        if not first_p or not last_p:
            continue
        path = "窄幅震荡"
        if high > first_p * 1.003 and last_p < high * 0.997:
            path = "冲高回落"
        elif low < first_p * 0.997 and last_p > low * 1.003:
            path = "探底回升"
        elif last_p > first_p * 1.003:
            path = "震荡上行"
        elif last_p < first_p * 0.997:
            path = "震荡下行"
        try:
            last_dt = datetime.strptime(f"{data.get('date')} {last.get('t')}", "%Y-%m-%d %H:%M:%S")
        except Exception:  # noqa: BLE001
            last_dt = datetime.now()
        cutoff = last_dt - timedelta(minutes=5)
        last5 = [x for x in arr if _sample_dt(data.get("date"), x.get("t")) >= cutoff] or arr[-2:]
        p5 = float(last5[0].get("price") or last_p)
        last5_chg = (last_p / p5 - 1) * 100 if p5 else 0.0
        if last5_chg >= 0.5:
            note = "最后5分钟走强"
        elif last5_chg <= -0.5:
            note = "最后5分钟走弱"
        else:
            note = "最后5分钟横盘"
        out[sym] = {
            "points": len(arr), "path": path, "last5_change": round(last5_chg, 2),
            "track_high": round(high, 2), "track_low": round(low, 2),
            "first_change": round(float(first.get("change_pct") or 0), 2),
            "last_change": round(float(last.get("change_pct") or 0), 2),
            "volume_delta": round(float(last.get("volume") or 0) - float(first.get("volume") or 0), 0),
            "note": note,
        }
    return out


def _sample_dt(date: str | None, t: str | None) -> datetime:
    try:
        return datetime.strptime(f"{date} {t}", "%Y-%m-%d %H:%M:%S")
    except Exception:  # noqa: BLE001
        return datetime.now()
