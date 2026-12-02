"""Persist completed strategy backtests as immutable history records.

The strategy workshop used to keep only the latest metrics summary inside the
strategy JSON file.  This module stores the full result of every run so the UI
can restore charts/trades and compare parameter changes without rerunning the
engine.
"""
from __future__ import annotations

import json
import re
import secrets
import time
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parent.parent
BACKTEST_DIR = ROOT / "data" / "backtests"
MAX_RUNS = 50


def _safe_id(rid: str) -> str:
    rid = str(rid or "").strip()
    return rid if re.fullmatch(r"bt-[A-Za-z0-9_.-]{6,80}", rid) else ""


def _now_id() -> str:
    stamp = time.strftime("%Y%m%d-%H%M%S")
    return f"bt-{stamp}-{secrets.token_hex(3)}"


def _path(rid: str) -> Path:
    return BACKTEST_DIR / f"{rid}.json"


def _meta(record: dict[str, Any]) -> dict[str, Any]:
    """Light list entry; keeps full equity/trades out of the history list."""
    keys = (
        "id", "created_at", "strategy_id", "strategy_name", "template",
        "template_name", "params", "rules", "days", "max_positions",
        "effective_positions", "universe_mode", "universe_size", "signals_count",
        "metrics", "trade_stats", "verdict", "plain", "source",
    )
    return {k: record.get(k) for k in keys if k in record}


def save_run(result: dict[str, Any], *, strategy_id: str | None = None,
             strategy_name: str = "", universe_mode: str = "",
             universe_codes: list[str] | None = None,
             source: str = "manual", max_runs: int = MAX_RUNS) -> dict[str, Any]:
    """Store one full backtest result and prune to ``max_runs`` newest runs."""
    BACKTEST_DIR.mkdir(parents=True, exist_ok=True)
    rid = _now_id()
    created_ns = time.time_ns()
    record: dict[str, Any] = {
        "version": 1,
        "id": rid,
        "created_at": time.strftime("%Y-%m-%dT%H:%M:%S") + f".{created_ns % 1_000_000:06d}",
        "created_ns": created_ns,
        "strategy_id": str(strategy_id or "") or None,
        "strategy_name": str(strategy_name or "策略")[:60],
        "template": result.get("template"),
        "template_name": result.get("template_name"),
        "params": result.get("params"),
        "rules": result.get("rules"),
        "days": result.get("days"),
        "max_positions": result.get("max_positions"),
        "effective_positions": result.get("effective_positions"),
        "universe_mode": str(universe_mode or "custom"),
        "universe_codes": [str(x) for x in (universe_codes or [])],
        "universe_size": result.get("universe_size"),
        "signals_count": result.get("signals_count"),
        "skipped": result.get("skipped") or [],
        "metrics": result.get("metrics") or {},
        "train": result.get("train") or {},
        "test": result.get("test") or {},
        "trade_stats": result.get("trade_stats") or {},
        "verdict": result.get("verdict") or "",
        "plain": result.get("plain") or "",
        "exposure": result.get("exposure"),
        "turnover_annual": result.get("turnover_annual"),
        "trades": result.get("trades") or [],
        "equity": result.get("equity") or [],
        "benchmark": result.get("benchmark") or [],
        "limitations": result.get("limitations") or [],
        "source": str(source or "manual")[:30],
    }
    _path(rid).write_text(json.dumps(record, ensure_ascii=False, indent=1), encoding="utf-8")
    prune_runs(max_runs=max_runs)
    return _meta(record)


def list_runs(limit: int = 50, strategy_id: str | None = None) -> list[dict[str, Any]]:
    """Newest-first light metadata for history list and comparisons."""
    BACKTEST_DIR.mkdir(parents=True, exist_ok=True)
    out: list[dict[str, Any]] = []
    for p in BACKTEST_DIR.glob("bt-*.json"):
        try:
            data = json.loads(p.read_text(encoding="utf-8"))
        except Exception:  # noqa: BLE001
            continue
        if not data.get("id"):
            continue
        if strategy_id and data.get("strategy_id") != strategy_id:
            continue
        out.append(_meta(data))
    out.sort(key=lambda x: (int(x.get("created_ns") or 0), str(x.get("created_at") or ""), str(x.get("id") or "")), reverse=True)
    return out[: max(1, min(int(limit), 200))]


def get_run(rid: str) -> dict[str, Any] | None:
    safe = _safe_id(rid)
    if not safe:
        return None
    p = _path(safe)
    if not p.exists():
        return None
    try:
        return json.loads(p.read_text(encoding="utf-8"))
    except Exception:  # noqa: BLE001
        return None


def delete_run(rid: str) -> bool:
    safe = _safe_id(rid)
    if not safe:
        return False
    p = _path(safe)
    if not p.exists():
        return False
    try:
        p.unlink()
        return True
    except OSError:
        return False


def prune_runs(max_runs: int = MAX_RUNS) -> int:
    keep = max(1, min(int(max_runs), 200))
    paths: list[tuple[int, Path]] = []
    for p in BACKTEST_DIR.glob("bt-*.json"):
        try:
            data = json.loads(p.read_text(encoding="utf-8"))
            paths.append((int(data.get("created_ns") or 0), p))
        except Exception:  # noqa: BLE001
            continue
    paths.sort(key=lambda x: x[0], reverse=True)
    removed = 0
    for _, p in paths[keep:]:
        try:
            p.unlink()
            removed += 1
        except OSError:
            pass
    return removed
