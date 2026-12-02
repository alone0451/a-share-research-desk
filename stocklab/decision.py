"""One current decision per stock.

Research answers "is this stock worth owning?".  A strategy answers "does my
rule system want to own it now?".  The board should answer only one question:
"what do I do with it now?".

This module is deliberately deterministic and read-only.  It does not change
scores, B/S rules, sizing or the LLM narrative; it only reconciles the three
inputs in this order:

    risk constraint  >  active strategy  >  research conclusion

When an active strategy exists, research is evidence, not an execution order.
Without an active strategy, research supplies the decision.
"""
from __future__ import annotations

from datetime import datetime

STANCE_LABEL = {
    "BUY": "买入",
    "BUY_HALF": "可半仓",
    "HOLD": "持有/观察",
    "AVOID": "回避",
    "WATCH": "观察",
}

ACTION_TONE = {
    "买入": "buy",
    "加仓": "buy",
    "持有": "hold",
    "减仓": "reduce",
    "清仓": "reduce",
    "等待 B": "wait",
    "等回踩": "wait",
    "观察": "watch",
    "回避": "avoid",
    "待分析": "pending",
}

STRATEGY_STATE_LABEL = {True: "持仓", False: "空仓", None: "—"}


def _num(value) -> float | None:
    try:
        if value is None:
            return None
        out = float(value)
        return out if out == out else None
    except (TypeError, ValueError):
        return None


def _text(value) -> str:
    return str(value or "").strip()


def _research(result: dict | None, research_at: str | None) -> dict | None:
    if not isinstance(result, dict):
        return None
    stance = _text(result.get("stance") or result.get("research_stance")).upper()
    if stance not in STANCE_LABEL:
        return None
    return {
        "stance": stance,
        "label": STANCE_LABEL[stance],
        "composite": _num(result.get("composite")),
        "price": _num(result.get("price")),
        "entry_low": _num(result.get("entry_low")),
        "entry_high": _num(result.get("entry_high")),
        "stop": _num(result.get("stop")),
        "at": research_at or "",
    }


def _strategy(strategy: dict | None) -> dict:
    strategy = strategy or {}
    active = strategy.get("strategy") or {}
    has_strategy = bool(active.get("name") or active.get("id"))
    raw_in_pos = strategy.get("in_pos")
    in_pos = raw_in_pos if isinstance(raw_in_pos, bool) else None
    latest = strategy.get("latest") or {}
    latest_text = ""
    if latest.get("type"):
        latest_text = str(latest.get("type") or "")
        if latest.get("date"):
            latest_text += " " + str(latest.get("date"))
        if latest.get("price") is not None:
            latest_text += f" @{float(latest['price']):.2f}"
    return {
        "active": has_strategy,
        "id": active.get("id") or "",
        "name": active.get("name") or "",
        "template": active.get("template") or "",
        "in_pos": in_pos,
        "state": STRATEGY_STATE_LABEL.get(in_pos, "—") if has_strategy else "—",
        "latest": latest if isinstance(latest, dict) else {},
        "latest_text": latest_text,
        "reason": _text(latest.get("reason") or strategy.get("last_exit_reason")),
    }


def _position_qty(position: dict | None) -> float:
    if isinstance(position, dict):
        return _num(position.get("quantity")) or 0.0
    if position is None:
        return 0.0
    return _num(getattr(position, "quantity", 0)) or 0.0


