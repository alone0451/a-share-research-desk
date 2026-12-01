"""Risk profiles: the only high-impact strategy parameters a user needs.

All factor weights, score thresholds, screen filters and position caps are
pre-set here.  The UI exposes only the profile + max single position + capital
/cash.  This keeps the daily brief simple while still changing the outcome in
a meaningful, auditable way.
"""
from __future__ import annotations

from dataclasses import dataclass, replace

from .config import AppConfig
from .screener import ScreenFilters


@dataclass(frozen=True)
class RiskProfile:
    key: str
    label: str
    thresholds: dict
    screen: ScreenFilters
    max_position_wan: float
    max_stop_pct: float
    add_min: float
    trim_below: float


PROFILES: dict[str, RiskProfile] = {
    "conservative": RiskProfile(
        key="conservative", label="稳健",
        thresholds={"BUY": 72.0, "BUY_HALF": 65.0, "HOLD": 52.0},
        screen=ScreenFilters(
            min_cap_yi=100, max_pe=25, max_pb=5, min_turnover=0.8,
            prefilter_n=30, top_n=6,
        ),
        max_position_wan=4.0, max_stop_pct=0.06,
        add_min=72.0, trim_below=55.0,
    ),
    "balanced": RiskProfile(
        key="balanced", label="均衡",
        thresholds={"BUY": 70.0, "BUY_HALF": 62.0, "HOLD": 50.0},
        screen=ScreenFilters(
            min_cap_yi=50, max_pe=40, max_pb=8, min_turnover=0.5,
            prefilter_n=30, top_n=8,
        ),
        max_position_wan=6.0, max_stop_pct=0.08,
        add_min=65.0, trim_below=50.0,
    ),
    "aggressive": RiskProfile(
        key="aggressive", label="激进",
        thresholds={"BUY": 68.0, "BUY_HALF": 60.0, "HOLD": 48.0},
        screen=ScreenFilters(
            min_cap_yi=30, max_pe=60, max_pb=10, min_turnover=0.3,
            prefilter_n=40, top_n=10,
        ),
        max_position_wan=8.0, max_stop_pct=0.10,
        add_min=60.0, trim_below=48.0,
    ),
}


def get_profile(key: str | None) -> RiskProfile:
    return PROFILES.get(key or "balanced", PROFILES["balanced"])


def apply_profile(
    config: AppConfig, key: str | None = None, max_position_wan: float | None = None
) -> tuple[AppConfig, RiskProfile]:
    p = get_profile(key)
    m = float(max_position_wan) if max_position_wan and max_position_wan > 0 else p.max_position_wan
    scoring = replace(config.scoring, thresholds=dict(p.thresholds))
    risk = replace(
        config.risk,
        max_position_wan=m,
        max_stop_pct=p.max_stop_pct,
        high_atr_max_wan=min(config.risk.high_atr_max_wan, m),
    )
    cfg = replace(config, scoring=scoring, risk=risk, profile=p.key)
    return cfg, p
