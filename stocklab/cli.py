"""Command line interface.

The tool is portfolio-agnostic.  Pass `--config config/personal.example.json`
(or your own JSON) to inject a universe, capital and holdings.

Six local functions:
  research   -> analyze SYMBOL
  select     -> select
  debate     -> debate SYMBOL --rounds N
  indicators -> indicators SYMBOL
  backtest   -> backtest
  report     -> scan / run
"""
from __future__ import annotations

import argparse
import functools
import os
import tempfile
import webbrowser
import http.server
import json
import pandas as pd
import socketserver
import sys
import traceback
from pathlib import Path
from dataclasses import asdict, replace

from .agents import Debate, ResearchPipeline, ResearchResult
from .backtest import run_backtest, write_backtest_report
from .config import AppConfig, MemoryConfig, load_config
from .dashboard import build_dashboard
from .data import fetch_bars, fetch_index, fetch_quotes
from .indicators import snapshot
from .llm import LLMClient
from .quant.data import fetch_names, load_panel
from .quant.engine import run_backtest as run_quant_backtest, select_targets
from .quant.factors import compute_factors, cross_section
from .quant.paper import PaperAccount
from .quant.fundamentals import load_histories
from .quant.report import write_quant
from .quant.universe import load_snapshots, load_universe, normalize
from .screener import sector_hint
from .memory import MemoryStore
from .news import fetch_announcements
from .report import STANCE_LABEL, build_markdown, write_json


def _f(x, nd: int = 2) -> str:
    try:
        return f"{float(x):.{nd}f}"
    except Exception:  # noqa: BLE001
        return "N/A"


def _pct(x, nd: int = 1) -> str:
    try:
        return f"{float(x) * 100:+.{nd}f}%"
    except Exception:  # noqa: BLE001
        return "N/A"


def _build(
    symbols: list[str],
    config: AppConfig,
    no_cache: bool = False,
    offline: bool = False,
    rounds: int = 2,
    llm=None,
) -> tuple[list[ResearchResult], dict[str, Debate], object]:
    use_cache = not no_cache
    quotes = fetch_quotes(symbols + ["sh000001"], offline=offline)
    index_bars = fetch_index(use_cache=use_cache, offline=offline)
    index_snap = snapshot(index_bars, "sh000001", "上证指数", None, quotes.get("sh000001"))
    pipeline = ResearchPipeline(config)
    results: list[ResearchResult] = []
    debates: dict[str, Debate] = {}

    for sym in symbols:
        try:
            profile = config.universe[sym]
            bars = fetch_bars(sym, days=180, use_cache=use_cache, offline=offline)
            snap = snapshot(bars, sym, profile.name, index_bars, quotes.get(sym))
            target = config.portfolio.holdings.get(sym, 0.0)
            news_items = (
                fetch_announcements(sym, config.news.limit, use_cache=use_cache, offline=offline)
                if config.news.enabled else []
            )
            res = pipeline.run(snap, profile, target, news_items)
            deb = Debate()
            deb.build(res, rounds=rounds, llm=llm)
            results.append(res)
            debates[sym] = deb
        except Exception as exc:  # noqa: BLE001
            print(f"[warn] {sym} skipped: {exc}", file=sys.stderr)
    return results, debates, index_snap


def _print_table(results: list[ResearchResult]) -> None:
    print(
        f"{'#':>2}  {'代码':<8} {'名称':<8} {'综合':>5} {'结论':<10} "
        f"{'现价':>8} {'买入区':>17} {'止损':>8} {'止盈1':>8}"
    )
    print("-" * 96)
    for i, r in enumerate(sorted(results, key=lambda x: x.composite, reverse=True), 1):
        s, p = r.snapshot, r.proposal
        print(
            f"{i:>2}  {s.symbol[2:]:<8} {s.name:<8} {r.composite:>5.1f} "
            f"{STANCE_LABEL.get(r.stance, r.stance):<10} {s.close:>8.2f} "
            f"{p.entry_low:>7.2f}-{p.entry_high:<7.2f} {p.stop:>8.2f} {p.tp1:>8.2f}"
        )


