"""Configuration loading.

The tool is portfolio-agnostic.  Everything personal (universe filter, capital,
holdings) lives in a JSON config.  `config/default.json` is the general demo
universe; `config/personal.example.json` shows how to plug in a 30 万 / 6-stock
book without touching the code.
"""
from __future__ import annotations

import json
from dataclasses import dataclass, field
from pathlib import Path

from .profiles import Profile

ROOT = Path(__file__).resolve().parent.parent
DEFAULT_CONFIG = ROOT / "config" / "default.json"


@dataclass
class PositionConfig:
    quantity: float = 0.0
    cost: float = 0.0


@dataclass
class PortfolioConfig:
    capital_wan: float = 100.0
    cash_wan: float = 10.0
    cash_mode: str = "auto"   # auto: capital - position value; manual: cash_wan
    holdings: dict[str, float] = field(default_factory=dict)
    positions: dict[str, PositionConfig] = field(default_factory=dict)


@dataclass
class ScoringConfig:
    weights: dict[str, float] = field(default_factory=lambda: {
        "技术面": 0.35, "基本面": 0.25, "情绪/资金": 0.15, "风险": 0.15,
    })
    thesis_weight: float = 0.10
    compression: float = 0.55
    thresholds: dict[str, float] = field(default_factory=lambda: {
        "BUY": 70, "BUY_HALF": 62, "HOLD": 50,
    })


@dataclass
class RiskConfig:
    max_position_wan: float = 6.0
    max_stop_pct: float = 0.09
    high_atr: float = 0.05
    high_atr_max_wan: float = 3.5
    atr_rules: list[list[float]] = field(default_factory=lambda: [
        [0.045, 3.5], [0.03, 4.0], [0.02, 4.5], [0.0, 5.0],
    ])
    cash_buffer_pct: float = 0.10


@dataclass
class SelectionConfig:
    use_strategy: bool = False  # require a current strategy B signal for the daily new pick


@dataclass
class FeeConfig:
    commission_rate: float = 0.00025   # broker commission, 万2.5
    min_commission: float = 5.0
    stamp_duty: float = 0.0005         # sell only
    transfer_fee: float = 0.00001      # both sides


@dataclass
class LLMConfig:
    enabled: bool = False
    provider: str = "deepseek"
    model: str = "deepseek-chat"
    base_url: str = "https://api.deepseek.com/v1"
    api_key_env: str = "DEEPSEEK_API_KEY"
    api_key_file: str = "config/llm.local.json"
    temperature: float = 0.2
    timeout: int = 60
    max_calls: int = 40


@dataclass
class NewsConfig:
    enabled: bool = True
    provider: str = "eastmoney"
    limit: int = 8


@dataclass
class BacktestConfig:
    forward_days: int = 20
    history_days: int = 520


@dataclass
class MemoryConfig:
    enabled: bool = True
    db_path: str = "data/memory.db"
    horizon_days: int = 20
    benchmark: str = "sh000300"
    auto_save: bool = True
    auto_review: bool = True


@dataclass
class AppConfig:
    universe: dict[str, Profile]
    active_symbols: list[str]
    portfolio: PortfolioConfig
    scoring: ScoringConfig
    risk: RiskConfig
    fees: FeeConfig
    selection: SelectionConfig
    llm: LLMConfig
    news: NewsConfig
    backtest: BacktestConfig
    memory: MemoryConfig
    source: str = "default"
    profile: str = "balanced"
    watchlist: list[str] = field(default_factory=list)
    setup_completed: bool = False
    schedule_enabled: bool = True
    schedule_times: list[str] = field(default_factory=lambda: ["09:25", "11:35", "15:35"])


def _deep_merge(base, override):
    if isinstance(base, dict) and isinstance(override, dict):
        out = dict(base)
        for k, v in override.items():
            out[k] = _deep_merge(base.get(k), v) if k in base else v
        return out
    return override


def _load_json(path: Path) -> dict:
    return json.loads(path.read_text(encoding="utf-8"))


