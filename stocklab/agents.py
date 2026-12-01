"""Multi-agent research pipeline.

Roles mirror the TradingAgents / AI-hedge-fund pattern:

  TechnicalAnalyst / FundamentalAnalyst / SentimentAnalyst / RiskAnalyst
        -> BullResearcher vs BearResearcher (2 rounds)
        -> Trader (entry / stop / targets / size)
        -> RiskManager (approve / adjust / veto)

Every number is computed from data or from an explicit manual profile score.
The output is research, not an execution instruction.
"""
from __future__ import annotations

import math
from dataclasses import dataclass, field, asdict
from typing import Any

from .config import AppConfig, RiskConfig
from .indicators import Snapshot
from .news import NewsItem, news_score, summarize
from .profiles import Profile
from .research import ResearchMemo, build_memo


def _f(x: float, nd: int = 2, suffix: str = "") -> str:
    if x is None or (isinstance(x, float) and not math.isfinite(x)):
        return "N/A"
    return f"{x:.{nd}f}{suffix}"


def _pct(x: float, nd: int = 1) -> str:
    if x is None or (isinstance(x, float) and not math.isfinite(x)):
        return "N/A"
    return f"{x * 100:+.{nd}f}%"


def _clip(x: float) -> float:
    return max(0.0, min(100.0, x))


@dataclass
class AgentReport:
    role: str
    score: float
    weight: float
    positives: list[str] = field(default_factory=list)
    negatives: list[str] = field(default_factory=list)
    data: dict[str, Any] = field(default_factory=dict)


@dataclass
class Argument:
    side: str          # "bull" | "bear"
    topic: str
    text: str
    weight: float


@dataclass
class Speech:
    round: int
    side: str
    text: str
    source: str = "rule"


@dataclass
class DebateVerdict:
    winner: str          # bull | bear | draw
    winner_label: str
    confidence: float
    strongest_bull: str
    strongest_bear: str
    summary: str
    impact: str

    def to_dict(self) -> dict:
        return asdict(self)


@dataclass
class Proposal:
    stance: str
    position_wan: float
    entry_low: float
    entry_high: float
    stop: float
    stop_pct: float
    tp1: float
    tp2: float
    rr: float          # reward/risk to TP1
    notes: list[str] = field(default_factory=list)


@dataclass
class ResearchResult:
    snapshot: Snapshot
    profile: Profile
    reports: dict[str, AgentReport]
    thesis_score: float
    composite: float
    raw_composite: float
    overlap_penalty: float
    stance: str
    confidence: float
    rationale: str
    proposal: Proposal
    risk_flags: list[str] = field(default_factory=list)
    target_wan: float = 0.0
    news: list[dict[str, Any]] = field(default_factory=list)
    memo: ResearchMemo | None = None
    research_stance: str = ""
    risk_decision: "RiskDecision | None" = None

    def to_dict(self) -> dict[str, Any]:
        d = {
            "symbol": self.snapshot.symbol,
            "name": self.snapshot.name,
            "date": self.snapshot.date,
            "close": self.snapshot.close,
            "composite": round(self.composite, 1),
            "raw_composite": round(self.raw_composite, 1),
            "overlap_penalty": round(self.overlap_penalty, 1),
            "stance": self.stance,
            "confidence": round(self.confidence, 2),
            "thesis_score": round(self.thesis_score, 1),
            "reports": {k: asdict(v) for k, v in self.reports.items()},
            "proposal": asdict(self.proposal),
            "risk_flags": self.risk_flags,
            "target_wan": self.target_wan,
            "news": self.news,
            "memo": self.memo.to_dict() if self.memo else None,
            "research_stance": self.research_stance or self.stance,
            "risk_decision": asdict(self.risk_decision) if self.risk_decision else None,
        }
        return d