def _print_card(r: ResearchResult, debate: Debate) -> None:
    s, p = r.snapshot, r.proposal
    print(f"\n=== {s.name}（{s.symbol}） {STANCE_LABEL.get(r.stance, r.stance)} | 综合 {r.composite:.1f} ===")
    print(f"现价 {s.close:.2f} | 角色 {r.profile.role} | 行业 {r.profile.sector}")
    print(f"你的目标 {r.target_wan:.1f} 万 | 工具建议 {p.position_wan:.1f} 万 | 信号强度 {r.confidence:.0%}")
    print(f"买入区 {p.entry_low:.2f}-{p.entry_high:.2f} | 止损 {p.stop:.2f} (-{p.stop_pct*100:.1f}%)")
    print(f"止盈1 {p.tp1:.2f} | 止盈2 {p.tp2:.2f} | 盈亏比 {p.rr:.1f}")
    print(f"评分：{r.rationale}")
    print(f"组合重叠扣分：{r.overlap_penalty:+.0f}")
    if r.memo:
        print(f"\n研究简报（{r.memo.data_quality}）：")
        print("  " + r.memo.summary)
        if r.memo.catalysts:
            print("  催化：" + "；".join(r.memo.catalysts))
        if r.memo.risks:
            print("  风险：" + "；".join(r.memo.risks))
    if r.risk_decision:
        print("\n风控投票：")
        for v in r.risk_decision.votes:
            print(f"  {v.role} {v.stance}（≤{v.max_position_wan:.1f}万）：{'；'.join(v.reasons)}")
        print("  PM 裁决：" + r.risk_decision.pm_note)
    if r.risk_flags:
        print("风控提示：" + "；".join(r.risk_flags))
    print("\n多头证据：")
    for x in ([a.text for a in debate.bull_args[:4]] or
              (r.reports["技术面"].positives[:2] + r.reports["基本面"].positives[:2] + list(r.profile.bull[:2]))):
        print("  + " + x)
    print("空头证据：")
    for x in ([a.text for a in debate.bear_args[:4]] or
              (r.reports["技术面"].negatives[:2] + r.reports["基本面"].negatives[:2] + list(r.profile.bear[:2]))):
        print("  - " + x)
    print(f"失效条件：{r.profile.invalidation}")
    if r.news:
        print("\n公告/新闻：")
        for n in r.news[:3]:
            flag = "正向" if n.get("score", 0) > 0 else ("负向" if n.get("score", 0) < 0 else "中性")
            print(f"  · {n.get('date','')} [{n.get('event','其他')}] {n.get('title','')}（{flag}）")
    if debate.verdict:
        print(f"\n辩论结论：{debate.verdict.winner_label}（优势度 {debate.verdict.confidence:.0%}）")
        print("  " + debate.verdict.summary)
        print("  " + debate.verdict.impact)
    print("\n辩论：")
    for sp in debate.transcript:
        side = "多头" if sp.side == "bull" else "空头"
        tag = "LLM" if getattr(sp, "source", "rule") == "llm" else "规则"
        print(f"  [{side} 第{sp.round}轮/{tag}] {sp.text}")


def _save_memory(results: list[ResearchResult], config: AppConfig) -> None:
    if not (config.memory.enabled and config.memory.auto_save):
        return
    try:
        store = MemoryStore(config.memory)
        for r in results:
            store.save(r, config.source)
    except Exception as exc:  # noqa: BLE001
        print(f"[warn] memory save failed: {exc}", file=sys.stderr)


def _review_memory(config: AppConfig, offline: bool = False) -> None:
    if not (config.memory.enabled and config.memory.auto_review):
        return
    try:
        store = MemoryStore(config.memory)
        rows = store.review_all(config.memory.horizon_days, offline)
        if rows:
            print(f"[memory] 自动复盘 {len(rows)} 条到期决策")
    except Exception as exc:  # noqa: BLE001
        print(f"[warn] memory review failed: {exc}", file=sys.stderr)


def _backtest(symbols: list[str], config: AppConfig, offline: bool = False):
    index_bars = fetch_index(days=config.backtest.history_days, use_cache=True, offline=offline)
    bars_by_symbol = {}
    for sym in symbols:
        try:
            bars_by_symbol[sym] = fetch_bars(
                sym, days=config.backtest.history_days, use_cache=True, offline=offline
            )
        except Exception as exc:  # noqa: BLE001
            print(f"[warn] {sym} skipped: {exc}", file=sys.stderr)
    return run_backtest(bars_by_symbol, index_bars, forward_days=config.backtest.forward_days)


# --------------------------------------------------------------------------
# Commands
# --------------------------------------------------------------------------
def _llm_for(args, config):
    cfg = config.llm
    want = getattr(args, "llm", None)
    if want is True:
        cfg = replace(cfg, enabled=True)
    elif want is False:
        cfg = replace(cfg, enabled=False)
    client = LLMClient(cfg)
    if want is True and not client.enabled:
        print(
            "[warn] --llm 已开启，但没有找到 Key；回退到规则辩论。\n"
            "  配置方式（三选一）：\n"
            f"  1) DSH 工具设置里设置 {cfg.api_key_env}，然后重开终端/会话\n"
            f"  2) export {cfg.api_key_env}=<your-api-key>\n"
            f"  3) cp config/llm.local.example.json config/llm.local.json 并填入 api_key\n"
            "  然后用 `python -m stocklab llm-test` 验证。",
            file=sys.stderr,
        )
    return client if client.enabled else None


