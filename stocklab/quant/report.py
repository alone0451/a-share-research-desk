from __future__ import annotations

import json
from pathlib import Path

from .engine import BacktestResult

ROOT = Path(__file__).resolve().parent.parent.parent


def _p(x) -> str:
    if x is None:
        return "—"
    return f"{x * 100:+.1f}%"


def _plain(m: dict) -> str:
    if not m:
        return "没有足够数据。"
    cagr = m.get("cagr", 0)
    excess = m.get("excess_cagr", 0)
    sharpe = m.get("sharpe", 0)
    mdd = m.get("max_drawdown", 0)
    if excess < 0 and sharpe < 0.5:
        return (f"这个策略过去年化 {cagr*100:+.1f}%，但跑输沪深300 {excess*100:+.1f}%；"
                f"夏普 {sharpe:.2f}、最大回撤 {mdd*100:+.1f}%，风险收益比不好。"
                "结论：当前版本不适合实盘，只能作为策略实验室。")
    if excess >= 0 and sharpe >= 0.8:
        return (f"这个策略过去年化 {cagr*100:+.1f}%，跑赢沪深300 {excess*100:+.1f}%；"
                f"夏普 {sharpe:.2f}、最大回撤 {mdd*100:+.1f}%。有初步正向证据，但仍需样本外和实盘小仓验证。")
    return (f"这个策略过去年化 {cagr*100:+.1f}%，超额 {excess*100:+.1f}%；"
            f"夏普 {sharpe:.2f}、最大回撤 {mdd*100:+.1f}%。证据不足，不能仅凭这段回测实盘。")


def _f(x, nd=2) -> str:
    if x is None:
        return "—"
    return f"{x:.{nd}f}"


def write_quant(result: BacktestResult, out_dir: str | Path | None = None) -> tuple[Path, Path]:
    out = Path(out_dir) if out_dir else ROOT / "reports"
    out.mkdir(parents=True, exist_ok=True)
    data = result.to_dict()
    json_path = out / "quant.json"
    json_path.write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8")

    m = result.metrics
    lines = [
        "# 量化回测（Phase 1：价格因子）",
        "",
        "## 参数",
        "",
        f"- 股票池：{len(result.universe)} 只（当前可交易股票，存在幸存者偏差）",
        f"- 持仓数：{result.params['top_n']}；调仓：每 {result.params['rebalance']} 个交易日；老仓缓冲 {result.params.get('buffer',0)} 名",
        f"- 成本：买入 {result.params['cost_buy']:.2%}，卖出 {result.params['cost_sell']:.2%}",
        f"- 约束：单票 ≤{result.params.get('max_weight',0):.0%}、行业 ≤{result.params.get('sector_max',0)} 只、20日成交额 ≥{result.params.get('min_adv',0)/1e8:.1f} 亿",
        f"- 择时：{'沪深300 > MA60 才持仓，否则空仓' if result.params['regime'] else '始终持仓'}",
        f"- 成交：收盘出信号，次日开盘成交；非重叠调仓；财报按公告日（NOTICE_DATE）使用",
        "",
        "## 一句话结论",
        "",
        _plain(m),
        "",
        "## 全样本",
        "",
        "| 指标 | 策略 | 基准 |",
        "|---|---:|---:|",
        f"| 累计收益 | {_p(m.get('total_return'))} | — |",
        f"| 年化收益 | {_p(m.get('cagr'))} | {_p(m.get('benchmark_cagr'))} |",
        f"| 超额年化 | {_p(m.get('excess_cagr'))} | — |",
        f"| 年化波动 | {_p(m.get('vol'))} | {_p(m.get('benchmark_vol'))} |",
        f"| 夏普 | {_f(m.get('sharpe'))} | — |",
        f"| 最大回撤 | {_p(m.get('max_drawdown'))} | — |",
        f"| Calmar | {_f(m.get('calmar'))} | — |",
        f"| Alpha（年化） | {_p(m.get('alpha'))} | — |",
        f"| Beta | {_f(m.get('beta'))} | — |",
        f"| 月胜率 | {_p(m.get('win_rate_monthly'))} | — |",
        f"| 年化换手 | {_f(m.get('turnover_annual'), 2)}x | — |",
        "",
        "## 样本内 / 样本外（70/30）",
        "",
        "| 指标 | 样本内 | 样本外 |",
        "|---|---:|---:|",
        f"| 年化收益 | {_p(result.train.get('cagr'))} | {_p(result.test.get('cagr'))} |",
        f"| 超额年化 | {_p(result.train.get('excess_cagr'))} | {_p(result.test.get('excess_cagr'))} |",
        f"| 夏普 | {_f(result.train.get('sharpe'))} | {_f(result.test.get('sharpe'))} |",
        f"| 最大回撤 | {_p(result.train.get('max_drawdown'))} | {_p(result.test.get('max_drawdown'))} |",
        "",
        "## 滚动窗口（120 日，步长 60 日）",
        "",
        f"- 正超额窗口占比：{_p(result.rolling.get('positive_excess_ratio'))}；中位超额：{_p(result.rolling.get('median_excess'))}；窗口数：{result.rolling.get('n')}",
        "",
        "## 因子 IC（仅评估，不参与信号）",
        "",
        f"- 均值 IC：{_f(result.ic.get('mean'), 3)}；ICIR：{_f(result.ic.get('icir'), 2)}；样本数：{result.ic.get('n')}",
        "",
        "## 最新持仓",
        "",
    ]
    if result.holdings:
        lines += ["| 代码 | 权重 | 市值(归一) |", "|---|---:|---:|"]
        for h in result.holdings:
            lines.append(f"| {h['symbol']} | {_p(h['weight'])} | {_f(h['value'], 3)} |")
    else:
        lines.append("空仓（择时未通过或没有满足条件的标的）。")
    lines += ["", "## 限制", ""]
    for x in result.limitations:
        lines.append(f"- {x}")
    md_path = out / "quant.md"
    md_path.write_text("\n".join(lines), encoding="utf-8")
    return md_path, json_path
