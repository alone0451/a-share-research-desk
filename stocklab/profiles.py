"""Stock research profile.

The profile is intentionally data-only: it is loaded from a JSON config so the
tool is not tied to any particular portfolio.  Scores are manual research
inputs (0-5), not live fundamentals.
"""
from __future__ import annotations

from dataclasses import dataclass, field


@dataclass(frozen=True)
class Profile:
    symbol: str
    name: str
    sector: str
    role: str
    moat: float
    valuation: float
    dividend: float
    risk: float
    tags: tuple[str, ...] = field(default_factory=tuple)
    bull: tuple[str, ...] = field(default_factory=tuple)
    bear: tuple[str, ...] = field(default_factory=tuple)
    invalidation: str = ""
    source: str = "universe"   # "universe" | "neutral" (code-only fallback)

    @property
    def code(self) -> str:
        return self.symbol[2:]

    @classmethod
    def from_dict(cls, d: dict) -> "Profile":
        return cls(
            symbol=d["symbol"],
            name=d.get("name", d["symbol"]),
            sector=d.get("sector", "未分类"),
            role=d.get("role", ""),
            moat=float(d.get("moat", 3.0)),
            valuation=float(d.get("valuation", 3.0)),
            dividend=float(d.get("dividend", 3.0)),
            risk=float(d.get("risk", 3.0)),
            tags=tuple(d.get("tags", ())),
            bull=tuple(d.get("bull", ())),
            bear=tuple(d.get("bear", ())),
            invalidation=d.get("invalidation", ""),
            source=d.get("source", "universe"),
        )


# ---------------------------------------------------------------------------
# 画像模板：给“只输代码”的普通用户用，不需要写个股研究 JSON。
# 模板只影响基本面/逻辑/风险的初始评分与多空叙述；技术面、情绪、估值仍用实时数据。
# ---------------------------------------------------------------------------
PROFILE_TEMPLATES = {
    "neutral": {
        "label": "中性画像", "tags": (),
        "moat": 3.0, "valuation": 3.0, "dividend": 3.0, "risk": 3.0,
        "bull": ("技术面/估值未发现明显硬伤",),
        "bear": ("缺少个股深度研究，基本面评分中性；仅凭技术面不足以重仓",),
        "invalidation": "跌破止损，或技术面/基本面逻辑不再成立",
    },
    "dividend": {
        "label": "红利画像", "tags": ("红利",),
        "moat": 4.0, "valuation": 4.5, "dividend": 5.0, "risk": 2.5,
        "bull": ("高股息/现金流稳定", "防御属性，适合震荡市"),
        "bear": ("利率上行压制估值", "分红率下调或盈利下滑"),
        "invalidation": "分红率下调，或股息率失去吸引力",
    },
    "value": {
        "label": "价值画像", "tags": ("价值",),
        "moat": 4.0, "valuation": 4.5, "dividend": 3.5, "risk": 3.0,
        "bull": ("低估值/均值回归", "现金流稳定"),
        "bear": ("低估值陷阱", "行业需求持续走弱"),
        "invalidation": "估值修复逻辑破坏，或盈利连续下滑",
    },
    "growth": {
        "label": "成长画像", "tags": ("成长",),
        "moat": 4.0, "valuation": 2.5, "dividend": 1.0, "risk": 4.0,
        "bull": ("成长空间/行业景气", "收入或订单增速"),
        "bear": ("估值偏高", "增速不及预期"),
        "invalidation": "营收/利润增速连续两季下滑",
    },
    "cyclical": {
        "label": "周期画像", "tags": ("周期",),
        "moat": 3.5, "valuation": 4.0, "dividend": 3.0, "risk": 4.0,
        "bull": ("周期底部/供给收缩", "价格弹性"),
        "bear": ("需求下行", "商品价格下跌"),
        "invalidation": "商品价格/订单持续下滑",
    },
}


def make_template_profile(symbol: str, name: str, template: str = "neutral",
                          sector: str = "未分类") -> Profile:
    t = PROFILE_TEMPLATES.get(template, PROFILE_TEMPLATES["neutral"])
    return Profile(
        symbol=symbol,
        name=name,
        sector=sector,
        role=t["label"],
        moat=float(t["moat"]),
        valuation=float(t["valuation"]),
        dividend=float(t["dividend"]),
        risk=float(t["risk"]),
        tags=tuple(t["tags"]),
        bull=tuple(t["bull"]),
        bear=tuple(t["bear"]),
        invalidation=t["invalidation"],
        source="template",
    )