def cmd_scan(args: argparse.Namespace) -> int:
    config = load_config(args.config)
    symbols = args.symbols or config.active_symbols
    results, debates, index_snap = _build(
        symbols, config, args.no_cache, args.offline, llm=_llm_for(args, config)
    )
    if not results:
        print("没有拿到任何数据。", file=sys.stderr)
        return 1
    _print_table(results)
    _save_memory(results, config)
    _review_memory(config, args.offline)
    out = build_markdown(results, index_snap, debates, args.out)
    js = write_json(results, args.json)
    print(f"\n报告：{out}\nJSON：{js}")
    return 0


def cmd_run(args: argparse.Namespace) -> int:
    config = load_config(args.config)
    symbols = config.active_symbols
    results, debates, index_snap = _build(
        symbols, config, args.no_cache, args.offline, llm=_llm_for(args, config)
    )
    if not results:
        print("没有拿到任何数据。", file=sys.stderr)
        return 1
    _print_table(results)
    _save_memory(results, config)
    _review_memory(config, args.offline)
    report = build_markdown(results, index_snap, debates, args.out)
    js = write_json(results, args.json)
    stats = _backtest(symbols, config, args.offline)
    bt = (
        write_backtest_report(stats, args.backtest_out, config.backtest.forward_days)
        if not stats.empty else None
    )
    print(f"\n报告：{report}\nJSON：{js}" + (f"\n回测：{bt}" if bt else "\n回测：数据不足"))
    return 0


def cmd_analyze(args: argparse.Namespace) -> int:
    config = load_config(args.config)
    results, debates, _ = _build(
        [args.symbol], config, args.no_cache, args.offline, llm=_llm_for(args, config)
    )
    if not results:
        return 1
    _print_card(results[0], debates[args.symbol])
    return 0


def cmd_debate(args: argparse.Namespace) -> int:
    config = load_config(args.config)
    results, debates, _ = _build(
        [args.symbol], config, args.no_cache, args.offline,
        rounds=args.rounds, llm=_llm_for(args, config),
    )
    if not results:
        return 1
    r = results[0]
    print(f"{r.snapshot.name} 多空辩论（综合 {r.composite:.1f}，结论 {STANCE_LABEL.get(r.stance)}）")
    for sp in debates[args.symbol].transcript:
        side = "多头" if sp.side == "bull" else "空头"
        tag = "LLM" if getattr(sp, "source", "rule") == "llm" else "规则"
        print(f"\n[{side} 第{sp.round}轮/{tag}]\n{sp.text}")
    return 0


def cmd_indicators(args: argparse.Namespace) -> int:
    config = load_config(args.config)
    results, _, _ = _build([args.symbol], config, args.no_cache, args.offline)
    if not results:
        return 1
    s = results[0].snapshot
    d = asdict(s)
    print(f"=== {d['name']}（{d['symbol']}） 数据日 {d['date']} ===")
    print(f"收盘 {_f(d['close'])} | 当日 {_pct(d['change_pct']/100)}")
    print(f"趋势 {d['trend']} | MA5 {_f(d['ma5'])} | MA10 {_f(d['ma10'])} | MA20 {_f(d['ma20'])} | MA60 {_f(d['ma60'])}")
    print(f"RSI14 {_f(d['rsi14'],1)} | MACD {_f(d['dif'],3)}/{_f(d['dea'],3)}/{_f(d['macd_hist'],3)} | "
          f"ATR14 {_f(d['atr14'])} ({_f(d['atr_pct']*100,1)}%)")
    print(f"20日高/低 {_f(d['high20'])}/{_f(d['low20'])} | 60日高/低 {_f(d['high60'])}/{_f(d['low60'])}")
    print(f"5日 {_pct(d['ret5'])} | 20日 {_pct(d['ret20'])} | 60日 {_pct(d['ret60'])} | 相对沪深300 {_pct(d['rs20'])}")
    print(f"量比 {_f(d['vol_ratio'])} | 换手 {_f(d['turnover'])}% | 20日年化波动 {_f(d['vol20']*100,1)}% | 60日回撤 {_pct(d['dd60'])}")
    print(f"PE {_f(d['pe'],1)} | PB {_f(d['pb'],2)} | 总市值 {_f(d['market_cap'],0)} 亿")
    print(f"布林上/下 {_f(d['boll_upper'])}/{_f(d['boll_lower'])} | %B {_f(d['pct_b'],2)}")
    if args.json:
        out = json.dumps(d, ensure_ascii=False, indent=2)
        if args.json == "-":
            print(out)
        else:
            open(args.json, "w", encoding="utf-8").write(out)
            print(f"JSON：{args.json}")
    return 0