def build_decision(result: dict | None = None, strategy: dict | None = None,
                   position: dict | None = None, *,
                   current_price: float | None = None,
                   research_at: str | None = None,
                   report_id: str | None = None) -> dict:
    """Reconcile risk, strategy and research into one current action."""
    research = _research(result, research_at)
    strat = _strategy(strategy)
    held = _position_qty(position) > 0
    price = _num(current_price)
    if price is None and research:
        price = research.get("price")

    action = "待分析"
    owner = "—"
    reason = "还没有个股分析报告；先分析，再决定动作。"

    # 1) Risk constraint has the highest priority: a broken stop wins.
    if held and research and research.get("stop") is not None and price is not None:
        if price <= float(research["stop"]):
            action = "清仓"
            owner = "风控"
            reason = (
                f"现价 {price:.2f} 已跌破止损 {float(research['stop']):.2f}，"
                "先控制回撤，不走策略/研究的分歧流程。"
            )
            return _decision(action, owner, reason, research, strat, price,
                             report_id, conflict=False, conflict_note="")

    # 2) Active strategy is the execution gate.
    if strat["active"]:
        state = strat["in_pos"]
        if state is True:
            if held:
                action, owner = "持有", "策略"
                reason = "策略当前持仓，按策略规则管理；单日波动不改结论。"
            else:
                action, owner = "观察", "策略"
                reason = "策略当前持仓，但账户未持有；不追高，等回踩或下一次信号。"
        elif state is False:
            if held:
                action, owner = "减仓", "策略"
                reason = "策略当前空仓，账户仍持有；按策略先减仓/退出，避免策略和账户不一致。"
            else:
                action, owner = "等待 B", "策略"
                reason = "策略当前空仓，等待新的 B 信号；研究结论不直接变成买入。"
        else:
            action, owner = "观察", "策略"
            reason = "策略状态暂不可用，先观察；不要仅凭单日涨跌追买。"
    elif research:
        # 3) No active strategy: research supplies the decision.
        stance = research["stance"]
        entry_high = research.get("entry_high")
        if held:
            owner = "研究"
            if stance == "AVOID":
                action = "清仓"
                reason = "没有启用策略；研究结论回避，已有持仓先退出。"
            elif stance in ("BUY", "BUY_HALF"):
                action = "持有"
                reason = "没有启用策略；研究结论偏多，已有持仓先持有，是否加仓看现金和风控。"
            else:
                action = "持有"
                reason = "没有启用策略；研究结论中性，已有持仓先持有。"
        else:
            owner = "研究"
            if stance in ("BUY", "BUY_HALF"):
                if entry_high is not None and price is not None and price > entry_high:
                    action = "等回踩"
                    reason = (
                        f"研究结论偏多，但现价 {price:.2f} 高于买入区上沿 {entry_high:.2f}；"
                        "等回踩再考虑。"
                    )
                else:
                    action = "买入"
                    reason = "没有启用策略；研究结论偏多且价格在买入区，按风控仓位分批。"
            elif stance == "AVOID":
                action = "回避"
                reason = "没有启用策略；研究结论回避，暂时不参与。"
            else:
                action = "观察"
                reason = "没有启用策略；研究结论中性，先观察。"

    conflict, note = _conflict(action, held, research, strat)
    return _decision(action, owner, reason, research, strat, price,
                     report_id, conflict=conflict, conflict_note=note)


def _decision(action: str, owner: str, reason: str, research: dict | None,
              strat: dict, price: float | None, report_id: str | None,
              *, conflict: bool, conflict_note: str) -> dict:
    return {
        "action": action,
        "tone": ACTION_TONE.get(action, "pending"),
        "owner": owner,
        "reason": reason,
        "conflict": bool(conflict),
        "conflict_note": conflict_note,
        "price": round(price, 2) if price is not None else None,
        "research": research,
        "strategy": strat,
        "report_id": report_id or "",
        "as_of": datetime.now().isoformat(timespec="seconds"),
    }


def _conflict(action: str, held: bool, research: dict | None,
              strat: dict) -> tuple[bool, str]:
    if not strat.get("active"):
        return False, ""
    if strat.get("in_pos") is False and held:
        return True, "策略当前空仓，账户仍持有；当前按策略先减仓/退出。"
    if strat.get("in_pos") is True and not held:
        return True, "策略当前持仓，账户未持有；当前不追高，等回踩或下一次信号。"
    if not research:
        return False, ""
    if strat.get("in_pos") is False and research["stance"] in ("BUY", "BUY_HALF") and not held:
        return True, "研究结论偏多，但策略当前空仓、未触发 B；当前按策略等待。"
    if strat.get("in_pos") is True and research["stance"] == "AVOID" and held:
        return True, "研究结论偏空，但策略当前持仓、未触发 S；当前按策略持有，注意风险。"
    return False, ""
