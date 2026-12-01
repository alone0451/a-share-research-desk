"""Research Agent: turns quote + financials + announcements into a memo.

This is the layer that was missing: a real, data-grounded research note per
stock.  It does NOT decide the trade; it gives the bull/bear researchers and
the risk committee evidence to argue over.

Rule-based by default.  If an LLM is enabled, the LLM may rewrite the summary
but the structured fields (valuation/growth/catalysts/risks) stay data-derived.
"""
from __future__ import annotations

from dataclasses import asdict, dataclass, field

from .indicators import Snapshot
from .profiles import Profile

FINANCIAL_ORG_TYPES = ("银行", "保险", "证券", "多元金融", "信托")


def _n(x, nd: int = 1, suffix: str = "") -> str:
    if x is None or (isinstance(x, float) and x != x):
        return "—"
    return f"{x:.{nd}f}{suffix}"


def _pct(x, nd: int = 1) -> str:
    if x is None or (isinstance(x, float) and x != x):
        return "—"
    return f"{x:+.{nd}f}%"


@dataclass
class ResearchMemo:
    summary: str
    valuation: str
    growth: str
    moat: str
    catalysts: list[str] = field(default_factory=list)
    risks: list[str] = field(default_factory=list)
    evidence: list[str] = field(default_factory=list)
    data_quality: str = ""
    source: str = "rule"   # "rule" | "llm"

    def to_dict(self) -> dict:
        return asdict(self)


def _dedupe(items: list[str]) -> list[str]:
    out = []
    for x in items:
        x = x.strip()
        if x and x not in out:
            out.append(x)
    return out


def build_memo(
    s: Snapshot,
    p: Profile,
    fund=None,
    news=None,
    reports: dict | None = None,
    llm=None,
) -> ResearchMemo:
    news = news or []
    reports = reports or {}

    pe, pb = s.pe, s.pb
    valuation = f"PE {_n(pe)}，PB {_n(pb, 2)}"
    if fund is not None and fund.roe is not None:
        valuation += f"，ROE {_n(fund.roe)}%"
    if pe is not None and pe == pe:
        if 0 < pe <= 15:
            valuation += "；估值偏低"
        elif pe <= 30:
            valuation += "；估值中性"
        elif pe > 30:
            valuation += "；估值偏高"
    if fund is not None and fund.debt_ratio is not None:
        if any(k in (fund.org_type or "") for k in FINANCIAL_ORG_TYPES):
            valuation += f"；负债率 {_n(fund.debt_ratio)}%（金融行业，不直接与制造类比）"
        else:
            valuation += f"；负债率 {_n(fund.debt_ratio)}%"

    if fund is not None:
        growth = (
            f"{fund.report_type} 营收同比 {_pct(fund.revenue_growth)}，"
            f"归母净利同比 {_pct(fund.profit_growth)}（报告期 {fund.report_date}）"
        )
    else:
        growth = "未取得最新财报数据，增长无法验证"

    moat = f"人工护城河 {p.moat:.1f}/5，估值评分 {p.valuation:.1f}/5，股息评分 {p.dividend:.1f}/5"
    if fund is not None and fund.roe is not None:
        moat += f"；ROE {_n(fund.roe)}%"

    catalysts: list[str] = []
    risks: list[str] = []
    for item in news:
        if getattr(item, "score", 0) > 0:
            catalysts.append(f"公告：{item.title}")
        elif getattr(item, "score", 0) < 0:
            risks.append(f"公告：{item.title}")

    if fund is not None:
        if fund.revenue_growth is not None and fund.revenue_growth > 0:
            catalysts.append(f"营收同比 {_pct(fund.revenue_growth)}，增长为正")
        if fund.profit_growth is not None and fund.profit_growth > 0:
            catalysts.append(f"归母净利同比 {_pct(fund.profit_growth)}，利润增长")
        if fund.revenue_growth is not None and fund.revenue_growth < 0:
            risks.append(f"营收同比 {_pct(fund.revenue_growth)}，收入承压")
        if fund.profit_growth is not None and fund.profit_growth < 0:
            risks.append(f"归母净利同比 {_pct(fund.profit_growth)}，利润下滑")
    else:
        risks.append("没有最新财报，增长/盈利质量无法验证")

    if pe is not None and pe == pe:
        if 0 < pe <= 12:
            catalysts.append(f"PE {_n(pe)}，低估值区间")
        elif pe > 30:
            risks.append(f"PE {_n(pe)}，估值偏高")
    if pb is not None and pb == pb and pb > 4:
        risks.append(f"PB {_n(pb, 2)}，估值偏高")
    if p.dividend >= 4:
        catalysts.append(f"股息评分 {p.dividend:.1f}/5，现金流回报好")
    if p.valuation <= 2.5:
        risks.append(f"人工估值评分仅 {p.valuation:.1f}/5，安全边际不足")

    evidence = []
    if fund is not None:
        evidence.append(f"财报：{fund.report_type}（{fund.report_date}）")
    if news:
        evidence.append(f"公告：{len(news)} 条，最新「{news[0].title}」")
    evidence.append(
        f"行情：收盘 {_n(s.close, 2)}，MA20 {_n(s.ma20, 2)}，"
        f"RSI14 {_n(s.rsi14)}，ATR {_n(s.atr_pct * 100)}%"
    )
    data_quality = ("财报 + 公告 + 行情" if fund and news
                    else "财报 + 行情" if fund
                    else "公告 + 行情" if news
                    else "仅行情")

    catalysts = _dedupe(catalysts)[:4]
    risks = _dedupe(risks)[:4]
    if not risks:
        risks = ["财报与公告暂未暴露明显风险；需跟踪行业与公司事件"]
    summary = (
        f"估值：{valuation}。增长：{growth}。{moat}。"
        f"催化 {len(catalysts)} 条，风险 {len(risks)} 条。"
    )

    source = "rule"
    if llm is not None and getattr(llm, "enabled", False):
        text = llm.research_memo(s, p, fund, news, reports)
        if text:
            summary = text
            source = "llm"

    return ResearchMemo(
        summary=summary, valuation=valuation, growth=growth, moat=moat,
        catalysts=catalysts, risks=risks, evidence=evidence,
        data_quality=data_quality, source=source,
    )