def cmd_select(args: argparse.Namespace) -> int:
    config = load_config(args.config)
    symbols = args.symbols or config.active_symbols
    results, _, _ = _build(symbols, config, args.no_cache, args.offline)
    if not results:
        return 1
    ranked = sorted(results, key=lambda r: r.composite, reverse=True)
    picked: list[ResearchResult] = []
    seen_sector: set[str] = set()
    for r in ranked:
        if r.composite < args.min_score or r.stance == "AVOID":
            continue
        if args.one_per_industry and r.profile.sector in seen_sector:
            continue
        seen_sector.add(r.profile.sector)
        picked.append(r)
        if len(picked) >= args.top:
            break
    if not picked:
        print(f"没有满足 score >= {args.min_score} 的标的。")
        return 0
    print(f"选股清单（score >= {args.min_score}，最多 {args.top} 只）")
    _print_table(picked)
    lines = [
        "# 选股清单",
        "",
        f"> 条件：综合分 >= {args.min_score}，排除 AVOID，最多 {args.top} 只"
        + ("，每个行业最多 1 只" if args.one_per_industry else ""),
        "",
        "| # | 股票 | 行业 | 综合分 | 结论 | 现价 | 买入区 | 止损 | 止盈1 | 工具仓位 |",
        "|---|---|---|---:|---|---:|---|---:|---:|---:|",
    ]
    for i, r in enumerate(picked, 1):
        s, p = r.snapshot, r.proposal
        lines.append(
            f"| {i} | {s.name}（{s.symbol[2:]}） | {r.profile.sector} | {r.composite:.1f} | "
            f"{STANCE_LABEL.get(r.stance, r.stance)} | {_f(s.close)} | "
            f"{_f(p.entry_low)}–{_f(p.entry_high)} | {_f(p.stop)} | {_f(p.tp1)} | {_f(p.position_wan,1)}万 |"
        )
    lines += ["", "> 研究清单，不是买入指令；实盘前复核数据与公告。", ""]
    if args.out:
        open(args.out, "w", encoding="utf-8").write("\n".join(lines))
        print(f"\n清单：{args.out}")
    return 0


def cmd_news(args: argparse.Namespace) -> int:
    config = load_config(args.config)
    items = fetch_announcements(args.symbol, args.limit, use_cache=True, offline=args.offline)
    if not items:
        print("没有拿到公告（可能被限流，或本地没有缓存）。")
        return 0
    print(f"{args.symbol} 最近 {len(items)} 条公告：")
    for it in items:
        flag = "正向" if it.score > 0 else ("负向" if it.score < 0 else "中性")
        print(f"- {it.date} [{it.event}] {it.title}（{flag}）")
        if it.url:
            print(f"  {it.url}")
    return 0


def cmd_backtest(args: argparse.Namespace) -> int:
    config = load_config(args.config)
    symbols = args.symbols or config.active_symbols
    stats = _backtest(symbols, config, args.offline)
    if stats.empty:
        print("没有足够数据。", file=sys.stderr)
        return 1
    print(stats.to_string(index=False))
    out = write_backtest_report(stats, args.out, config.backtest.forward_days)
    print(f"\n回测报告：{out}")
    return 0


def cmd_dashboard(args: argparse.Namespace) -> int:
    config = load_config(args.config)
    results, debates, index_snap = _build(
        config.active_symbols, config, args.no_cache, args.offline,
        llm=_llm_for(args, config),
    )
    if not results:
        return 1
    _save_memory(results, config)
    _review_memory(config, args.offline)
    stats = _backtest(config.active_symbols, config, args.offline)
    out = build_dashboard(results, index_snap, debates, stats, args.out, config.source)
    print(f"仪表盘：{out}")
    if getattr(args, "open", False):
        webbrowser.open(out.resolve().as_uri())
    return 0


