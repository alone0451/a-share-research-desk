"""Pure market report service: no holdings, watchlist or position advice."""
from __future__ import annotations

import time
from datetime import datetime

from .session_analysis import _market_context
from .market_review import build_market_review


def build_live_market_review() -> tuple[dict, dict]:
    """Return (market_review, context) using only free market data.

    A transient quote/breadth failure should not produce an empty report; retry
    once before giving up and let the report explicitly say data is missing.
    """
    context: dict = {}
    for attempt in range(2):
        try:
            context = _market_context("手动")
        except Exception:  # noqa: BLE001
            context = {}
        if context.get("indices") and context.get("breadth"):
            break
        if attempt == 0:
            time.sleep(0.6)
    context["generated_at"] = datetime.now().isoformat(timespec="seconds")
    return build_market_review({"market_context": context}), context