# --------------------------------------------------------------------------
# Analysts
# --------------------------------------------------------------------------
def technical_analyst(s: Snapshot) -> AgentReport:
    score = 0.0
    pos: list[str] = []
    neg: list[str] = []

    if s.trend == "bull":
        score += 25
        pos.append(f"收盘 {_f(s.close)} 在 MA20 {_f(s.ma20)}、MA60 {_f(s.ma60)} 上方，趋势多头")
    elif s.trend == "bear":
        neg.append(f"收盘 {_f(s.close)} 跌破 MA20 {_f(s.ma20)} 与 MA60 {_f(s.ma60)}，趋势空头")
    else:
        score += 12
        pos.append(f"均线缠绕（MA20 {_f(s.ma20)} / MA60 {_f(s.ma60)}），震荡")

    if s.close > s.ma20:
        score += 10
        pos.append(f"站上 MA20 {_f(s.ma20)}")
    else:
        neg.append(f"在 MA20 {_f(s.ma20)} 下方")

    if s.close > s.ma60:
        score += 8
        pos.append(f"站上 MA60 {_f(s.ma60)}")
    else:
        neg.append(f"在 MA60 {_f(s.ma60)} 下方")

    r = s.rsi14
    if 45 <= r <= 65:
        score += 15
        pos.append(f"RSI14 {_f(r, 1)}，中性偏强，未超买")
    elif 35 <= r < 45:
        score += 8
        pos.append(f"RSI14 {_f(r, 1)}，偏弱但未超卖")
    elif 30 <= r < 35:
        score += 5
        pos.append(f"RSI14 {_f(r, 1)}，接近超卖")
    elif 65 < r <= 75:
        score += 5
        neg.append(f"RSI14 {_f(r, 1)}，偏热")
    elif r > 75:
        neg.append(f"RSI14 {_f(r, 1)}，超买")
    elif r < 30:
        score += 3
        neg.append(f"RSI14 {_f(r, 1)}，超卖但趋势未稳")

    if s.macd_hist > 0:
        score += 12
        pos.append(f"MACD 柱 {_f(s.macd_hist, 3)} 为正，动能向上")
    else:
        neg.append(f"MACD 柱 {_f(s.macd_hist, 3)} 为负，动能偏弱")

    if s.ret20 > 0:
        score += 10
        pos.append(f"20 日涨幅 {_pct(s.ret20)}")
    else:
        neg.append(f"20 日跌幅 {_pct(s.ret20)}")

    if math.isfinite(s.rs20) and s.rs20 > 0:
        score += 10
        pos.append(f"20 日相对沪深300 {_pct(s.rs20)}，跑赢")
    elif math.isfinite(s.rs20):
        neg.append(f"20 日相对沪深300 {_pct(s.rs20)}，跑输")

    vr = s.vol_ratio
    if 1.0 <= vr <= 2.0:
        score += 5
        pos.append(f"量比 {_f(vr)}，温和放量")
    elif 0.7 <= vr < 1.0:
        score += 3
        pos.append(f"量比 {_f(vr)}，缩量")
    elif vr > 2.5:
        neg.append(f"量比 {_f(vr)}，放量过猛，警惕情绪顶")

    return AgentReport(
        "技术面", _clip(score), 0.35, pos[:4], neg[:4],
        {"ma20": s.ma20, "ma60": s.ma60, "rsi14": s.rsi14,
         "macd_hist": s.macd_hist, "rs20": s.rs20},
    )


def fundamental_analyst(s: Snapshot, p: Profile) -> AgentReport:
    score = p.valuation / 5 * 40 + p.moat / 5 * 20
    pos: list[str] = []
    neg: list[str] = []

    pe, pb = s.pe, s.pb
    if 0 < pe <= 12:
        score += 20
        pos.append(f"PE {_f(pe, 1)}，低估值区间")
    elif 12 < pe <= 20:
        score += 14
        pos.append(f"PE {_f(pe, 1)}，估值合理偏低")
    elif 20 < pe <= 30:
        score += 8
        pos.append(f"PE {_f(pe, 1)}，估值中性")
    elif 30 < pe <= 45:
        score += 2
        neg.append(f"PE {_f(pe, 1)}，估值偏高")
    elif pe > 45:
        neg.append(f"PE {_f(pe, 1)}，估值高")

    if 0 < pb <= 1.2:
        score += 15
        pos.append(f"PB {_f(pb, 2)}，破净附近")
    elif 1.2 < pb <= 2:
        score += 10
        pos.append(f"PB {_f(pb, 2)}，低 PB")
    elif 2 < pb <= 4:
        score += 5
    elif pb > 8:
        neg.append(f"PB {_f(pb, 2)}，偏高")

    score += p.dividend / 5 * 10
    if p.dividend >= 4:
        pos.append(f"股息评分 {p.dividend:.1f}/5，现金流回报好")
    elif p.dividend <= 1.5:
        neg.append(f"股息评分 {p.dividend:.1f}/5，回报主要靠成长")

    pos.insert(0, f"人工研究：护城河 {p.moat:.1f}/5，估值 {p.valuation:.1f}/5")
    if p.valuation <= 2.5:
        neg.append(f"人工研究估值评分仅 {p.valuation:.1f}/5")

    return AgentReport(
        "基本面", _clip(score), 0.25, pos[:4], neg[:4],
        {"pe": pe, "pb": pb, "moat": p.moat, "valuation": p.valuation,
         "dividend": p.dividend},
    )