def cmd_memory(args: argparse.Namespace) -> int:
    config = load_config(args.config)
    store = MemoryStore(config.memory)
    if args.action == "list":
        rows = store.list(args.limit)
        if not rows:
            print("还没有决策记录。先跑 `run` 或 `scan`。")
            return 0
        print(f"{'日期':<12}{'代码':<8}{'名称':<10}{'分数':>5} {'结论':<10}{'价格':>8}{'20日':>8}{'基准':>8}{'Alpha':>8}{'命中':>4}  {'状态':<6}")
        for r in rows:
            fwd = f"{r['fwd_return']*100:+.1f}%" if r["fwd_return"] is not None else "—"
            bench = f"{r['benchmark_return']*100:+.1f}%" if r.get("benchmark_return") is not None else "—"
            alpha = f"{r['alpha']*100:+.1f}%" if r.get("alpha") is not None else "—"
            hit = "✓" if r["hit"] == 1 else ("✗" if r["hit"] == 0 else "—")
            status = "已复盘" if r["reviewed_at"] else "待复盘"
            print(f"{r['date']:<12}{r['symbol'][2:]:<8}{r['name']:<10}{r['composite']:>5.1f} "
                  f"{r['stance']:<10}{r['price']:>8.2f}{fwd:>8}{bench:>8}{alpha:>8}{hit:>4}  {status:<6}")
        return 0
    if args.action == "review":
        rows = store.review_all(config.memory.horizon_days, args.offline)
        if not rows:
            print("没有到期可复盘的决策（或行情缓存不足）。")
            return 0
        for r in rows:
            fwd = f"{r['fwd_return']*100:+.1f}%" if r["fwd_return"] is not None else "—"
            alpha = f"{r['alpha']*100:+.1f}%" if r.get("alpha") is not None else "—"
            hit = "✓" if r["hit"] == 1 else ("✗" if r["hit"] == 0 else "—")
            print(f"{r['date']} {r['name']} {r['stance']} 20日 {fwd} Alpha {alpha} 命中 {hit}")
            if r.get("reflection"):
                print(f"  反思：{r['reflection']}")
        return 0
    # stats
    stats = store.stats()
    if not stats:
        print(f"还没有已复盘的决策；未复盘 {store.pending_count()} 条"
              f"（含未到期，默认 {config.memory.horizon_days} 个交易日后可复盘）。")
        return 0
    print(f"{'结论':<10}{'样本':>5}{'平均20日':>10}{'命中率':>8}{'平均Alpha':>11}{'Alpha命中':>10}")
    for s in stats:
        avg = f"{s['avg_fwd']*100:+.1f}%" if s["avg_fwd"] is not None else "—"
        hr = f"{s['hit_rate']*100:.0f}%" if s["hit_rate"] is not None else "—"
        aa = f"{s['avg_alpha']*100:+.1f}%" if s.get("avg_alpha") is not None else "—"
        ahr = f"{s['alpha_hit_rate']*100:.0f}%" if s.get("alpha_hit_rate") is not None else "—"
        print(f"{s['stance']:<10}{s['n']:>5}{avg:>10}{hr:>8}{aa:>11}{ahr:>10}")
    return 0


def cmd_selftest(args: argparse.Namespace) -> int:
    config = load_config(args.config)
    checks = []

    def check(name, fn):
        try:
            fn()
            checks.append((name, True, ""))
        except Exception as exc:  # noqa: BLE001
            checks.append((name, False, str(exc)))

    state = {}

    def _data():
        state["bars"] = fetch_bars("sh600900", days=180, use_cache=True, offline=args.offline)
        state["index"] = fetch_index(use_cache=True, offline=args.offline)
        if state["bars"].empty:
            raise RuntimeError("empty bars")

    def _indicators():
        state["snap"] = snapshot(state["bars"], "sh600900", "长江电力", state["index"])
        if state["snap"].close <= 0 or state["snap"].ma20 <= 0:
            raise RuntimeError("bad snapshot")

    def _research():
        state["res"] = ResearchPipeline(config).run(
            state["snap"], config.universe["sh600900"], 0.0
        )
        if not (0 <= state["res"].composite <= 100):
            raise RuntimeError("composite out of range")

    def _debate():
        d = Debate(); d.build(state["res"], rounds=2)
        if len(d.transcript) != 4:
            raise RuntimeError("debate rounds")
        state["debate"] = d

    def _memory():
        with tempfile.TemporaryDirectory() as td:
            store = MemoryStore(MemoryConfig(db_path=os.path.join(td, "mem.db")))
            store.save(state["res"], "selftest")
            if not store.list():
                raise RuntimeError("memory empty")

    def _backtest():
        state["bt"] = run_backtest({"sh600900": state["bars"]}, state["index"], 20)
        if state["bt"].empty:
            raise RuntimeError("backtest empty")

    def _report():
        with tempfile.TemporaryDirectory() as td:
            md = build_markdown([state["res"]], state["snap"], {"sh600900": state["debate"]},
                                os.path.join(td, "r.md"))
            if not md.exists() or md.stat().st_size == 0:
                raise RuntimeError("report empty")

    def _dashboard():
        with tempfile.TemporaryDirectory() as td:
            html = build_dashboard([state["res"]], state["snap"], {"sh600900": state["debate"]},
                                   state["bt"], os.path.join(td, "d.html"))
            if not html.exists() or html.stat().st_size == 0:
                raise RuntimeError("dashboard empty")

    check("数据/缓存", _data)
    check("指标计算", _indicators)
    check("研究/评分", _research)
    check("多空辩论", _debate)
    check("决策记忆", _memory)
    check("回测", _backtest)
    check("报告", _report)
    check("仪表盘", _dashboard)

    print(f"{'项目':<12}{'结果':<6}备注")
    for name, ok, err in checks:
        print(f"{name:<12}{'PASS' if ok else 'FAIL':<6}{err}")
    return 0 if all(x[1] for x in checks) else 1


