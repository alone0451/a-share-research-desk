from __future__ import annotations

from typing import Iterable

import pandas as pd

from ..data import fetch_bars


def _clean(df: pd.DataFrame) -> pd.DataFrame:
    d = df.copy()
    d["date"] = pd.to_datetime(d["date"])
    d = d.sort_values("date").drop_duplicates("date").reset_index(drop=True)
    return d


def load_panel(
    codes: Iterable[str], days: int = 520, offline: bool = False
) -> tuple[dict[str, pd.DataFrame], pd.DataFrame]:
    codes = list(dict.fromkeys(codes))
    panel: dict[str, pd.DataFrame] = {}
    for code in codes:
        try:
            panel[code] = _clean(fetch_bars(code, days=days, use_cache=True, offline=offline))
        except Exception:  # noqa: BLE001
            continue
    bench = _clean(fetch_bars("sh000300", days=days, use_cache=True, offline=offline))
    return panel, bench


def fetch_names(codes, offline: bool = False) -> dict[str, str]:
    from ..data import fetch_quotes
    try:
        q = fetch_quotes(codes, offline=offline)
        return {s: getattr(q.get(s), "name", s) for s in codes}
    except Exception:  # noqa: BLE001
        return {s: s for s in codes}