def sentiment_analyst(s: Snapshot, news_items: list[NewsItem] | None = None) -> AgentReport:
    score = 0.0
    pos: list[str] = []
    neg: list[str] = []

    if s.ret5 > 0.03:
        score += 20
        pos.append(f"5 日 {_pct(s.ret5)}，短线强势")
    elif s.ret5 > 0:
        score += 15
        pos.append(f"5 日 {_pct(s.ret5)}，小幅走强")
    else:
        neg.append(f"5 日 {_pct(s.ret5)}，短线走弱")

    if s.ret20 > 0.10:
        score += 20
        pos.append(f"20 日 {_pct(s.ret20)}，中期趋势强")
    elif s.ret20 > 0:
        score += 15
        pos.append(f"20 日 {_pct(s.ret20)}")
    else:
        neg.append(f"20 日 {_pct(s.ret20)}")

    if math.isfinite(s.rs20) and s.rs20 > 0.05:
        score += 25
        pos.append(f"相对沪深300 {_pct(s.rs20)}，明显跑赢")
    elif math.isfinite(s.rs20) and s.rs20 > 0:
        score += 20
        pos.append(f"相对沪深300 {_pct(s.rs20)}，跑赢")
    elif math.isfinite(s.rs20):
        neg.append(f"相对沪深300 {_pct(s.rs20)}，跑输")

    vr = s.vol_ratio
    if 1.0 <= vr <= 2.0:
        score += 20
        pos.append(f"量比 {_f(vr)}，资金温和流入")
    elif 0.7 <= vr < 1.0:
        score += 12
    elif 2.0 < vr <= 3.0:
        score += 10
        neg.append(f"量比 {_f(vr)}，情绪偏热")
    elif vr > 3.0:
        score += 5
        neg.append(f"量比 {_f(vr)}，情绪过热")
    else:
        score += 5

    if 1 <= s.turnover <= 5:
        score += 10
        pos.append(f"换手率 {_f(s.turnover)}%，流动性正常")
    elif s.turnover > 8:
        neg.append(f"换手率 {_f(s.turnover)}%，交易过热")

    data = {
        "ret5": s.ret5, "ret20": s.ret20, "rs20": s.rs20,
        "vol_ratio": s.vol_ratio, "turnover": s.turnover,
        "news_score": 0, "news": [],
    }
    if news_items:
        ns = news_score(news_items)
        score += ns
        data["news_score"] = ns
        data["news"] = summarize(news_items, 3)
        for it in news_items[:3]:
            if it.score > 0:
                pos.append(f"公告：{it.title}")
            elif it.score < 0:
                neg.append(f"公告：{it.title}")

    return AgentReport(
        "情绪/资金", _clip(score), 0.15, pos[:4], neg[:4], data,
    )


