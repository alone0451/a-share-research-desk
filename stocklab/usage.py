"""In-process LLM usage counters (reset when the web server restarts)."""
from __future__ import annotations

import threading

_LOCK = threading.Lock()
_STATS = {"calls": 0, "prompt_tokens": 0, "completion_tokens": 0, "total_tokens": 0}


def record(usage: dict | None) -> None:
    u = usage or {}
    with _LOCK:
        _STATS["calls"] += 1
        _STATS["prompt_tokens"] += int(u.get("prompt_tokens") or 0)
        _STATS["completion_tokens"] += int(u.get("completion_tokens") or 0)
        _STATS["total_tokens"] += int(u.get("total_tokens") or (int(u.get("prompt_tokens") or 0) + int(u.get("completion_tokens") or 0)))


def snapshot() -> dict:
    with _LOCK:
        data = dict(_STATS)
    # Rough estimate only; actual provider pricing may differ.
    data["estimated_cost_cny"] = round(
        data["prompt_tokens"] / 1_000_000 * 2.0 + data["completion_tokens"] / 1_000_000 * 8.0, 4
    )
    return data
