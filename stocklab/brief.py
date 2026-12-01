"""Daily brief: turn research results into clear, actionable instructions.

The user's two questions:
  1. What do I do with each existing holding?
  2. What (if anything) should I open today?

The output is deliberately decisive: 加仓 / 持有 / 减仓 / 清仓 / 等回踩 / 观察,
with an amount/price.  The reasoning is kept for the collapsible detail view.
"""
from __future__ import annotations

from collections import Counter
from dataclasses import asdict, dataclass, field

from .config import AppConfig
from .strategy import RiskProfile

STANCE_LABEL = {"BUY": "买入", "BUY_HALF": "半仓", "HOLD": "持有", "AVOID": "回避"}
ACTION_LABEL = {
    "ADD": "加仓", "HOLD": "持有", "TRIM": "减仓",
    "EXIT": "清仓", "WAIT": "等回踩", "WATCH": "观察",
}
PRIORITY = {"EXIT": 1, "TRIM": 2, "WAIT": 3, "ADD": 4, "HOLD": 5, "WATCH": 6}
WATCH_LABEL = {"BUY": "可建仓", "WAIT": "等回踩", "WATCH": "观察", "AVOID": "回避"}


@dataclass
class HoldingAction:
    symbol: str
    code: str
    name: str
    action: str
    action_label: str
    action_detail: str
    reason: str
    quantity: float
    cost: float
    price: float
    pnl_pct: float | None
    market_value_wan: float
    composite: float
    stance: str
    stop: float
    change_pct: float | None = None
    priority: int = 5

    def to_dict(self) -> dict:
        return asdict(self)


@dataclass
class WatchAction:
    symbol: str
    code: str
    name: str
    action: str
    action_label: str
    action_detail: str
    reason: str
    price: float
    entry_low: float
    entry_high: float
    stop: float
    tp1: float
    composite: float
    stance: str
    change_pct: float | None = None

    def to_dict(self) -> dict:
        return asdict(self)


@dataclass
class NewPick:
    has_pick: bool
    action: str
    action_label: str
    symbol: str = ""
    code: str = ""
    name: str = ""
    entry_low: float = 0.0
    entry_high: float = 0.0
    stop: float = 0.0
    tp1: float = 0.0
    position_wan: float = 0.0
    composite: float = 0.0
    stance: str = ""
    reason: str = ""

    def to_dict(self) -> dict:
        return asdict(self)


@dataclass
class DailyBrief:
    profile: str
    profile_label: str
    summary: str
    holdings: list[HoldingAction] = field(default_factory=list)
    watchlist: list[WatchAction] = field(default_factory=list)
    new_pick: NewPick | None = None
    no_pick_reason: str = ""
    cash_wan: float = 0.0
    cash_mode: str = "auto"
    position_wan: float = 0.0
    market: str = ""
    generated_at: str = ""

    def to_dict(self) -> dict:
        return {
            "profile": self.profile,
            "profile_label": self.profile_label,
            "summary": self.summary,
            "holdings": [h.to_dict() for h in self.holdings],
            "watchlist": [w.to_dict() for w in self.watchlist],
            "new_pick": self.new_pick.to_dict() if self.new_pick else None,
            "no_pick_reason": self.no_pick_reason,
            "cash_wan": self.cash_wan,
            "cash_mode": self.cash_mode,
            "position_wan": self.position_wan,
            "market": self.market,
            "generated_at": self.generated_at,
        }


def _money(x: float) -> str:
    return f"{x:.1f} 万"