def risk_analyst(s: Snapshot, p: Profile) -> AgentReport:
    """Higher score = safer (less risk)."""
    score = 0.0
    pos: list[str] = []
    neg: list[str] = []

    a = s.atr_pct
    if a < 0.015:
        score += 30
        pos.append(f"ATR {_f(a * 100, 1)}%，波动低")
    elif a < 0.025:
        score += 25
        pos.append(f"ATR {_f(a * 100, 1)}%，波动可控")
    elif a < 0.035:
        score += 18
        pos.append(f"ATR {_f(a * 100, 1)}%，波动中等")
    elif a < 0.05:
        score += 10
        neg.append(f"ATR {_f(a * 100, 1)}%，波动偏高")
    else:
        neg.append(f"ATR {_f(a * 100, 1)}%，高波动")

    v = s.vol20
    if math.isfinite(v):
        if v < 0.18:
            score += 25
            pos.append(f"20 日年化波动 {_f(v * 100, 1)}%，低波")
        elif v < 0.25:
            score += 20
        elif v < 0.35:
            score += 12
        elif v < 0.45:
            score += 5
            neg.append(f"年化波动 {_f(v * 100, 1)}%，偏高")
        else:
            neg.append(f"年化波动 {_f(v * 100, 1)}%，很高")

    dd = s.dd60
    if dd > -0.03:
        score += 25
        pos.append(f"60 日回撤 {_pct(dd)}，接近高点")
    elif dd > -0.08:
        score += 20
        pos.append(f"60 日回撤 {_pct(dd)}，正常回撤")
    elif dd > -0.15:
        score += 12
    elif dd > -0.25:
        score += 5
        neg.append(f"60 日回撤 {_pct(dd)}，跌幅较大")
    else:
        neg.append(f"60 日回撤 {_pct(dd)}，深度回撤")

    score += (5 - p.risk) / 5 * 20
    if p.risk >= 4:
        neg.append(f"人工风险评分 {p.risk:.1f}/5，尾部风险高")
    elif p.risk <= 2.5:
        pos.append(f"人工风险评分 {p.risk:.1f}/5，风险低")

    return AgentReport(
        "风险", _clip(score), 0.15, pos[:4], neg[:4],
        {"atr_pct": a, "vol20": v, "dd60": dd, "risk_score": p.risk},
    )


def thesis_score(p: Profile) -> float:
    return _clip((p.moat + p.valuation + p.dividend + (5 - p.risk)) / 20 * 100)