def cmd_llm_test(args: argparse.Namespace) -> int:
    config = load_config(args.config)
    client = LLMClient(replace(config.llm, enabled=True))
    print(f"provider={config.llm.provider}  model={config.llm.model}")
    print(f"base_url={config.llm.base_url}")
    print(f"api_key={'set' if client.key else 'missing'}  env={config.llm.api_key_env}  "
          f"file={config.llm.api_key_file}  max_calls={config.llm.max_calls}")
    if not client.enabled:
        print("LLM 未启用或没有 Key。配置方式：")
        print(f"  1) DSH 工具设置里设置 {config.llm.api_key_env}，然后重开终端/会话")
        print(f"  2) export {config.llm.api_key_env}=<your-api-key>")
        print("  3) cp config/llm.local.example.json config/llm.local.json 并填入 api_key")
        return 1
    ok, msg, dt = client.ping()
    print(f"{'PASS' if ok else 'FAIL'}  {dt:.1f}s  {msg[:300]}")
    return 0 if ok else 1


def cmd_web(args: argparse.Namespace) -> int:
    from .webapp import serve
    serve(args.port, args.config, getattr(args, "open", False))
    return 0


def cmd_quant(args: argparse.Namespace) -> int:
    codes = [normalize(c) for c in args.codes] if args.codes else load_universe(args.universe)
    codes = [c for c in codes if c]
    print(f"量化回测：{len(codes)} 只，{args.days} 天，持仓 {args.top}，调仓 {args.rebalance} 日")
    panel, bench = load_panel(codes, days=args.days, offline=args.offline)
    if len(panel) < 5:
        print("有效数据不足 5 只。", file=sys.stderr)
        return 1
    names = fetch_names(codes, offline=args.offline)
    fundamentals = {} if args.no_pit else load_histories(codes, offline=args.offline)
    sector_map = {}
    for s in codes:
        h = fundamentals.get(s)
        org = h.reports[0].org_type if (h and h.reports) else ""
        sector_map[s] = org if org and org != "通用" else sector_hint(names.get(s, s))
    snapshots = load_snapshots(args.history)
    print(f"PIT 财报：{len(fundamentals)} 只；历史快照：{len(snapshots)} 个")
    result = run_quant_backtest(
        panel, bench, top_n=args.top, rebalance=args.rebalance,
        cost_buy=args.cost_buy, cost_sell=args.cost_sell,
        start=args.start, regime=not args.no_regime,
        fundamentals=fundamentals, name_map=names, sector_map=sector_map,
        buffer=args.buffer, max_weight=args.max_weight, min_adv=args.min_adv,
        max_adv_pct=args.max_adv_pct, sector_max=args.sector_max,
        universe_snapshots=snapshots,
    )
    m = result.metrics
    print(f"区间：{result.equity['date'].iloc[0].date()} → {result.equity['date'].iloc[-1].date()}，{m.get('n_days')} 天")
    print(f"年化 {m.get('cagr',0)*100:+.1f}% | 基准 {m.get('benchmark_cagr',0)*100:+.1f}% | 超额 {m.get('excess_cagr',0)*100:+.1f}%")
    print(f"夏普 {m.get('sharpe',0):.2f} | 最大回撤 {m.get('max_drawdown',0)*100:+.1f}% | 年化换手 {m.get('turnover_annual',0):.1f}x")
    print(f"IC {result.ic.get('mean',0):+.3f} | ICIR {result.ic.get('icir',0):.2f} | 样本 {result.ic.get('n')}")
    print(f"样本内年化 {result.train.get('cagr',0)*100:+.1f}% | 样本外年化 {result.test.get('cagr',0)*100:+.1f}%")
    md, js = write_quant(result, args.out)
    print(f"报告：{md}")
    print(f"数据：{js}")
    return 0


