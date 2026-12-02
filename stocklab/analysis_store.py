"""Unified local report store.

One JSON file per report.  Kinds:

* ``stock``  - one stock research report (legacy shape: result/kline/strategy)
* ``market`` - one pure market report (market_review, no holdings)
* ``batch``  - a container pointing at several stock report ids
* ``screen`` - a strategy/style stock-selection result

The old stock-report API is kept intact; new report kinds are additive.
"""
from __future__ import annotations

import json
import re
import uuid
from datetime import datetime
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
REPORT_DIR = ROOT / "data" / "analysis_reports"
REPORT_DIR.mkdir(parents=True, exist_ok=True)
LEGACY_REVIEW_DIR = ROOT / "reports" / "reviews"
LEGACY_LATEST = ROOT / "reports" / "close_review.json"

KINDS = ("market", "stock", "batch", "screen")
MAX_REPORTS = 200


def _safe_id(rid: str) -> str:
    return re.sub(r"[^a-zA-Z0-9_-]", "", str(rid or ""))[:100]


def _kind(data: dict) -> str:
    kind = str(data.get("kind") or "").strip()
    if kind in KINDS:
        return kind
    if data.get("market_review"):
        return "market"
    if data.get("report_ids"):
        return "batch"
    if data.get("candidates") is not None and data.get("strategy") is not None:
        return "screen"
    return "stock"


def _meta(data: dict) -> dict:
    kind = _kind(data)
    res = data.get("result") or {}
    market = data.get("market_review") or {}
    base = {
        "id": data.get("id"),
        "kind": kind,
        "created_at": data.get("created_at"),
        "source": data.get("source") or "manual",
        "elapsed_sec": data.get("elapsed_sec"),
    }
    if kind == "market":
        base.update({
            "title": data.get("title") or "大盘分析",
            "name": "大盘分析",
            "session": data.get("session") or "",
            "composite": market.get("score"),
            "stance": market.get("score_label") or "",
            "sector": "",
            "market_review": market,
        })
    elif kind == "batch":
        base.update({
            "title": data.get("title") or "批量分析",
            "name": data.get("title") or "批量分析",
            "symbols": data.get("symbols") or [],
            "names": data.get("names") or [],
            "count": len(data.get("report_ids") or []),
            "composite": None,
            "stance": "",
        })
    elif kind == "screen":
        base.update({
            "title": data.get("title") or "策略选股",
            "name": data.get("title") or "策略选股",
            "symbols": [c.get("symbol") for c in (data.get("candidates") or []) if c.get("symbol")],
            "names": [c.get("name") for c in (data.get("candidates") or []) if c.get("name")],
            "count": len(data.get("candidates") or []),
            "composite": None,
            "stance": "",
            "strategy": data.get("strategy") or {},
        })
    else:
        base.update({
            "title": data.get("title") or (res.get("name") or "个股分析"),
            "symbol": res.get("symbol") or data.get("symbol"),
            "code": res.get("code"),
            "name": res.get("name"),
            "sector": res.get("sector"),
            "price": res.get("price"),
            "change_pct": res.get("change_pct"),
            "entry_low": res.get("entry_low"),
            "entry_high": res.get("entry_high"),
            "stop": res.get("stop"),
            "position_wan": res.get("position_wan"),
            "composite": res.get("composite"),
            "stance": res.get("stance"),
            "confidence": res.get("confidence"),
            "batch_id": data.get("batch_id"),
            "data_quality": (res.get("memo") or {}).get("data_quality", ""),
        })
    return base


def _write(data: dict) -> dict:
    rid = _safe_id(data.get("id") or "")
    if not rid:
        now = datetime.now()
        rid = now.strftime("%Y%m%d-%H%M%S-") + uuid.uuid4().hex[:6]
        data["id"] = rid
        data["created_at"] = data.get("created_at") or now.isoformat(timespec="seconds")
    REPORT_DIR.mkdir(parents=True, exist_ok=True)
    (REPORT_DIR / f"{rid}.json").write_text(
        json.dumps(data, ensure_ascii=False, indent=1), encoding="utf-8"
    )
    prune_reports()
    return _meta(data)