# --------------------------------------------------------------------------
# Debate
# --------------------------------------------------------------------------
class Debate:
    def __init__(self) -> None:
        self.bull_args: list[Argument] = []
        self.bear_args: list[Argument] = []
        self.transcript: list[Speech] = []
        self.verdict: DebateVerdict | None = None

    def build(self, result: ResearchResult, rounds: int = 2, llm=None) -> None:
        p = result.profile
        # Opening: each analyst's strongest evidence becomes an argument.
        for key, rep in result.reports.items():
            for text in rep.positives[:2]:
                self.bull_args.append(Argument("bull", key, text, rep.weight))
            for text in rep.negatives[:2]:
                self.bear_args.append(Argument("bear", key, text, rep.weight))
        # Thesis-level arguments
        for text in p.bull:
            self.bull_args.append(Argument("bull", "逻辑", text, 0.10))
        for text in p.bear:
            self.bear_args.append(Argument("bear", "风险", text, 0.10))
        if result.memo is not None:
            for text in result.memo.catalysts[:2]:
                self.bull_args.append(Argument("bull", "研究", text, 0.10))
            for text in result.memo.risks[:2]:
                self.bear_args.append(Argument("bear", "研究", text, 0.10))

        # Always give both sides a voice.  A code that is not in the research
        # universe has a neutral profile and may otherwise produce a one-sided
        # "debate" with no bear argument at all.
        if not self.bull_args:
            self.bull_args.append(Argument(
                "bull", "研究", "缺少正面研究证据，按中性画像处理", 0.05))
        if not self.bear_args:
            self.bear_args.append(Argument(
                "bear", "研究", "缺少个股深度研究，基本面评分中性；仅凭技术面不足以重仓", 0.05))

        # Data-driven extra arguments: a strong stock can otherwise end up with
        # only the generic "no research" bear point.
        s, prof, pr = result.snapshot, result.profile, result.proposal
        if s.close > s.ma20 * 1.05:
            self._add("bear", "技术", f"现价高于 MA20 {((s.close / s.ma20 - 1) * 100):.1f}%，追高风险")
        if s.rsi14 > 70:
            self._add("bear", "技术", f"RSI14 {s.rsi14:.1f} 超买，短期回调风险")
        if s.atr_pct > 0.03:
            self._add("bear", "风险", f"ATR {s.atr_pct * 100:.1f}%，波动偏高，仓位需控制")
        if s.pe and s.pe > 30:
            self._add("bear", "估值", f"PE {s.pe:.1f} 偏高，估值消化压力")
        if s.dd60 < -0.10:
            self._add("bear", "风险", f"60 日回撤 {s.dd60 * 100:.1f}%，趋势尚未修复")
        if prof.source != "universe":
            self._add("bear", "研究", "缺少个股深度研究，无法验证护城河/盈利持续性")
            self._add("bear", "证据", "多头证据主要来自技术面/估值，缺少盈利或催化验证")
            dist_stop = (s.close - pr.stop) / s.close if s.close else 0
            dist_tp = (pr.tp1 - s.close) / s.close if s.close else 0
            self._add("bear", "交易",
                      f"现价距止损 {dist_stop * 100:.1f}%、距止盈1 {dist_tp * 100:.1f}%，"
                      f"盈亏比 {pr.rr:.1f}；跌破 MA20 {s.ma20:.2f} 则结论失效")

        if s.close > s.ma20:
            self._add("bull", "技术", f"站上 MA20 {s.ma20:.2f}")
        if s.close > s.ma60:
            self._add("bull", "技术", f"站上 MA60 {s.ma60:.2f}")
        if s.rs20 > 0:
            self._add("bull", "相对强弱", f"20 日相对沪深300 {s.rs20 * 100:+.1f}%")
        if 0 < s.pe <= 15:
            self._add("bull", "估值", f"PE {s.pe:.1f} 偏低")
        if prof.dividend >= 4:
            self._add("bull", "股息", f"股息评分 {prof.dividend:.1f}/5")

        def say(side: str, r: int, rule_text: str) -> Speech:
            text = None
            if llm is not None and getattr(llm, "enabled", False):
                text = llm.debate(result, side, r)
            if text:
                return Speech(r, side, text, source="llm")
            return Speech(r, side, rule_text, source="rule")

        # Round 1: opening statements (LLM rewrites if enabled, never changes the decision)
        self.transcript.append(say("bull", 1, self._opening("bull")))
        self.transcript.append(say("bear", 1, self._opening("bear")))

        # Round 2..N: rebuttals; each round targets the opponent's next-strongest point.
        for r in range(2, max(2, rounds) + 1):
            self.transcript.append(say("bull", r, self._rebuttal("bull", r)))
            self.transcript.append(say("bear", r, self._rebuttal("bear", r)))
        self.verdict = self._verdict(result)

    def _verdict(self, result: ResearchResult) -> DebateVerdict:
        bull = sorted(self.bull_args, key=lambda a: a.weight, reverse=True)
        bear = sorted(self.bear_args, key=lambda a: a.weight, reverse=True)
        bw = sum(a.weight for a in bull)
        bew = sum(a.weight for a in bear)
        if bw > bew * 1.15:
            winner, label = "bull", "多头略占优"
        elif bew > bw * 1.15:
            winner, label = "bear", "空头略占优"
        else:
            winner, label = "draw", "多空打平"
        total = max(1e-9, bw + bew)
        confidence = min(1.0, abs(bw - bew) / total)
        strongest_bull = f"{bull[0].text}（{bull[0].topic}）" if bull else "无"
        strongest_bear = f"{bear[0].text}（{bear[0].topic}）" if bear else "无"
        summary = (
            f"按论据权重：多头 {len(bull)} 条/{bw:.2f}，空头 {len(bear)} 条/{bew:.2f}，"
            f"{label}。最强多头：{strongest_bull}；最强空头：{strongest_bear}。"
        )
        impact = (
            f"辩论只提供论据，不直接改分数；最终综合 {result.composite:.1f}，"
            f"结论 {result.stance}，仓位 {result.proposal.position_wan:.1f} 万。"
        )
        if result.stance == "HOLD" and winner == "bull":
            impact += " 多头论据占优，但分数/风控未过门槛，所以今天不买。"
        elif result.stance in ("BUY", "BUY_HALF") and winner == "bear":
            impact += " 空头论据占优，但规则分仍支持，最终以风控/PM 仓位为准。"
        return DebateVerdict(
            winner=winner, winner_label=label, confidence=round(confidence, 2),
            strongest_bull=strongest_bull, strongest_bear=strongest_bear,
            summary=summary, impact=impact,
        )

    def _add(self, side: str, topic: str, text: str, weight: float = 0.06) -> None:
        args = self.bull_args if side == "bull" else self.bear_args
        if not any(a.text == text for a in args):
            args.append(Argument(side, topic, text, weight))

    def _opening(self, side: str) -> str:
        args = self.bull_args if side == "bull" else self.bear_args
        if not args:
            return "没有足够证据形成观点。"
        args = sorted(args, key=lambda a: a.weight, reverse=True)[:4]
        head = "多头观点：" if side == "bull" else "空头观点："
        return head + "；".join(f"{a.text}（{a.topic}）" for a in args)

    def _rebuttal(self, side: str, round_no: int = 2) -> str:
        idx = max(0, round_no - 2)
        if side == "bull":
            opp = sorted(self.bear_args, key=lambda a: a.weight, reverse=True)
            own = sorted(self.bull_args, key=lambda a: a.weight, reverse=True)
            if not opp:
                return "空头没有有力证据，维持多头判断。"
            top = opp[min(idx, len(opp) - 1)]
            anchor = own[min(idx, len(own) - 1)].text if own else "N/A"
            return (
                f"空头第{round_no}轮最强的一点是“{top.text}”（{top.topic}）。"
                f"多头的应对是“{anchor}”：短期风险存在，但中期逻辑未被破坏，"
                "因此不改变方向，只调整仓位和买点。"
            )
        opp = sorted(self.bull_args, key=lambda a: a.weight, reverse=True)
        own = sorted(self.bear_args, key=lambda a: a.weight, reverse=True)
        if not opp:
            return "多头没有有力证据，维持空头判断。"
        top = opp[min(idx, len(opp) - 1)]
        anchor = own[min(idx, len(own) - 1)].text if own else "N/A"
        return (
            f"多头第{round_no}轮最强的一点是“{top.text}”（{top.topic}）。"
            f"空头的应对是“{anchor}”：这说明多头证据可能已被价格反映，"
            "继续追高的性价比不高。"
        )

    @property
    def bull_count(self) -> int:
        return len(self.bull_args)

    @property
    def bear_count(self) -> int:
        return len(self.bear_args)