def load_config(path: str | Path | None = None) -> AppConfig:
    if not DEFAULT_CONFIG.exists():
        raise FileNotFoundError(f"missing default config: {DEFAULT_CONFIG}")
    base = _load_json(DEFAULT_CONFIG)
    source = "default"
    if path and str(path) not in ("default", "config/default.json"):
        over = _load_json(Path(path))
        source = str(path)
        over.pop("extends", None)
        base = _deep_merge(base, over)

    universe = {d["symbol"]: Profile.from_dict(d) for d in base.get("universe", [])}
    flt = base.get("universe_filter")
    active = [s for s in flt if s in universe] if flt else list(universe)

    p = base.get("portfolio", {})
    positions: dict[str, PositionConfig] = {}
    for k, v in (p.get("positions", {}) or {}).items():
        if isinstance(v, dict):
            positions[k] = PositionConfig(
                quantity=float(v.get("quantity", 0) or 0),
                cost=float(v.get("cost", 0) or 0),
            )
        elif isinstance(v, (int, float)):
            positions[k] = PositionConfig(quantity=float(v), cost=0.0)
    portfolio = PortfolioConfig(
        capital_wan=float(p.get("capital_wan", 100.0)),
        cash_wan=float(p.get("cash_wan", 10.0)),
        cash_mode=str(p.get("cash_mode", "auto")),
        holdings={k: float(v) for k, v in p.get("holdings", {}).items()},
        positions=positions,
    )

    s = base.get("scoring", {})
    scoring = ScoringConfig(
        weights=s.get("weights", ScoringConfig().weights),
        thesis_weight=float(s.get("thesis_weight", 0.10)),
        compression=float(s.get("compression", 0.55)),
        thresholds=s.get("thresholds", ScoringConfig().thresholds),
    )

    r = base.get("risk", {})
    risk = RiskConfig(
        max_position_wan=float(r.get("max_position_wan", 6.0)),
        max_stop_pct=float(r.get("max_stop_pct", 0.09)),
        high_atr=float(r.get("high_atr", 0.05)),
        high_atr_max_wan=float(r.get("high_atr_max_wan", 3.5)),
        atr_rules=r.get("atr_rules", RiskConfig().atr_rules),
        cash_buffer_pct=float(r.get("cash_buffer_pct", 0.10)),
    )

    sel = base.get("selection", {})
    selection = SelectionConfig(use_strategy=bool(sel.get("use_strategy", False)))

    f = base.get("fees", {})
    fees = FeeConfig(
        commission_rate=float(f.get("commission_rate", 0.00025)),
        min_commission=float(f.get("min_commission", 5.0)),
        stamp_duty=float(f.get("stamp_duty", 0.0005)),
        transfer_fee=float(f.get("transfer_fee", 0.00001)),
    )

    l = base.get("llm", {})
    llm = LLMConfig(
        enabled=bool(l.get("enabled", False)),
        provider=l.get("provider", "deepseek"),
        model=l.get("model", "deepseek-chat"),
        base_url=l.get("base_url", "https://api.deepseek.com/v1"),
        api_key_env=l.get("api_key_env", "DEEPSEEK_API_KEY"),
        api_key_file=l.get("api_key_file", "config/llm.local.json"),
        temperature=float(l.get("temperature", 0.2)),
        timeout=int(l.get("timeout", 60)),
        max_calls=int(l.get("max_calls", 40)),
    )

    n = base.get("news", {})
    news = NewsConfig(
        enabled=bool(n.get("enabled", True)),
        provider=n.get("provider", "eastmoney"),
        limit=int(n.get("limit", 8)),
    )

    b = base.get("backtest", {})
    backtest = BacktestConfig(
        forward_days=int(b.get("forward_days", 20)),
        history_days=int(b.get("history_days", 520)),
    )

    m = base.get("memory", {})
    memory = MemoryConfig(
        enabled=bool(m.get("enabled", True)),
        db_path=m.get("db_path", "data/memory.db"),
        horizon_days=int(m.get("horizon_days", 20)),
        benchmark=m.get("benchmark", "sh000300"),
        auto_save=bool(m.get("auto_save", True)),
        auto_review=bool(m.get("auto_review", True)),
    )

    return AppConfig(
        universe=universe, active_symbols=active, portfolio=portfolio,
        scoring=scoring, risk=risk, fees=fees, selection=selection, llm=llm, news=news,
        backtest=backtest, memory=memory, source=source,
        profile=str(base.get("profile", "balanced")),
        watchlist=[str(x) for x in base.get("watchlist", [])],
        setup_completed=bool(base.get("setup_completed", False)),
        schedule_enabled=bool(base.get("schedule", {}).get("enabled", True)),
        schedule_times=[str(x) for x in base.get("schedule", {}).get("times", ["09:25", "11:35", "15:35"])],
    )
