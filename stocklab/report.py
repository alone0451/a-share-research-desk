"""Markdown / JSON report builder."""
from __future__ import annotations

import json
from datetime import datetime
from pathlib import Path
from typing import Iterable

from .agents import ResearchResult, Debate
from .indicators import Snapshot


def _f(x: float, nd: int = 2) -> str:
    try:
        return f"{x:.{nd}f}"
    except Exception:  # noqa: BLE001
        return "N/A"


def _pct(x: float, nd: int = 1) -> str:
    try:
        return f"{x * 100:+.{nd}f}%"
    except Exception:  # noqa: BLE001
        return "N/A"


STANCE_LABEL = {
    "BUY": "买入/加仓",
    "BUY_HALF": "半仓/等回踩",
    "HOLD": "持有/观察",
    "AVOID": "回避/减仓",
}


def _dedupe(items, n: int = 4) -> list[str]:
    seen, out = set(), []
    for x in items:
        if x not in seen:
            seen.add(x)
            out.append(x)
        if len(out) >= n:
            break
    return out


def _card(pos: int, r: ResearchResult, debate: Debate | None) -> str:
    s = r.snapshot
    p = r.proposal
    lines = [
        f"### {pos}. {s.name}（{s.symbol}）— {STANCE_LABEL.get(r.stance, r.stance)} ｜ 综合 {r.composite:.1f}（原始 {r.raw_composite:.1f}）"
        + (f" ｜ 研究 {STANCE_LABEL.get(r.research_stance, r.research_stance)} → PM {STANCE_LABEL.get(r.stance, r.stance)}"
           if r.research_stance and r.research_stance != r.stance else ""),
        "",
        f"- **现价** {_f(s.close)} ｜ **角色** {r.profile.role} ｜ **行业** {r.profile.sector}",
        f"- **你的目标仓位** {'观察' if r.target_wan <= 0 else _f(r.target_wan, 1) + ' 万'} ｜ **工具建议** {_f(p.position_wan, 1)} 万 ｜ **信号强度** {r.confidence:.0%} ｜ **组合重叠扣分** {"0" if r.overlap_penalty == 0 else f"{r.overlap_penalty:+.0f}"}",
        f"- **买入区** {_f(p.entry_low)} – {_f(p.entry_high)} ｜ **止损** {_f(p.stop)}（{_pct(-p.stop_pct)}）",
        f"- **止盈1** {_f(p.tp1)} ｜ **止盈2** {_f(p.tp2)} ｜ **盈亏比** {_f(p.rr, 1)}",
        "",
        "**多头证据**",
    ]
    if debate is not None:
        bulls = [a.text for a in debate.bull_args[:4]]
        bears = [a.text for a in debate.bear_args[:4]]
    else:
        bulls = _dedupe(r.reports["技术面"].positives[:2]
                        + r.reports["基本面"].positives[:2] + list(r.profile.bull[:2]))
        bears = _dedupe(r.reports["技术面"].negatives[:2]
                        + r.reports["基本面"].negatives[:2] + list(r.profile.bear[:2]))
    for b in _dedupe(bulls):
        lines.append(f"- {b}")
    lines += ["", "**空头证据**"]
    for b in _dedupe(bears):
        lines.append(f"- {b}")
    lines += ["", f"**失效条件**：{r.profile.invalidation}"]
    if r.risk_flags:
        lines += ["", "**风控提示**"]
        for f in r.risk_flags:
            lines.append(f"- {f}")
    if r.memo:
        lines += ["", "**研究简报**", r.memo.summary,
                  f"- 数据质量：{r.memo.data_quality} ｜ 来源：{'LLM' if r.memo.source == 'llm' else '规则'}"]
        if r.memo.catalysts:
            lines.append("- 催化：" + "；".join(r.memo.catalysts))
        if r.memo.risks:
            lines.append("- 风险：" + "；".join(r.memo.risks))
    if r.risk_decision:
        lines += ["", "**风控投票**"]
        for v in r.risk_decision.votes:
            lines.append(f"- {v.role} {v.stance}（≤{v.max_position_wan:.1f}万）：{'；'.join(v.reasons)}")
        lines += [f"**PM 裁决**：{r.risk_decision.pm_note}"]
    if debate and debate.verdict:
        v = debate.verdict
        lines += ["", f"**辩论结论：{v.winner_label}（优势度 {v.confidence:.0%}）**",
                  v.summary, v.impact]
    if debate:
        lines += ["", "**多空辩论**"]
        for sp in debate.transcript:
            tag = "LLM" if getattr(sp, "source", "rule") == "llm" else "规则"
            side = "多头" if sp.side == "bull" else "空头"
            lines.append(f"- {side}（第{sp.round}轮/{tag}）：{sp.text}")
    lines.append("")
    return "\n".join(lines)