# --------------------------------------------------------------------------
# Trader / Risk
# --------------------------------------------------------------------------
class Trader:
    def __init__(self, risk: RiskConfig) -> None:
        self.risk = risk

    def _position(self, atr_pct: float) -> float:
        for threshold, wan in sorted(self.risk.atr_rules, key=lambda x: -float(x[0])):
            if atr_pct > float(threshold):
                return min(float(wan), self.risk.max_position_wan)
        return self.risk.max_position_wan

    def propose(self, s: Snapshot, stance: str) -> Proposal:
        if stance == "AVOID":
            position = 0.0
        else:
            position = self._position(s.atr_pct)
        if stance == "BUY_HALF":
            position = min(position, self.risk.max_position_wan / 2)

        if stance in ("BUY", "BUY_HALF"):
            anchor = min(s.close, max(s.ma10, s.close - 1.0 * s.atr14))
            entry_low = anchor - 0.2 * s.atr14
            entry_high = s.close + 0.3 * s.atr14
        elif stance == "HOLD":
            entry_low = max(s.ma20, s.close - 1.5 * s.atr14)
            entry_high = s.close - 0.3 * s.atr14
        else:  # AVOID: only a deep pullback is interesting
            entry_low = s.close - 2.0 * s.atr14
            entry_high = s.close - 1.0 * s.atr14
        if entry_low > entry_high:
            entry_low, entry_high = entry_high, entry_low

        stop = max(entry_low * 0.92, entry_low - 2.0 * s.atr14)
        if stop >= entry_low:
            stop = entry_low * 0.92
        mid = (entry_low + entry_high) / 2
        tp1 = max(s.high20, mid * 1.08)
        tp2 = max(s.high60, mid * 1.15)
        stop_pct = (mid - stop) / mid if mid else float("nan")
        rr = (tp1 - mid) / (mid - stop) if mid > stop else float("nan")

        notes = []
        if stance == "AVOID":
            notes.append("研究结论偏空，建议 0 仓位或只观察")
        if s.atr_pct > self.risk.high_atr:
            notes.append(f"高波动，仓位已压到 {self.risk.high_atr_max_wan:.1f} 万以内")
        if stop_pct > self.risk.max_stop_pct:
            notes.append(f"止损距离超过 {self.risk.max_stop_pct:.0%}，建议缩小仓位或等更近的买点")

        return Proposal(
            stance=stance, position_wan=position,
            entry_low=entry_low, entry_high=entry_high,
            stop=stop, stop_pct=stop_pct, tp1=tp1, tp2=tp2, rr=rr,
            notes=notes,
        )


