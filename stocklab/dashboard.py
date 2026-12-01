"""Standalone HTML dashboard (no server, no CDN, no JS framework).

`python -m stocklab dashboard` writes reports/dashboard.html; open it in a
browser.  `python -m stocklab web` serves the reports directory locally.
"""
from __future__ import annotations

import html
from datetime import datetime
from pathlib import Path

import pandas as pd

from .agents import Debate, ResearchResult
from .indicators import Snapshot
from .report import STANCE_LABEL

CSS = """
:root{--navy:#1f3864;--ink:#1c2430;--muted:#6b7280;--line:#e5e7eb;--bg:#f6f7f9;
--green:#0f766e;--red:#b91c1c;--amber:#b45309;--card:#ffffff}
*{box-sizing:border-box}body{margin:0;background:var(--bg);color:var(--ink);
font-family:-apple-system,BlinkMacSystemFont,"PingFang SC","Microsoft YaHei",sans-serif}
.wrap{max-width:1240px;margin:0 auto;padding:28px 20px 60px}
h1{font-size:26px;margin:0 0 6px;color:var(--navy)}
.sub{color:var(--muted);font-size:13px;margin-bottom:22px}
.cards{display:grid;grid-template-columns:repeat(4,1fr);gap:12px;margin-bottom:22px}
.kpi{background:var(--card);border:1px solid var(--line);border-radius:12px;padding:14px 16px}
.kpi .k{font-size:12px;color:var(--muted)}.kpi .v{font-size:20px;font-weight:700;margin-top:6px}
table{width:100%;border-collapse:collapse;background:var(--card);border:1px solid var(--line);
border-radius:12px;overflow:hidden;font-size:13px}
th,td{padding:10px 10px;border-bottom:1px solid var(--line);text-align:left}
th{background:var(--navy);color:#fff;font-weight:600;font-size:12px}
tr:last-child td{border-bottom:none}tr:hover td{background:#fafafa}
.badge{display:inline-block;padding:2px 8px;border-radius:999px;font-size:12px;font-weight:600}
.buy{background:#dcfce7;color:#166534}.half{background:#fef3c7;color:#92400e}
.hold{background:#e5e7eb;color:#374151}.avoid{background:#fee2e2;color:#991b1b}
.grid{display:grid;grid-template-columns:repeat(2,1fr);gap:14px;margin-top:16px}
.card{background:var(--card);border:1px solid var(--line);border-radius:12px;padding:16px}
.card h3{margin:0 0 4px;font-size:16px}.meta{color:var(--muted);font-size:12px;margin-bottom:10px}
.row{display:flex;gap:18px;flex-wrap:wrap;font-size:13px;margin:6px 0}
.row b{color:var(--navy)}ul{margin:6px 0 0 18px;padding:0;font-size:13px;line-height:1.6}
.pos{color:var(--green)}.neg{color:var(--red)}
h2{font-size:18px;margin:26px 0 10px;color:var(--navy)}
.foot{color:var(--muted);font-size:12px;margin-top:26px;line-height:1.7}
.tag{font-size:11px;color:var(--muted);border:1px solid var(--line);border-radius:6px;padding:1px 5px}
.debate{margin-top:10px;border-top:1px dashed var(--line);padding-top:8px}
.debate summary,.memo summary,.risk summary{cursor:pointer;color:var(--navy);font-weight:600;font-size:13px}
.memo,.risk{margin-top:10px;border-top:1px dashed var(--line);padding-top:8px}
.memo p,.risk p{font-size:12.5px;line-height:1.6;white-space:pre-wrap;margin:6px 0}
.speech{margin:8px 0;padding:8px 10px;background:#f8fafc;border-radius:8px}
.speaker{font-size:12px;color:var(--muted);margin-bottom:4px}
.speech p{margin:0;font-size:12.5px;line-height:1.6;white-space:pre-wrap}
@media(max-width:900px){.cards{grid-template-columns:repeat(2,1fr)}.grid{grid-template-columns:1fr}}
.toolbar{display:flex;gap:10px;margin:10px 0}
.toolbar input,.toolbar select{padding:8px 10px;border:1px solid var(--line);border-radius:8px;background:#fff;font-size:13px}
"""


JS = """<script>
function filterView(){
  const q=document.getElementById('q').value.trim().toLowerCase();
  const st=document.getElementById('stance').value;
  document.querySelectorAll('[data-name]').forEach(el=>{
    const okQ=!q || (el.dataset.name+' '+el.dataset.code).toLowerCase().includes(q);
    const okS=!st || el.dataset.stance===st;
    el.style.display=(okQ&&okS)?'':'none';
  });
}
</script>"""


def _e(x) -> str:
    return html.escape(str(x))


def _f(x, nd=2) -> str:
    try:
        return f"{float(x):.{nd}f}"
    except Exception:  # noqa: BLE001
        return "N/A"