def _shares(qty: float) -> int:
    return int(qty // 100 * 100) if qty >= 100 else int(qty)


def _holding_action(r, pos, config: AppConfig, profile: RiskProfile,
                    cash_wan: float) -> HoldingAction:
    s = r.snapshot
    price = float(s.close)
    cost = float(pos.cost)
    qty = float(pos.quantity)
    pnl = (price / cost - 1) if cost > 0 else None
    current_wan = qty * price / 10000
    target = min(float(r.proposal.position_wan), float(config.risk.max_position_wan))
    stop = float(r.proposal.stop)

    action = "HOLD"
    detail = f"持有；跌破 {stop:.2f} 再减"
    reason = (
        f"综合 {r.composite:.1f}，研究 {STANCE_LABEL.get(r.research_stance, r.research_stance)}，"
        f"PM {STANCE_LABEL.get(r.stance, r.stance)}。"
    )

    risk_veto = bool(r.risk_decision and r.risk_decision.final_position_wan <= 0)
    if r.stance == "AVOID" or risk_veto:
        action = "EXIT"
        detail = f"清仓 {_shares(qty)} 股"
        reason = "研究/风控否决，逻辑或趋势已破坏；不补仓。"
    elif price < stop:
        action = "EXIT"
        detail = f"清仓 {_shares(qty)} 股"
        reason = f"跌破止损 {stop:.2f}，先控制回撤。"
    elif cost > 0 and price <= cost * 0.92:
        action = "TRIM"
        detail = f"减仓 50%（约 {_shares(qty * 0.5)} 股）"
        reason = f"触及成本 -8% 线（成本 {cost:.3f}），先减一半。"
    elif r.stance == "HOLD" and (price < s.ma20 or (pnl is not None and pnl < -0.05)):
        action = "TRIM"
        detail = f"减仓 50%（约 {_shares(qty * 0.5)} 股）"
        reason = "结论转中性且走势偏弱，降低暴露。"
    elif r.composite < profile.trim_below and r.stance != "AVOID":
        action = "TRIM"
        detail = f"减仓 50%（约 {_shares(qty * 0.5)} 股）"
        reason = f"综合 {r.composite:.1f} 低于{profile.label}门槛，先减一半。"
    elif r.stance in ("BUY", "BUY_HALF"):
        extended = price > s.ma20 * 1.05 or s.rsi14 > 70
        can_add = (
            r.composite >= profile.add_min
            and current_wan < target * 0.9
            and cash_wan >= 0.5
            and price <= r.proposal.entry_high
            and not extended
        )
        if can_add:
            add_wan = min(target - current_wan, cash_wan)
            add_shares = int(add_wan * 10000 / price // 100 * 100)
            if add_wan >= 0.5 and add_shares >= 100:
                action = "ADD"
                detail = f"加仓 {add_wan:.1f} 万（约 {add_shares} 股）"
                reason = f"综合 {r.composite:.1f} ≥ {profile.add_min:.0f}，未追高，仓位仍低于目标。"
        if action == "HOLD" and extended:
            action = "WAIT"
            detail = f"等回踩 {r.proposal.entry_low:.2f}-{r.proposal.entry_high:.2f} 再加"
            reason = "结论偏多但短期超买，追高不划算。"
        elif action == "HOLD" and price > r.proposal.entry_high:
            action = "WAIT"
            detail = f"等回踩 {r.proposal.entry_low:.2f}-{r.proposal.entry_high:.2f} 再加"
            reason = "现价高于买入区，等回踩。"

    if action == "TRIM" and _shares(qty * 0.5) < 100 and qty >= 100:
        action = "EXIT"
        detail = f"清仓 {_shares(qty)} 股"
        reason = "仓位太小，减半不足 100 股，直接清仓。"

    return HoldingAction(
        symbol=r.snapshot.symbol, code=r.snapshot.symbol[2:], name=r.snapshot.name,
        action=action, action_label=ACTION_LABEL[action], action_detail=detail,
        reason=reason, quantity=qty, cost=cost, price=price, pnl_pct=pnl,
        market_value_wan=round(current_wan, 2), composite=round(r.composite, 1),
        stance=r.stance, stop=round(stop, 2),
        change_pct=round(float(r.snapshot.change_pct), 2), priority=PRIORITY[action],
    )


def _watch_action(r, config: AppConfig, profile: RiskProfile) -> WatchAction:
    extended = r.snapshot.close > r.snapshot.ma20 * 1.05 or r.snapshot.rsi14 > 70
    if r.stance == "AVOID":
        action, detail = "AVOID", "不碰；等基本面/趋势修复再看"
        reason = "研究/风控偏空。"
    elif r.stance in ("BUY", "BUY_HALF"):
        pos = min(float(r.proposal.position_wan), float(config.risk.max_position_wan))
        if not extended and r.snapshot.close <= r.proposal.entry_high:
            action = "BUY"
            detail = (f"可建仓 {pos:.1f} 万；买区 {r.proposal.entry_low:.2f}-{r.proposal.entry_high:.2f}，"
                      f"止损 {r.proposal.stop:.2f}")
            reason = f"综合 {r.composite:.1f}，结论 {STANCE_LABEL.get(r.stance, r.stance)}。"
        else:
            action = "WAIT"
            detail = f"等回踩 {r.proposal.entry_low:.2f}-{r.proposal.entry_high:.2f} 再考虑"
            reason = "结论偏多但短期偏高/不在买区。"
    else:
        action, detail = "WATCH", "观察；等分数或趋势转强"
        reason = f"综合 {r.composite:.1f}，暂未达到建仓门槛。"
    return WatchAction(
        symbol=r.snapshot.symbol, code=r.snapshot.symbol[2:], name=r.snapshot.name,
        action=action, action_label=WATCH_LABEL[action], action_detail=detail, reason=reason,
        price=round(float(r.snapshot.close), 2),
        entry_low=round(float(r.proposal.entry_low), 2),
        entry_high=round(float(r.proposal.entry_high), 2),
        stop=round(float(r.proposal.stop), 2), tp1=round(float(r.proposal.tp1), 2),
        composite=round(r.composite, 1), stance=r.stance,
        change_pct=round(float(r.snapshot.change_pct), 2),
    )


def _new_pick(pick_results: list, config: AppConfig, profile: RiskProfile,
              cash_wan: float, held: set[str]) -> tuple[NewPick | None, str]:
    if cash_wan < 0.5:
        return None, "现金不足 0.5 万，今天不建仓。"
    candidates = [
        r for r in pick_results
        if r.snapshot.symbol not in held
        and r.stance in ("BUY", "BUY_HALF")
        and r.proposal.position_wan > 0
        and not (r.risk_decision and r.risk_decision.final_position_wan <= 0)
    ]
    if not candidates:
        return None, "今天没有同时满足分数、风控和仓位的标的。"
    candidates.sort(key=lambda r: r.composite, reverse=True)
    r = candidates[0]
    pos = min(float(r.proposal.position_wan), float(config.risk.max_position_wan), cash_wan)
    if pos < 0.5:
        return None, "候选仓位不足 0.5 万，今天不建仓。"
    extended = r.snapshot.close > r.snapshot.ma20 * 1.05 or r.snapshot.rsi14 > 70
    in_zone = r.snapshot.close <= r.proposal.entry_high and not extended
    if in_zone:
        action = "BUY"
        label = "建仓" if r.stance == "BUY" else "建仓（半仓）"
    else:
        action, label = "WAIT", "等回踩"
    reason = r.memo.summary if r.memo else r.rationale
    return NewPick(
        has_pick=True, action=action, action_label=label,
        symbol=r.snapshot.symbol, code=r.snapshot.symbol[2:], name=r.snapshot.name,
        entry_low=round(float(r.proposal.entry_low), 2),
        entry_high=round(float(r.proposal.entry_high), 2),
        stop=round(float(r.proposal.stop), 2), tp1=round(float(r.proposal.tp1), 2),
        position_wan=round(pos, 1), composite=round(r.composite, 1),
        stance=r.stance, reason=reason,
    ), ""


def build_brief(
    holdings_results: list,
    pick_results: list,
    config: AppConfig,
    profile: RiskProfile,
    market: str = "",
    generated_at: str = "",
    cash_wan: float | None = None,
    watch_results: list | None = None,
) -> DailyBrief:
    by_symbol = {r.snapshot.symbol: r for r in holdings_results}
    holdings: list[HoldingAction] = []
    position_wan = 0.0
    cash = float(cash_wan) if cash_wan is not None else float(config.portfolio.cash_wan)

    for sym, pos in config.portfolio.positions.items():
        if pos.quantity <= 0:
            continue
        r = by_symbol.get(sym)
        if r is None:
            price = pos.cost
            holdings.append(HoldingAction(
                symbol=sym, code=sym[2:], name=sym,
                action="WATCH", action_label="观察",
                action_detail="数据缺失，暂不操作",
                reason="今天没有取到这只票的行情/研究结果，先观察。",
                quantity=pos.quantity, cost=pos.cost, price=price,
                pnl_pct=None, market_value_wan=round(pos.quantity * price / 10000, 2),
                composite=0.0, stance="", stop=0.0, priority=PRIORITY["WATCH"],
            ))
            continue
        action = _holding_action(r, pos, config, profile, cash)
        holdings.append(action)
        position_wan += action.market_value_wan
        # Cash available for each add is reduced as we allocate, so the plan
        # does not spend the same cash twice.
        if action.action == "ADD":
            try:
                add_wan = float(action.action_detail.split("加仓 ")[1].split(" 万")[0])
                cash -= add_wan
            except Exception:  # noqa: BLE001
                pass
    holdings.sort(key=lambda h: (h.priority, h.code))

    held = {h.symbol for h in holdings}
    watch_actions = [_watch_action(r, config, profile) for r in (watch_results or [])
                     if r.snapshot.symbol not in held]
    watch_actions.sort(key=lambda w: {"BUY": 1, "WAIT": 2, "WATCH": 3, "AVOID": 4}.get(w.action, 3))
    pick, no_pick_reason = _new_pick(pick_results, config, profile, cash, held)

    counts = Counter(h.action for h in holdings)
    if holdings:
        holdings_txt = (
            f"持仓 {len(holdings)} 只：加仓 {counts.get('ADD',0)}、持有 {counts.get('HOLD',0)}、"
            f"减仓 {counts.get('TRIM',0)}、清仓 {counts.get('EXIT',0)}、"
            f"等回踩 {counts.get('WAIT',0)}、观察 {counts.get('WATCH',0)}"
        )
    else:
        holdings_txt = "当前无持仓"
    watch_txt = ""
    if watch_actions:
        wc = Counter(w.action for w in watch_actions)
        watch_txt = (f"自选 {len(watch_actions)} 只：可建仓 {wc.get('BUY',0)}、"
                     f"等回踩 {wc.get('WAIT',0)}、观察 {wc.get('WATCH',0)}、回避 {wc.get('AVOID',0)}；")
    if pick:
        new_txt = f"新仓：{pick.name} {pick.action_label} {pick.position_wan:.1f} 万"
    else:
        new_txt = f"新仓：不建仓（{no_pick_reason}）"
    summary = f"{profile.label}｜{holdings_txt}；{watch_txt}{new_txt}。"

    return DailyBrief(
        profile=profile.key, profile_label=profile.label, summary=summary,
        holdings=holdings, watchlist=watch_actions, new_pick=pick, no_pick_reason=no_pick_reason,
        cash_wan=round(cash, 2), cash_mode=config.portfolio.cash_mode,
        position_wan=round(position_wan, 2),
        market=market, generated_at=generated_at,
    )