def save(result: dict, kline: list | None = None, strategy: dict | None = None,
         source: str = "manual", elapsed_sec: float | None = None,
         kind: str = "stock", title: str | None = None,
         extra: dict | None = None) -> dict:
    now = datetime.now()
    rid = now.strftime("%Y%m%d-%H%M%S-") + uuid.uuid4().hex[:6]
    data = {
        "id": rid,
        "kind": kind if kind in KINDS else "stock",
        "created_at": now.isoformat(timespec="seconds"),
        "source": source,
        "elapsed_sec": elapsed_sec,
        "title": title or "",
        "result": result,
        "kline": kline or [],
        "strategy": strategy or {},
    }
    if extra:
        data.update(extra)
    return _write(data)


def save_market(market_review: dict, session: str = "手动", source: str = "manual",
                elapsed_sec: float | None = None, title: str | None = None) -> dict:
    now = datetime.now()
    rid = "market-" + now.strftime("%Y%m%d-%H%M%S-") + uuid.uuid4().hex[:6]
    data = {
        "id": rid,
        "kind": "market",
        "created_at": now.isoformat(timespec="seconds"),
        "source": source,
        "elapsed_sec": elapsed_sec,
        "title": title or "大盘分析",
        "session": session,
        "market_review": market_review,
    }
    return _write(data)


def save_batch(report_ids: list[str], symbols: list[str] | None = None,
               title: str | None = None, source: str = "manual") -> dict:
    now = datetime.now()
    rid = "batch-" + now.strftime("%Y%m%d-%H%M%S-") + uuid.uuid4().hex[:6]
    data = {
        "id": rid,
        "kind": "batch",
        "created_at": now.isoformat(timespec="seconds"),
        "source": source,
        "title": title or "批量分析",
        "symbols": symbols or [],
        "report_ids": list(dict.fromkeys(report_ids)),
    }
    return _write(data)


def save_screen(candidates: list[dict], strategy: dict | None = None,
                filters: dict | None = None, title: str | None = None,
                source: str = "manual", elapsed_sec: float | None = None) -> dict:
    now = datetime.now()
    rid = "screen-" + now.strftime("%Y%m%d-%H%M%S-") + uuid.uuid4().hex[:6]
    data = {
        "id": rid,
        "kind": "screen",
        "created_at": now.isoformat(timespec="seconds"),
        "source": source,
        "elapsed_sec": elapsed_sec,
        "title": title or "策略选股",
        "strategy": strategy or {},
        "filters": filters or {},
        "candidates": candidates,
    }
    return _write(data)


def prune_reports(max_reports: int | None = None) -> int:
    """Trim the oldest reports so the cache cannot grow without bound.

    Stock reports referenced by a batch are protected while that batch exists;
    if only protected old files remain, the oldest batch is removed first so its
    children become eligible.  This avoids leaving batch history with dead links
    or deleting a just-saved batch.
    """
    cap = MAX_REPORTS if max_reports is None else max(1, min(int(max_reports), 2000))
    items: list[tuple[dict, Path]] = []
    for p in REPORT_DIR.glob("*.json"):
        try:
            data = json.loads(p.read_text(encoding="utf-8"))
        except Exception:  # noqa: BLE001
            continue
        if data.get("id"):
            items.append((data, p))
    if len(items) <= cap:
        return 0
    items.sort(key=lambda x: (str(x[0].get("created_at") or ""), str(x[0].get("id") or "")))
    refs: dict[str, set[str]] = {}
    for data, _p in items:
        if _kind(data) == "batch":
            bid = str(data.get("id") or "")
            for child in data.get("report_ids") or []:
                refs.setdefault(str(child), set()).add(bid)
    to_delete: set[str] = set()
    while len(items) - len(to_delete) > cap:
        protected = {
            child for child, bids in refs.items()
            if any(bid not in to_delete for bid in bids)
        }
        chosen: tuple[dict, Path] | None = None
        for data, p in items:
            rid = str(data.get("id") or "")
            if not rid or rid in to_delete:
                continue
            if _kind(data) == "stock" and rid in protected:
                continue
            chosen = (data, p)
            break
        if chosen is None:
            for data, p in items:
                rid = str(data.get("id") or "")
                if rid and rid not in to_delete and _kind(data) == "batch":
                    chosen = (data, p)
                    break
        if chosen is None:
            break
        to_delete.add(str(chosen[0].get("id") or ""))
    removed = 0
    for data, p in items:
        if str(data.get("id") or "") in to_delete:
            try:
                p.unlink()
                removed += 1
            except OSError:
                pass
    return removed