def cmd_paper(args: argparse.Namespace) -> int:
    account = PaperAccount.load()
    if args.init is not None:
        account = PaperAccount(cash=float(args.init), initial_cash=float(args.init), path=account.path)
        account.save()
        print(f"模拟盘已初始化：{account.cash:,.0f} 元")
        return 0
    if not args.run:
        print(f"现金 {account.cash:,.2f} 元；持仓 {len(account.positions)} 只；最后日期 {account.last_date or '—'}")
        for s, sh in account.positions.items():
            print(f"  {s} {sh:.2f} 股")
        return 0
    codes = [normalize(c) for c in args.codes] if args.codes else load_universe()
    panel, bench = load_panel(codes, days=args.days, offline=args.offline)
    names = fetch_names(codes, offline=args.offline)
    fundamentals = load_histories(codes, offline=args.offline)
    sectors = {}
    for s in codes:
        h = fundamentals.get(s)
        org = h.reports[0].org_type if (h and h.reports) else ""
        sectors[s] = org if org and org != "通用" else sector_hint(names.get(s, s))
    latest = bench["date"].iloc[-1]
    b = bench.sort_values("date").reset_index(drop=True)
    ma60 = b["close"].rolling(60).mean().iloc[-1]
    regime_on = True if args.no_regime else (bool(b["close"].iloc[-1] > ma60) if not pd.isna(ma60) else True)
    rows = {}
    for s, df in panel.items():
        f = compute_factors(df, latest, fundamentals.get(s))
        if f:
            rows[s] = f
    cs = cross_section(rows)
    targets = (select_targets(cs, account.positions, args.top, 5, sectors, 2, None, names, 5e7)
               if regime_on else [])
    prices = {}
    for s in set(targets) | set(account.positions):
        df = panel.get(s)
        if df is None:
            continue
        sub = df[df["date"] <= latest]
        if not sub.empty:
            prices[s] = float(sub["close"].iloc[-1])
    rec = account.rebalance(targets, prices, str(latest.date()),
                            max_weight=args.max_weight)
    print(f"模拟盘更新：{rec['date']}，净值 {rec['value']:.4f}，现金 {rec['cash']:,.0f}，持仓 {rec['holdings']} 只")
    print("目标：" + (", ".join(targets) if targets else "空仓"))
    return 0


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="stocklab", description="A 股本地多智能体研究工具")
    sub = parser.add_subparsers(dest="cmd", required=True)

    def add_common(p):
        p.add_argument("--config", default=None, help="JSON 配置；默认 config/default.json")
        p.add_argument("--offline", action="store_true", help="只用本地缓存，不联网")
        p.add_argument("--no-cache", action="store_true", help="强制刷新行情")
        p.add_argument("--llm", dest="llm", action="store_true", default=None,
                       help="开启 LLM 辩论（需 API Key）")
        p.add_argument("--no-llm", dest="llm", action="store_false",
                       help="强制使用规则辩论")

    p_run = sub.add_parser("run", help="一键：扫描 + 报告 + 回测")
    p_run.add_argument("--out", default="reports/report.md")
    p_run.add_argument("--json", default="reports/report.json")
    p_run.add_argument("--backtest-out", default="reports/backtest.md")
    add_common(p_run)
    p_run.set_defaults(func=cmd_run)

    p_scan = sub.add_parser("scan", help="扫描票池并生成报告")
    p_scan.add_argument("--symbols", nargs="*", default=None)
    p_scan.add_argument("--out", default="reports/report.md")
    p_scan.add_argument("--json", default="reports/report.json")
    add_common(p_scan)
    p_scan.set_defaults(func=cmd_scan)

    p_an = sub.add_parser("analyze", help="单只股票研究/决策卡")
    p_an.add_argument("symbol")
    add_common(p_an)
    p_an.set_defaults(func=cmd_analyze)

    p_db = sub.add_parser("debate", help="单只股票多空辩论")
    p_db.add_argument("symbol")
    p_db.add_argument("--rounds", type=int, default=2, choices=[1, 2, 3])
    add_common(p_db)
    p_db.set_defaults(func=cmd_debate)

    p_ind = sub.add_parser("indicators", help="打印单只股票的全部指标")
    p_ind.add_argument("symbol")
    p_ind.add_argument("--json", default=None, help="输出 JSON 路径，'-' 表示 stdout")
    add_common(p_ind)
    p_ind.set_defaults(func=cmd_indicators)

    p_sel = sub.add_parser("select", help="按分数/行业筛选出选股清单")
    p_sel.add_argument("--symbols", nargs="*", default=None)
    p_sel.add_argument("--top", type=int, default=5)
    p_sel.add_argument("--min-score", type=float, default=62.0)
    p_sel.add_argument("--one-per-industry", action="store_true")
    p_sel.add_argument("--out", default="reports/select.md")
    add_common(p_sel)
    p_sel.set_defaults(func=cmd_select)

    p_news = sub.add_parser("news", help="查看公告/新闻")
    p_news.add_argument("symbol")
    p_news.add_argument("--limit", type=int, default=10)
    add_common(p_news)
    p_news.set_defaults(func=cmd_news)

    p_dash = sub.add_parser("dashboard", help="生成本地 HTML 仪表盘")
    p_dash.add_argument("--out", default="reports/dashboard.html")
    p_dash.add_argument("--open", action="store_true", help="生成后用浏览器打开")
    add_common(p_dash)
    p_dash.set_defaults(func=cmd_dashboard)

    p_mem = sub.add_parser("memory", help="决策记忆：list/review/stats")
    p_mem.add_argument("action", choices=["list", "review", "stats"])
    p_mem.add_argument("--limit", type=int, default=30)
    add_common(p_mem)
    p_mem.set_defaults(func=cmd_memory)

    p_lt = sub.add_parser("llm-test", help="测试 LLM Key/连通性")
    add_common(p_lt)
    p_lt.set_defaults(func=cmd_llm_test)

    p_st = sub.add_parser("selftest", help="逐项验证 6 个功能")
    add_common(p_st)
    p_st.set_defaults(func=cmd_selftest)

    p_web = sub.add_parser("web", help="本地操作后台（配置/运行/结果/记忆）")
    p_web.add_argument("--port", type=int, default=8765)
    p_web.add_argument("--open", action="store_true", help="启动后自动打开浏览器")
    add_common(p_web)
    p_web.set_defaults(func=cmd_web)

    p_bt = sub.add_parser("backtest", help="技术评分的历史校验")
    p_bt.add_argument("--symbols", nargs="*", default=None)
    p_bt.add_argument("--out", default="reports/backtest.md")
    add_common(p_bt)
    p_bt.set_defaults(func=cmd_backtest)

    p_q = sub.add_parser("quant", help="Phase 1 量化回测（价格因子，point-in-time）")
    p_q.add_argument("--codes", nargs="*", default=None, help="自定义代码；不带 sh/sz 也可以")
    p_q.add_argument("--universe", default=None, help="票池 JSON 路径；默认 config/quant_universe.json")
    p_q.add_argument("--days", type=int, default=520)
    p_q.add_argument("--top", type=int, default=10)
    p_q.add_argument("--rebalance", type=int, default=60)
    p_q.add_argument("--cost-buy", type=float, default=0.0008)
    p_q.add_argument("--cost-sell", type=float, default=0.0013)
    p_q.add_argument("--start", type=int, default=120)
    p_q.add_argument("--buffer", type=int, default=5, help="保留排名在 top+buffer 内的老仓，降低换手")
    p_q.add_argument("--max-weight", type=float, default=0.10)
    p_q.add_argument("--min-adv", type=float, default=5e7, help="20日日均成交额下限（元）")
    p_q.add_argument("--max-adv-pct", type=float, default=0.05)
    p_q.add_argument("--sector-max", type=int, default=2)
    p_q.add_argument("--history", default=None, help="历史票池快照 JSON")
    p_q.add_argument("--no-pit", action="store_true", help="不加载 point-in-time 财报（只跑价格因子）")
    p_q.add_argument("--no-regime", action="store_true", help="不做沪深300 MA60 择时")
    p_q.add_argument("--out", default="reports")
    add_common(p_q)
    p_q.set_defaults(func=cmd_quant)

    p_paper = sub.add_parser("paper", help="模拟盘：用最新量化信号更新虚拟账户")
    p_paper.add_argument("--init", type=float, default=None, help="初始化资金，例如 1000000")
    p_paper.add_argument("--run", action="store_true", help="用最新信号更新模拟盘")
    p_paper.add_argument("--codes", nargs="*", default=None)
    p_paper.add_argument("--days", type=int, default=520)
    p_paper.add_argument("--top", type=int, default=10)
    p_paper.add_argument("--max-weight", type=float, default=0.10)
    p_paper.add_argument("--no-regime", action="store_true", help="不做沪深300 MA60 择时")
    add_common(p_paper)
    p_paper.set_defaults(func=cmd_paper)

    args = parser.parse_args(argv)
    try:
        return args.func(args)
    except Exception:  # noqa: BLE001
        traceback.print_exc()
        return 2


if __name__ == "__main__":
    raise SystemExit(main())