def build_markdown(
    results: Iterable[ResearchResult],
    index: Snapshot | None,
    debates: dict[str, Debate],
    out_path: str | Path,
    title: str = "A 股多智能体研究日报",
) -> Path:
    results = list(results)
    ranked = sorted(results, key=lambda r: r.composite, reverse=True)
    out = Path(out_path)
    out.parent.mkdir(parents=True, exist_ok=True)

    lines = [
        f"# {title}",
        "",
        f"> 生成时间：{datetime.now().strftime('%Y-%m-%d %H:%M')} ｜ 数据：腾讯/新浪行情 ｜ "
        "本报告是研究底稿，不是交易指令。",
        "",
    ]
    if index:
        lines += [
            "## 市场快照",
            "",
            f"- 上证指数：{_f(index.close)}（{_pct(index.change_pct / 100)}）｜ "
            f"20 日 {_pct(index.ret20)} ｜ 60 日回撤 {_pct(index.dd60)}",
            "",
        ]

    lines += [
        "## 排名总表",
        "",
        "| # | 股票 | 角色 | 综合分 | 结论 | 现价 | 买入区 | 止损 | 止盈1 | 止盈2 | 工具仓位 | 你的目标 |",
        "|---|---|---|---:|---|---:|---|---:|---:|---:|---:|---:|",
    ]
    for i, r in enumerate(ranked, 1):
        s, p = r.snapshot, r.proposal
        lines.append(
            f"| {i} | {s.name}（{s.code if hasattr(s,'code') else s.symbol[2:]}） | {r.profile.role} | "
            f"{r.composite:.1f} | {STANCE_LABEL.get(r.stance, r.stance)} | {_f(s.close)} | "
            f"{_f(p.entry_low)}–{_f(p.entry_high)} | {_f(p.stop)} | {_f(p.tp1)} | {_f(p.tp2)} | "
            f"{_f(p.position_wan,1)}万 | {'观察' if r.target_wan <= 0 else _f(r.target_wan,1)+'万'} |"
        )

    lines += ["", "## 决策卡（按综合分排序）", ""]
    for i, r in enumerate(ranked, 1):
        lines.append(_card(i, r, debates.get(r.snapshot.symbol)))

    lines += [
        "## 方法与边界",
        "",
        "1. **四层结构**：技术/基本面/情绪/风险四个分析师独立出证据 → 多空研究员各取证据辩论 → 交易员给买点/止损/止盈/仓位 → 风控检查仓位与止损距离。",
        "2. **分数不是预测**：综合分 = 技术 35% + 基本面 25% + 情绪 15% + 风险 15% + 逻辑 10%。基本面里的护城河/估值/股息是**人工研究评分**，不是实时财报模型。",
        "3. **技术指标**：MA5/10/20/60、RSI14、MACD、ATR14、布林带、20 日相对强弱、量比、换手率。",
        "4. **仓位规则**：单只不超过 6 万；ATR 越高仓位越小；止损距离不超过 8%–9%；高波动（ATR>5%）压到 3.5 万以内。",
        "5. **不执行交易**：本程序只输出研究结论和决策卡，不连接券商、不下单。",
        "6. **数据时点**：指标基于最近完整交易日，现价为实时/缓存报价；盘中最后一个 bar 未收盘时，两者可能差一天。",
        "",
        "> 风险提示：历史数据与规则不能保证未来收益；A 股有涨跌停、停牌、跳空等约束；实盘前请自行复核数据与公告。",
        "",
    ]

    out.write_text("\n".join(lines), encoding="utf-8")
    return out


def write_json(results: Iterable[ResearchResult], out_path: str | Path) -> Path:
    out = Path(out_path)
    out.parent.mkdir(parents=True, exist_ok=True)
    payload = {
        "generated_at": datetime.now().isoformat(timespec="seconds"),
        "results": [r.to_dict() for r in results],
    }
    out.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")
    return out