def list_reports(limit: int = 30, kind: str | None = None,
                 q: str | None = None) -> list[dict]:
    out = []
    for p in REPORT_DIR.glob("*.json"):
        try:
            data = json.loads(p.read_text(encoding="utf-8"))
            if not data.get("id"):
                continue
            m = _meta(data)
            if kind and kind != "all" and m.get("kind") != kind:
                continue
            if q:
                key = str(q).strip().lower()
                hay = " ".join(str(m.get(k) or "") for k in
                               ("name", "code", "symbol", "title", "stance")).lower()
                hay += " " + " ".join(str(x) for x in (m.get("names") or []))
                hay += " " + " ".join(str(x) for x in (m.get("symbols") or []))
                if key not in hay:
                    continue
            out.append(m)
        except Exception:  # noqa: BLE001
            continue
    out.sort(key=lambda x: (x.get("created_at") or "", x.get("id") or ""), reverse=True)
    return out[:max(1, min(500, int(limit)))]


def latest_screen_pool() -> dict:
    """Return the latest strategy-screen candidates as a backtest universe."""
    metas = list_reports(limit=1, kind="screen")
    if not metas:
        return {"codes": [], "count": 0, "report_id": None, "created_at": None}
    meta = metas[0]
    data = get_report(meta.get("id") or "") or {}
    codes: list[str] = []
    for c in data.get("candidates") or []:
        sym = str(c.get("symbol") or c.get("code") or "").strip().lower()
        if sym and sym not in codes:
            codes.append(sym)
    return {
        "codes": codes,
        "count": len(codes),
        "report_id": meta.get("id"),
        "created_at": meta.get("created_at"),
    }


def latest_for_symbol(symbol: str) -> dict | None:
    for meta in list_reports(200, kind="stock"):
        if meta.get("symbol") == symbol:
            return get_report(meta.get("id") or "")
    return None


def get_report(rid: str) -> dict | None:
    rid = _safe_id(rid)
    if not rid:
        return None
    p = REPORT_DIR / f"{rid}.json"
    if not p.exists():
        return None
    try:
        data = json.loads(p.read_text(encoding="utf-8"))
        data["kind"] = _kind(data)
        return data
    except Exception:  # noqa: BLE001
        return None


def _legacy_id(path: Path) -> str:
    return "legacy-" + re.sub(r"[^a-zA-Z0-9_-]", "-", path.stem)[:70]


def sync_legacy_markets(limit: int = 80) -> int:
    """Copy old close-review JSONs into the unified store once.

    Old files are left untouched so historical output remains auditable.
    """
    sources: list[Path] = []
    if LEGACY_LATEST.exists():
        sources.append(LEGACY_LATEST)
    if LEGACY_REVIEW_DIR.exists():
        sources.extend(sorted(LEGACY_REVIEW_DIR.glob("*.json"), reverse=True))
    seen = set()
    for p in REPORT_DIR.glob("*.json"):
        try:
            d = json.loads(p.read_text(encoding="utf-8"))
            if d.get("legacy_source"):
                seen.add(str(d["legacy_source"]))
        except Exception:  # noqa: BLE001
            continue
    n = 0
    for src in sources[:limit]:
        key = str(src.relative_to(ROOT)) if src.is_relative_to(ROOT) else str(src)
        if key in seen:
            continue
        try:
            old = json.loads(src.read_text(encoding="utf-8"))
        except Exception:  # noqa: BLE001
            continue
        mr = old.get("market_review")
        if not mr or mr.get("score") is None:
            continue
        rid = _legacy_id(src)
        if (REPORT_DIR / f"{rid}.json").exists():
            continue
        data = {
            "id": rid,
            "kind": "market",
            "created_at": old.get("generated_at") or old.get("date") or datetime.now().isoformat(timespec="seconds"),
            "source": "legacy",
            "title": old.get("title") or "大盘分析",
            "session": old.get("session") or "历史",
            "market_review": mr,
            "legacy_source": key,
        }
        _write(data)
        seen.add(key)
        n += 1
    return n