class RiskManager:
    def __init__(self, risk: RiskConfig) -> None:
        self.risk = risk

    def check(self, s: Snapshot, p: Proposal) -> list[str]:
        flags: list[str] = []
        if p.position_wan > self.risk.max_position_wan:
            flags.append(f"仓位超过单只 {self.risk.max_position_wan:.1f} 万上限")
        if p.stop_pct > self.risk.max_stop_pct:
            flags.append(f"止损距离超过 {self.risk.max_stop_pct:.0%}，风险收益不划算")
        if s.atr_pct > self.risk.high_atr and p.position_wan > self.risk.high_atr_max_wan:
            flags.append(f"ATR > {self.risk.high_atr:.0%}，仓位应压到 {self.risk.high_atr_max_wan:.1f} 万以内")
        if s.trend == "bear" and p.stance in ("BUY", "BUY_HALF"):
            flags.append("趋势空头但给出买入结论，需人工复核")
        return flags


@dataclass
class RiskVote:
    role: str
    stance: str          # approve | adjust | veto
    max_position_wan: float
    stop_pct: float
    reasons: list[str] = field(default_factory=list)


@dataclass
class RiskDecision:
    votes: list[RiskVote]
    final_position_wan: float
    final_stance: str
    pm_note: str


class RiskCommittee:
    """Aggressive / Neutral / Conservative risk officers, then PM arbitration."""

    def __init__(self, risk: RiskConfig) -> None:
        self.risk = risk

    def review(self, s: Snapshot, proposal: Proposal, composite: float,
               flags: list[str], research_stance: str) -> RiskDecision:
        base = max(0.0, float(proposal.position_wan))
        if research_stance == "AVOID" or base <= 0:
            votes = [
                RiskVote(role, "veto", 0.0, 0.0, ["研究结论偏空/无仓位"])
                for role in ("激进", "中性", "保守")
            ]
            return RiskDecision(votes, 0.0, "AVOID", "研究结论偏空，组合经理维持 0 仓位。")

        ag_max = min(self.risk.max_position_wan, base * 1.2)
        ag = RiskVote(
            "激进", "approve" if composite >= 55 else "adjust", ag_max,
            min(proposal.stop_pct, 0.12),
            ["追求弹性，可接受更高波动", f"综合分 {composite:.1f}"],
        )

        nm_max = base
        nm_stance = "approve" if (composite >= 62 and not flags) else "adjust"
        nm = RiskVote(
            "中性", nm_stance, nm_max, min(proposal.stop_pct, 0.08),
            (["分数与仓位匹配"] if nm_stance == "approve" else
             ["有风控提示，仓位打折"] + flags[:2]),
        )

        cs_max = base * (0.75 if (composite >= 70 and not flags) else 0.5)
        trend_bear = any("趋势空头" in f for f in flags)
        if composite >= 70 and not flags:
            cs_stance = "approve"
        elif composite < 55 or trend_bear:
            cs_stance = "veto"
        else:
            cs_stance = "adjust"
        cs = RiskVote(
            "保守", cs_stance, cs_max, min(proposal.stop_pct, 0.06),
            (["高分红/低波动才批准"] if cs_stance == "approve" else
             ["安全边际不足或趋势走弱"]),
        )

        votes = [ag, nm, cs]
        if cs_stance == "veto":
            final = 0.0
        else:
            final = min(ag_max, nm_max, cs_max)
        final = round(max(0.0, final), 1)

        final_stance = research_stance
        if final <= 0:
            final_stance = "HOLD"

        pm_note = (
            f"激进 {ag.stance}（≤{ag.max_position_wan:.1f}万）、"
            f"中性 {nm.stance}（≤{nm.max_position_wan:.1f}万）、"
            f"保守 {cs.stance}（≤{cs.max_position_wan:.1f}万）；"
            f"PM 取最小可用仓位 {final:.1f} 万，结论 {final_stance}。"
        )
        return RiskDecision(votes, final, final_stance, pm_note)