def _badge(stance: str) -> str:
    cls = {"BUY": "buy", "BUY_HALF": "half", "HOLD": "hold", "AVOID": "avoid"}.get(stance, "hold")
    return f'<span class="badge {cls}">{_e(STANCE_LABEL.get(stance, stance))}</span>'


def build_dashboard(
    results: list[ResearchResult],
    index: Snapshot | None,
    debates: dict[str, Debate],
    backtest: pd.DataFrame | None,
    out_path: str | Path,
    config_source: str = "default",
) -> Path:
    out = Path(out_path)
    out.parent.mkdir(parents=True, exist_ok=True)
    ranked = sorted(results, key=lambda r: r.composite, reverse=True)
    avg = sum(r.composite for r in ranked) / len(ranked) if ranked else 0
    top = ranked[0] if ranked else None
    high_bt = None
    if backtest is not None and not backtest.empty:
        row = backtest[backtest["bucket"].astype(str) == ">70"]
        if not row.empty:
            high_bt = row.iloc[0]["avg_fwd"]

    kpis = [
        ("标的数", f"{len(ranked)}"),
        ("平均综合分", f"{avg:.1f}"),
        ("最高分", f"{top.snapshot.name} {top.composite:.1f}" if top else "—"),
        (">70 分组 20日远期", str(high_bt) if high_bt else "—"),
    ]
    kpi_html = "".join(
        f'<div class="kpi"><div class="k">{_e(k)}</div><div class="v">{_e(v)}</div></div>'
        for k, v in kpis
    )

    rows_html = []
    for i, r in enumerate(ranked, 1):
        s, p = r.snapshot, r.proposal
        rows_html.append(
            f"<tr data-name='{_e(s.name)}' data-code='{_e(s.symbol)}' data-stance='{_e(r.stance)}'>"
            f"<td>{i}</td><td><b>{_e(s.name)}</b><br><span class='tag'>{_e(s.symbol)}</span></td>"
            f"<td>{_e(r.profile.sector)}</td><td>{r.composite:.1f}</td><td>{_badge(r.stance)}</td>"
            f"<td>{_f(s.close)}</td><td>{_f(p.entry_low)}–{_f(p.entry_high)}</td>"
            f"<td>{_f(p.stop)}</td><td>{_f(p.tp1)}</td><td>{_f(p.position_wan,1)}万</td></tr>"
        )

    cards_html = []
    for r in ranked:
        s, p = r.snapshot, r.proposal
        d = debates.get(s.symbol)
        if d:
            bull = [a.text for a in d.bull_args[:3]]
            bear = [a.text for a in d.bear_args[:3]]
        else:
            bull = r.reports["技术面"].positives[:2] + r.reports["基本面"].positives[:2]
            bear = r.reports["技术面"].negatives[:2] + r.reports["基本面"].negatives[:2]
        bull_html = "".join(f"<li class='pos'>{_e(x)}</li>" for x in bull[:3]) or "<li>—</li>"
        bear_html = "".join(f"<li class='neg'>{_e(x)}</li>" for x in bear[:3]) or "<li>—</li>"
        news_html = ""
        if r.news:
            news_html = "<div class='row'><b>公告</b></div><ul>" + "".join(
                f"<li>{_e(n.get('date',''))} {_e(n.get('title',''))}</li>" for n in r.news[:2]
            ) + "</ul>"
        memo_html = ""
        if r.memo:
            cats = "".join(f"<li class='pos'>{_e(x)}</li>" for x in r.memo.catalysts[:3])
            risks = "".join(f"<li class='neg'>{_e(x)}</li>" for x in r.memo.risks[:3])
            memo_html = (
                f"<details class='memo'><summary>研究简报（{_e(r.memo.data_quality)} · {'LLM' if r.memo.source == 'llm' else '规则'}）</summary>"
                f"<p>{_e(r.memo.summary)}</p>"
                f"<div class='row'><b>估值</b> {_e(r.memo.valuation)}</div>"
                f"<div class='row'><b>增长</b> {_e(r.memo.growth)}</div>"
                + (f"<div class='row'><b>催化</b></div><ul>{cats}</ul>" if cats else "")
                + (f"<div class='row'><b>风险</b></div><ul>{risks}</ul>" if risks else "")
                + "</details>"
            )
        risk_html = ""
        if r.risk_decision:
            votes = " ".join(
                f"<span class='tag'>{_e(v.role)} {_e(v.stance)} ≤{v.max_position_wan:.1f}万</span>"
                for v in r.risk_decision.votes
            )
            risk_html = (
                f"<details class='risk'><summary>风控投票与 PM 裁决</summary>"
                f"<div class='row'>{votes}</div>"
                f"<p>{_e(r.risk_decision.pm_note)}</p></details>"
            )
        debate_html = ""
        if d:
            speeches = "".join(
                f"<div class='speech'><div class='speaker'>"
                f"{'多头' if sp.side == 'bull' else '空头'} · 第{sp.round}轮 · "
                f"{'LLM' if getattr(sp, 'source', 'rule') == 'llm' else '规则'}</div>"
                f"<p>{_e(sp.text)}</p></div>"
                for sp in d.transcript
            )
            debate_html = (
                f"<details class='debate'><summary>多空辩论（{len(d.transcript)} 段）</summary>"
                f"{speeches}</details>"
            )
        cards_html.append(
            f"<div class='card' data-name='{_e(s.name)}' data-code='{_e(s.symbol)}' data-stance='{_e(r.stance)}'>"
            f"<h3>{_e(s.name)} {_badge(r.stance)}</h3>"
            f"<div class='meta'>{_e(s.symbol)} · {_e(r.profile.sector)}"
            + (" · 中性画像" if r.profile.source == "neutral" else "")
            + f" · 综合 {r.composite:.1f} · "
            f"信号强度 {r.confidence:.0%}</div>"
            + (f"<div class='row muted'>研究结论 {_e(r.research_stance)} → PM {_e(r.stance)}</div>"
               if r.research_stance and r.research_stance != r.stance else "")
            + f"<div class='row'><span><b>现价</b> {_f(s.close)}</span>"
            f"<span><b>买入区</b> {_f(p.entry_low)}–{_f(p.entry_high)}</span>"
            f"<span><b>止损</b> {_f(p.stop)}</span></div>"
            f"<div class='row'><span><b>止盈1</b> {_f(p.tp1)}</span>"
            f"<span><b>止盈2</b> {_f(p.tp2)}</span>"
            f"<span><b>工具仓位</b> {_f(p.position_wan,1)}万</span></div>"
            f"<div class='row'><b>多头</b></div><ul>{bull_html}</ul>"
            f"<div class='row'><b>空头</b></div><ul>{bear_html}</ul>{news_html}{memo_html}{risk_html}{debate_html}</div>"
        )

    bt_html = ""
    if backtest is not None and not backtest.empty:
        body = "".join(
            f"<tr><td>{_e(row['bucket'])}</td><td>{_e(row['n'])}</td>"
            f"<td>{_e(row['avg_fwd'])}</td><td>{_e(row['median_fwd'])}</td>"
            f"<td>{_e(row['win_rate'])}</td></tr>"
            for _, row in backtest.iterrows()
        )
        bt_html = (
            "<h2>技术分回测（防未来函数）</h2><table><thead><tr>"
            "<th>分数区间</th><th>样本数</th><th>未来20日均值</th><th>中位数</th><th>胜率</th>"
            f"</tr></thead><tbody>{body}</tbody></table>"
            "<p class='foot'>信号只用 t 日及以前数据；未来收益只用于评估。窗口重叠、universe 幸存者偏差需注意。</p>"
        )

    market = ""
    if index is not None:
        market = (
            f"<div class='sub'>市场：上证 {_f(index.close)}（{index.change_pct:+.2f}%）｜"
            f"20日 {index.ret20*100:+.1f}% ｜ 60日回撤 {index.dd60*100:+.1f}%</div>"
        )

    html_doc = f"""<!doctype html><html lang="zh-CN"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1">
<title>A 股多智能体研究仪表盘</title><style>{CSS}</style></head><body><div class="wrap">
<h1>A 股多智能体研究仪表盘</h1>
<div class="sub">生成 {datetime.now().strftime('%Y-%m-%d %H:%M')} ｜ 配置 {_e(config_source)} ｜ 研究底稿，不是交易指令</div>
{market}
<div class="cards">{kpi_html}</div>
<div class="toolbar">
<input id="q" placeholder="搜索名称/代码" oninput="filterView()">
<select id="stance" onchange="filterView()">
<option value="">全部结论</option><option value="BUY">买入/加仓</option>
<option value="BUY_HALF">半仓/等回踩</option><option value="HOLD">持有/观察</option>
<option value="AVOID">回避/减仓</option></select>
</div>
<h2>排名总表</h2>
<table><thead><tr><th>#</th><th>股票</th><th>行业</th><th>综合分</th><th>结论</th><th>现价</th>
<th>买入区</th><th>止损</th><th>止盈1</th><th>工具仓位</th></tr></thead>
<tbody>{''.join(rows_html)}</tbody></table>
<h2>决策卡</h2><div class="grid">{''.join(cards_html)}</div>
{bt_html}
<div class="foot">本页由 stocklab 本地生成，不连接券商、不下单。历史数据与规则不能保证未来收益；
A 股有涨跌停、停牌、跳空等约束，实盘前请复核数据、公告与合同条款。</div>
</div>
{JS}
</body></html>"""
    out.write_text(html_doc, encoding="utf-8")
    return out