# --------------------------------------------------------------------------
# Pipeline
# --------------------------------------------------------------------------
class ResearchPipeline:
    def __init__(self, config: AppConfig) -> None:
        self.config = config
        self.trader = Trader(config.risk)
        self.risk = RiskManager(config.risk)
        self.committee = RiskCommittee(config.risk)

    def run(self, s: Snapshot, p: Profile, target_wan: float = 0.0,
            news_items: list[NewsItem] | None = None,
            fundamentals=None, llm=None) -> ResearchResult:
        reps = {
            "技术面": technical_analyst(s),
            "基本面": fundamental_analyst(s, p),
            "情绪/资金": sentiment_analyst(s, news_items),
            "风险": risk_analyst(s, p),
        }
        th = thesis_score(p)
        weights = self.config.scoring.weights
        raw = sum(reps[k].score * w for k, w in weights.items()) + th * self.config.scoring.thesis_weight

        # Over-extension / weakness penalty
        penalty = 0.0
        if s.close > s.ma20 * 1.05:
            penalty -= 4
        if s.rsi14 > 70:
            penalty -= 4
        if s.close < s.ma20 * 0.95:
            penalty -= 2
        # Portfolio-fit penalty: candidates sharing tags with current holdings are
        # less useful to THIS book.  The portfolio comes from config, not code.
        overlap_penalty = 0.0
        # Only penalize *new candidates* for overlapping with current holdings.
        # A stock already held is not a diversification problem with itself.
        if self.config.portfolio.holdings.get(p.symbol, 0.0) <= 0:
            for sym, wan in self.config.portfolio.holdings.items():
                if wan <= 0 or sym == p.symbol:
                    continue
                other = self.config.universe.get(sym)
                if other and set(p.tags) & set(other.tags):
                    overlap_penalty -= 4
            overlap_penalty = max(-8.0, overlap_penalty)
        raw += penalty + overlap_penalty
        # Compress the raw 0-100 score toward 50 so "buy" is not the default.
        composite = max(0.0, min(100.0, 50 + (raw - 50) * self.config.scoring.compression))

        t = self.config.scoring.thresholds
        if composite >= t["BUY"]:
            stance = "BUY"
        elif composite >= t["BUY_HALF"]:
            stance = "BUY_HALF"
        elif composite >= t["HOLD"]:
            stance = "HOLD"
        else:
            stance = "AVOID"

        confidence = min(0.90, abs(composite - 50) / 40 + 0.10)
        proposal = self.trader.propose(s, stance)
        flags = self.risk.check(s, proposal)
        memo = build_memo(s, p, fundamentals, news_items, reps, llm)
        risk_decision = self.committee.review(s, proposal, composite, flags, stance)
        proposal.position_wan = risk_decision.final_position_wan
        proposal.stance = risk_decision.final_stance
        final_stance = risk_decision.final_stance
        if risk_decision.final_position_wan <= 0 and stance != "AVOID":
            flags = flags + ["保守风控否决/仓位归零"]

        top = sorted(reps.items(), key=lambda kv: kv[1].score, reverse=True)
        rationale = (
            f"技术 {reps['技术面'].score:.0f} / 基本面 {reps['基本面'].score:.0f} / "
            f"情绪 {reps['情绪/资金'].score:.0f} / 风险 {reps['风险'].score:.0f} / "
            f"逻辑 {th:.0f}，原始 {raw:.1f}，校准后 {composite:.1f}"
            f"（延展/走弱 {penalty:+.0f}，组合重叠 {overlap_penalty:+.0f}）。"
            f"最强项是{top[0][0]}（{top[0][1].score:.0f}），最弱项是{top[-1][0]}（{top[-1][1].score:.0f}）。"
            f" {risk_decision.pm_note}"
        )

        return ResearchResult(
            snapshot=s, profile=p, reports=reps, thesis_score=th,
            composite=composite, raw_composite=raw, overlap_penalty=overlap_penalty,
            stance=final_stance, confidence=confidence,
            rationale=rationale, proposal=proposal, risk_flags=flags,
            target_wan=target_wan,
            news=[asdict(x) for x in (news_items or [])],
            memo=memo, research_stance=stance, risk_decision=risk_decision,
        )
