"""Local web console for stocklab.

Run:  python -m stocklab web --port 8765 --open

Endpoints:
  GET  /                 single-page console
  GET  /api/config       config JSON (key redacted) + key status
  POST /api/config       save config JSON
  POST /api/key          save DeepSeek/OpenAI key to config/llm.local.json
  POST /api/llm/test     ping the LLM
  POST /api/run          start a research/backtest job
  GET  /api/job          latest job status/progress/logs/result
  GET  /api/memory       decisions + stats + pending count
  POST /api/memory/review  review matured decisions
  GET  /report.md        generated markdown report

Binds 127.0.0.1 only.  No broker integration, no order execution.
"""
from __future__ import annotations

import json
import re
import shutil
import urllib.parse
import threading
import traceback
import uuid
import time
import webbrowser
from dataclasses import asdict, dataclass, field, replace
from datetime import datetime
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

from .config import load_config
import pandas as pd

from .backtest import write_backtest_report
from .llm import LLMClient
from .memory import MemoryStore
from .report import build_markdown
from .data import fetch_bars, fetch_minute_bars, fetch_quotes
from .money import fetch_money_flow
from .service import (
    bundle_payload, review_decisions, run_bt, run_daily, run_scan, save_decisions,
    screen_and_run,
)
from .stock_search import resolve as resolve_stock, search as search_stocks
from .trades import parse_text as parse_trades, rebuild as rebuild_trades
from .screener import parse_filters
from .quant.data import fetch_names, load_panel
from .quant.engine import run_backtest as run_quant_backtest
from .quant.fundamentals import load_histories
from .quant.report import write_quant
from .quant.paper import PaperAccount
from .quant.paper_service import run_paper_update, run_strategy_paper_update
from .quant.universe import DEFAULT_CODES, load_backtest_universe, load_snapshots, load_universe, normalize, save_backtest_universe
from .analysis_store import (
    get_report, latest_screen_pool, list_reports, save as save_analysis, save_batch,
    save_market, save_screen, sync_legacy_markets,
)
from .usage import snapshot as usage_snapshot
from .auction_tracker import start_tracker as start_auction_tracker
from .enrich import enrich as enrich_analysis
from .close_review import (
    list_reviews as list_close_reviews,
    load_latest as load_close_review,
    start_scheduler as start_close_scheduler,
    write as write_close_review,
)
from .market import market_overview
from .market_service import build_live_market_review
from .backtest_store import (
    delete_run as delete_backtest_run,
    get_run as get_backtest_run,
    list_runs as list_backtest_runs,
    save_run as save_backtest_run,
)
from .decision import build_decision
from .risk import build_risk
from .screener import sector_hint
from .strategy_lab import (
    active_strategy,
    activate_strategy,
    get_strategy,
    latest_signal,
    list_strategies,
    run_strategy_backtest,
    save_backtest_summary,
    save_strategy,
    scan_symbol,
    template_public,
)

ROOT = Path(__file__).resolve().parent.parent
UI_FILE = Path(__file__).resolve().parent / "webui.html"


def normalize_symbol(raw: str) -> str:
    """601318 -> sh601318, 000651 -> sz000651, 688981 -> sh688981, 430047 -> bj430047."""
    s = str(raw).strip().lower().replace(".", "")
    if not s:
        return ""
    if s.startswith(("sh", "sz", "bj")):
        return s
    if s.startswith(("6", "9")):
        return "sh" + s if s.startswith("6") else "bj" + s
    if s.startswith(("0", "3")):
        return "sz" + s
    if s.startswith(("4", "8")):
        return "bj" + s
    return s


def _live_strategy_payload(symbol: str) -> dict:
    """Current active strategy state for one symbol, or {} if none active."""
    active = active_strategy()
    if not active:
        return {}
    try:
        sig = latest_signal(symbol, active["template"], active["params"],
                            rules=active.get("rules")) or {}
    except Exception:  # noqa: BLE001
        sig = {}
    return {
        "strategy": active,
        "in_pos": sig.get("in_pos"),
        "latest": sig.get("latest"),
        "entry_date": sig.get("entry_date"),
        "entry_price": sig.get("entry_price"),
        "last_exit_reason": sig.get("last_exit_reason"),
    }


def _decision_for_report(data: dict, config) -> dict | None:
    """Attach the live one-line decision to a saved stock report."""
    if not isinstance(data, dict) or data.get("kind") not in (None, "stock"):
        return None
    result = data.get("result") or {}
    symbol = result.get("symbol") or data.get("symbol")
    if not symbol:
        return None
    cfg = config
    return build_decision(
        result,
        _live_strategy_payload(symbol),
        cfg.portfolio.positions.get(symbol),
        current_price=result.get("price"),
        research_at=data.get("created_at"),
        report_id=data.get("id"),
    )


@dataclass
class Job:
    id: str
    status: str = "running"
    progress: int = 0
    logs: list[str] = field(default_factory=list)
    result: dict | None = None
    error: str | None = None
    started_at: str = field(default_factory=lambda: datetime.now().isoformat(timespec="seconds"))
    finished_at: str | None = None

    def snapshot(self) -> dict:
        return {
            "id": self.id,
            "status": self.status,
            "progress": self.progress,
            "logs": self.logs[-200:],
            "error": self.error,
            "result": self.result if self.status == "done" else None,
            "started_at": self.started_at,
            "finished_at": self.finished_at,
        }


class JobManager:
    def __init__(self) -> None:
        self._lock = threading.Lock()
        self.job: Job | None = None

    def start(self, config_path: Path, options: dict) -> str:
        with self._lock:
            if self.job and self.job.status == "running":
                raise RuntimeError("已有任务在运行，请等它结束")
            job = Job(id=uuid.uuid4().hex[:8])
            self.job = job
            t = threading.Thread(target=self._run, args=(job, config_path, options), daemon=True)
            t.start()
            return job.id

    def _run(self, job: Job, config_path: Path, options: dict) -> None:
        def progress(pct: int, msg: str) -> None:
            job.progress = pct
            job.logs.append(f"{datetime.now().strftime('%H:%M:%S')} {msg}")

        try:
            config = load_config(config_path)
            offline = bool(options.get("offline", False))
            rounds = int(options.get("rounds", 2))
            llm = None
            if options.get("llm"):
                client = LLMClient(replace(config.llm, enabled=True))
                if client.enabled:
                    llm = client
                    job.logs.append("LLM 已启用：只改写多空叙事，决策仍用规则分")
                else:
                    job.logs.append("LLM 未配置 Key，回退规则辩论")

            symbols = options.get("symbols") or None
            if symbols:
                job.logs.append(f"自定义代码：{', '.join(symbols)}")

            if options.get("quant"):
                q = options.get("quant") or {}
                raw = q.get("codes") or load_universe()
                if isinstance(raw, str):
                    raw = re.split(r"[\s,，;；]+", raw)
                codes = [normalize(c) for c in raw]
                codes = [c for c in codes if c]
                job.logs.append(f"量化回测：{len(codes)} 只，{q.get('days',520)} 天")
                panel, bench = load_panel(codes, days=int(q.get("days", 520)), offline=offline)
                if len(panel) < 5:
                    raise RuntimeError("有效数据不足 5 只，无法回测")
                names = fetch_names(codes, offline=offline)
                fundamentals = {} if q.get("no_pit") else load_histories(codes, offline=offline)
                sectors = {}
                for s in codes:
                    h = fundamentals.get(s)
                    org = h.reports[0].org_type if (h and h.reports) else ""
                    sectors[s] = org if org and org != "通用" else sector_hint(names.get(s, s))
                snapshots = load_snapshots(q.get("history"))
                job.logs.append(f"PIT 财报 {len(fundamentals)} 只；历史快照 {len(snapshots)} 个")
                res = run_quant_backtest(
                    panel, bench, top_n=int(q.get("top", 10)),
                    rebalance=int(q.get("rebalance", 60)),
                    cost_buy=float(q.get("cost_buy", 0.0008)),
                    cost_sell=float(q.get("cost_sell", 0.0013)),
                    start=int(q.get("start", 120)),
                    regime=bool(q.get("regime", True)),
                    fundamentals=fundamentals, name_map=names, sector_map=sectors,
                    buffer=int(q.get("buffer", 5)),
                    max_weight=float(q.get("max_weight", 0.10)),
                    min_adv=float(q.get("min_adv", 5e7)),
                    max_adv_pct=float(q.get("max_adv_pct", 0.05)),
                    sector_max=int(q.get("sector_max", 2)),
                    universe_snapshots=snapshots,
                )
                md, js = write_quant(res, ROOT / "reports")
                job.logs.append(
                    f"年化 {res.metrics.get('cagr',0)*100:+.1f}% / 基准 {res.metrics.get('benchmark_cagr',0)*100:+.1f}% / "
                    f"夏普 {res.metrics.get('sharpe',0):.2f} / 回撤 {res.metrics.get('max_drawdown',0)*100:+.1f}%"
                )
                payload = {
                    "generated_at": datetime.now().isoformat(timespec="seconds"),
                    "quant": res.to_dict(), "results": [], "brief": None, "screen": None,
                }
                (ROOT / "reports" / "web_last_run.json").write_text(
                    json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8"
                )
                job.result = payload
                job.progress = 100
                job.status = "done"
                job.logs.append(f"量化报告：{md}")
                return
            elif options.get("daily"):
                profile_key = options.get("profile") or config.profile
                job.logs.append(f"每日建议：风险偏好 {profile_key}，先持仓、后选股")
                bundle = run_daily(
                    config, profile_key, options.get("max_position_wan"),
                    offline=offline, no_cache=bool(options.get("no_cache", False)),
                    rounds=rounds, llm=llm, progress=progress,
                    use_strategy=bool(options.get("use_strategy", config.selection.use_strategy)),
                )
                if bundle.brief:
                    job.logs.append(bundle.brief.summary)
            elif options.get("screen"):
                filters = parse_filters(options.get("filters") or {})
                job.logs.append("自动选股：全市场列表 → 条件过滤 → 预评分 → 前 N 只完整研究")
                bundle = screen_and_run(
                    config, filters, offline=offline,
                    no_cache=bool(options.get("no_cache", False)),
                    rounds=rounds, llm=llm, progress=progress,
                )
                sc = bundle.screen
                if sc:
                    job.logs.append(
                        f"选股：全市场 {sc.scanned} → 过滤 {sc.passed} → "
                        f"预评分 {sc.scored} → 推荐 {len(sc.selected)}"
                    )
            elif options.get("backtest_only"):
                progress(15, "只跑回测")
                bt = run_bt(config, symbols=symbols, offline=offline)
                write_backtest_report(bt, ROOT / "reports" / "backtest.md", config.backtest.forward_days)
                payload = {
                    "generated_at": datetime.now().isoformat(timespec="seconds"),
                    "results": [], "total_results": 0, "backtest_only": True,
                    "backtest": bt.where(pd.notnull(bt), None).to_dict("records") if not bt.empty else [],
                    "filters": options.get("score_filters") or {},
                }
                (ROOT / "reports" / "web_last_run.json").write_text(
                    json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8"
                )
                job.result = payload
                job.progress = 100
                job.status = "done"
                job.logs.append(f"回测完成：{len(payload['backtest'])} 个分数区间")
                return
            else:
                bundle = run_scan(
                    config, symbols=symbols, offline=offline,
                    no_cache=bool(options.get("no_cache", False)),
                    rounds=rounds, llm=llm, progress=progress,
                    template=options.get("template", "neutral"),
                )
            progress(88, "保存决策记忆")
            save_decisions(bundle.results, config)
            reviewed = review_decisions(config, offline)
            if reviewed:
                job.logs.append(f"自动复盘 {reviewed} 条到期决策")

            if options.get("backtest", True):
                progress(92, "跑技术分回测")
                bundle.backtest = run_bt(config, offline=offline)

            progress(96, "生成报告与仪表盘")
            build_markdown(bundle.results, bundle.index, bundle.debates, ROOT / "reports" / "report.md")
            if llm is not None:
                job.logs.append(
                    f"LLM 调用 {getattr(llm, 'calls', 0)}/{getattr(getattr(llm, 'cfg', None), 'max_calls', 0)}"
                    + (f"；最后错误：{llm.last_error}" if getattr(llm, 'last_error', None) else "")
                )
            payload = bundle_payload(bundle)
            payload["memory_reviewed"] = reviewed
            payload["total_results"] = len(payload["results"])
            score_filters = options.get("score_filters") or {}
            results = payload["results"]
            try:
                ms = score_filters.get("min_score")
                if ms is not None and str(ms) != "":
                    results = [r for r in results if r["composite"] >= float(ms)]
                st = score_filters.get("stance") or ""
                if st:
                    results = [r for r in results if r["stance"] == st]
                top = score_filters.get("top")
                if top:
                    results = results[: int(top)]
            except Exception:  # noqa: BLE001
                pass
            payload["results"] = results
            payload["filters"] = score_filters
            (ROOT / "reports" / "web_last_run.json").write_text(
                json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8"
            )
            if options.get("screen"):
                try:
                    candidates = [{
                        "symbol": r.get("symbol"), "code": r.get("code"), "name": r.get("name"),
                        "sector": r.get("sector"), "price": r.get("price"),
                        "composite": r.get("composite"), "stance": r.get("stance"),
                        "entry_low": r.get("entry_low"), "entry_high": r.get("entry_high"),
                        "stop": r.get("stop"), "tp1": r.get("tp1"),
                        "position_wan": r.get("position_wan"),
                    } for r in payload.get("results", [])]
                    save_screen(
                        candidates,
                        strategy=active_strategy(),
                        filters=options.get("filters") or {},
                        title="策略选股",
                        source="manual",
                    )
                except Exception:  # noqa: BLE001
                    job.logs.append("选股报告保存失败（不影响扫描结果）")
            job.result = payload
            if options.get("daily"):
                try:
                    # A user-clicked run is always "手动", never a scheduled session.
                    write_close_review(payload, session="手动")
                except Exception:  # noqa: BLE001
                    job.logs.append("收盘复盘写入失败（不影响今日建议）")
            job.progress = 100
            job.status = "done"
            job.logs.append(f"完成：{len(bundle.results)} 只标的")
        except Exception as exc:  # noqa: BLE001
            job.status = "error"
            job.error = str(exc)
            job.logs.append(traceback.format_exc())
        finally:
            job.finished_at = datetime.now().isoformat(timespec="seconds")

    def latest(self) -> Job | None:
        return self.job


class AppState:
    def __init__(self, config_path: Path | None = None) -> None:
        if config_path:
            self.config_path = Path(config_path)
            if not self.config_path.is_absolute():
                self.config_path = ROOT / self.config_path
        else:
            self.config_path = ROOT / "config" / "web.json"
        if not self.config_path.exists():
            src = ROOT / "config" / "personal.example.json"
            if not src.exists():
                src = ROOT / "config" / "default.json"
            shutil.copy(src, self.config_path)
        self.jobs = JobManager()
        self.reload()
        try:
            sync_legacy_markets()
        except Exception:  # noqa: BLE001
            pass

    def reload(self) -> None:
        self.config = load_config(self.config_path)

    def effective_config(self) -> dict:
        c = self.config
        return {
            "universe": [asdict(p) for p in c.universe.values()],
            "portfolio": asdict(c.portfolio),
            "scoring": asdict(c.scoring),
            "risk": asdict(c.risk),
            "fees": asdict(c.fees),
            "selection": asdict(c.selection),
            "llm": {**asdict(c.llm), "key_set": self.key_status()},
            "news": asdict(c.news),
            "backtest": asdict(c.backtest),
            "memory": asdict(c.memory),
            "profile": c.profile,
            "watchlist": c.watchlist,
            "setup_completed": c.setup_completed,
            "schedule": {"enabled": c.schedule_enabled, "times": c.schedule_times},
        }

    def save_config(self, raw: dict) -> None:
        if not isinstance(raw, dict) or "universe" not in raw:
            raise ValueError("配置必须包含 universe 列表")
        self.config_path.write_text(
            json.dumps(raw, ensure_ascii=False, indent=2), encoding="utf-8"
        )
        self.reload()

    def key_status(self) -> bool:
        return bool(LLMClient(self.config.llm).key)

    def save_key(self, key: str) -> None:
        path = ROOT / self.config.llm.api_key_file
        if not key:
            if path.exists():
                path.unlink()
            return
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(
            json.dumps(
                {"api_key": key, "base_url": self.config.llm.base_url,
                 "model": self.config.llm.model},
                ensure_ascii=False, indent=2,
            ),
            encoding="utf-8",
        )


class Handler(BaseHTTPRequestHandler):
    state: AppState

    def log_message(self, fmt, *args):  # noqa: A003
        return

    # ---------- helpers ----------
    def _json(self, obj, code: int = 200) -> None:
        body = json.dumps(obj, ensure_ascii=False).encode("utf-8")
        self.send_response(code)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def _file(self, path: Path, content_type: str) -> None:
        if not path.exists():
            self._json({"error": f"not found: {path.name}"}, 404)
            return
        body = path.read_bytes()
        self.send_response(200)
        self.send_header("Content-Type", content_type)
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def _body(self) -> dict:
        length = int(self.headers.get("Content-Length", "0") or 0)
        raw = self.rfile.read(length) if length else b"{}"
        return json.loads(raw.decode("utf-8") or "{}")

    # ---------- GET ----------
    def do_GET(self):  # noqa: N802
        try:
            path = self.path.split("?")[0]
            if path == "/":
                self._file(UI_FILE, "text/html; charset=utf-8")
            elif path == "/api/close-review/history":
                self._json({"items": list_close_reviews(60)})
            elif path == "/api/close-review":
                self._json(load_close_review() or {})
            elif path == "/api/usage":
                self._json(usage_snapshot())
            elif path == "/api/stock/search":
                qs = urllib.parse.parse_qs(urllib.parse.urlparse(self.path).query)
                q = str(qs.get("q", [""])[0]).strip()
                self._json({"items": search_stocks(q, 8)})
            elif path == "/api/stock/names":
                qs = urllib.parse.parse_qs(urllib.parse.urlparse(self.path).query)
                syms = [normalize_symbol(x) for x in re.split(r"[,\s，;；]+", str(qs.get("symbols", [""])[0])) if normalize_symbol(x)]
                syms = list(dict.fromkeys(syms))[:40]
                try:
                    q = fetch_quotes(syms, offline=False)
                    names = {s: getattr(q.get(s), "name", s) for s in syms}
                except Exception:  # noqa: BLE001
                    names = {s: s for s in syms}
                self._json({"names": names})
            elif path in ("/api/analysis-reports", "/api/reports"):
                qs = urllib.parse.parse_qs(urllib.parse.urlparse(self.path).query)
                kind = str(qs.get("kind", [""])[0] or "").strip() or None
                q = str(qs.get("q", [""])[0] or "").strip() or None
                try:
                    limit = int(qs.get("limit", ["50"])[0])
                except ValueError:
                    limit = 50
                self._json({"items": list_reports(limit, kind=kind, q=q)})
            elif path.startswith("/api/analysis-reports/") or path.startswith("/api/reports/"):
                rid = path.rsplit("/", 1)[-1]
                data = get_report(rid)
                if data is None:
                    self._json({"error": "report not found"}, 404)
                else:
                    if data.get("kind") == "stock":
                        try:
                            data["decision"] = _decision_for_report(
                                data, load_config(self.state.config_path)
                            )
                        except Exception:  # noqa: BLE001
                            pass
                    self._json({"report": data})
            elif path == "/api/market":
                self._json(market_overview())
            elif path == "/api/risk":
                self._json(build_risk(self.state.config_path))
            elif path == "/api/kline":
                qs = urllib.parse.parse_qs(urllib.parse.urlparse(self.path).query)
                sym = normalize_symbol(qs.get("symbol", [""])[0])
                period = str(qs.get("period", ["day"])[0] or "day")
                if not sym:
                    self._json({"error": "symbol required"}, 400)
                    return
                try:
                    q = fetch_quotes([sym]).get(sym)
                    if period == "day":
                        df = fetch_bars(sym, days=520, use_cache=True, offline=False).tail(160)
                        if q is not None and q.price > 0 and q.time:
                            try:
                                quote_date = pd.to_datetime(q.time[:8], format="%Y%m%d").date()
                                last_date = pd.Timestamp(df["date"].iloc[-1]).date()
                                if quote_date > last_date:
                                    df = pd.concat([df, pd.DataFrame([{
                                        "date": pd.Timestamp(quote_date),
                                        "open": float(q.open or q.price),
                                        "high": float(q.high or q.price),
                                        "low": float(q.low or q.price),
                                        "close": float(q.price),
                                        "volume": float(q.volume) * 100.0,
                                    }])], ignore_index=True)
                            except Exception:  # noqa: BLE001
                                pass
                    else:
                        df = fetch_minute_bars(sym, period=period, limit=240 if period == "m1" else 120)
                        if not df.empty:
                            last_day = df["date"].dt.date.max()
                            df = df[df["date"].dt.date == last_day]
                    bars = [{
                        "date": str(pd.Timestamp(r["date"]).strftime("%Y-%m-%d %H:%M") if period != "day" else pd.Timestamp(r["date"]).date()),
                        "open": round(float(r["open"]), 2),
                        "high": round(float(r["high"]), 2),
                        "low": round(float(r["low"]), 2),
                        "close": round(float(r["close"]), 2),
                        "volume": round(float(r["volume"]), 2),
                    } for _, r in df.iterrows()]
                    quote = None if q is None else {
                        "name": q.name, "code": q.code, "price": q.price,
                        "change": q.change, "change_pct": q.change_pct,
                        "open": q.open, "prev_close": q.prev_close,
                        "high": q.high, "low": q.low,
                        "turnover": q.turnover, "volume_ratio": q.volume_ratio,
                        "pe": q.pe, "pb": q.pb, "weibi": q.weibi,
                        "big_net": None, "time": q.time,
                    }
                    self._json({"symbol": sym, "period": period, "bars": bars, "quote": quote, "source": "tencent"})
                except Exception as exc:  # noqa: BLE001
                    self._json({"error": str(exc)}, 502)
            elif path == "/api/strategies/templates":
                self._json({"templates": template_public()})
            elif path == "/api/backtests":
                qs = urllib.parse.parse_qs(urllib.parse.urlparse(self.path).query)
                limit = int(qs.get("limit", ["50"])[0] or 50)
                strategy_id = str(qs.get("strategy_id", [""])[0] or "").strip()
                self._json({"items": list_backtest_runs(limit=limit, strategy_id=strategy_id or None)})
            elif path.startswith("/api/backtests/"):
                rid = urllib.parse.unquote(path.split("/api/backtests/", 1)[1]).strip()
                run = get_backtest_run(rid)
                if run is None:
                    self._json({"error": "backtest not found"}, 404)
                else:
                    self._json({"run": run})
            elif path == "/api/strategies":
                self._json({"items": list_strategies(), "active": active_strategy()})
            elif path == "/api/strategies/signals":
                qs = urllib.parse.parse_qs(urllib.parse.urlparse(self.path).query)
                sym = normalize_symbol(qs.get("symbol", [""])[0])
                raw_syms = str(qs.get("symbols", [""])[0] or "")
                sid = str(qs.get("strategy_id", [""])[0] or "").strip()
                st = get_strategy(sid) if sid else active_strategy()
                if not st:
                    self._json({"strategy": None, "signals": [], "message": "未启用策略"})
                elif raw_syms:
                    out = {}
                    for item in re.split(r"[\s,，;；]+", raw_syms):
                        s2 = normalize_symbol(item)
                        if s2:
                            out[s2] = latest_signal(s2, st["template"], st["params"], rules=st.get("rules"))
                    self._json({
                        "strategy": {k: st.get(k) for k in ("id", "name", "template", "params", "active")},
                        "signals": out,
                    })
                elif not sym:
                    self._json({"strategy": None, "signals": [], "message": "缺少代码"})
                else:
                    self._json({
                        "strategy": {k: st.get(k) for k in ("id", "name", "template", "params", "active")},
                        **scan_symbol(sym, st["template"], st["params"], days=520,
                                      offline=bool(qs.get("offline", ["0"])[0] in ("1", "true", "True")),
                                      rules=st.get("rules")),
                    })
            elif path == "/api/config":
                raw = self.state.effective_config()
                llm = raw.get("llm", {})
                llm.pop("api_key", None)
                try:
                    rel = str(self.state.config_path.relative_to(ROOT))
                except ValueError:
                    rel = str(self.state.config_path)
                self._json({
                    "config": raw,
                    "path": rel,
                    "llm_key_set": self.state.key_status(),
                })
            elif path == "/api/job":
                job = self.state.jobs.latest()
                self._json(job.snapshot() if job else {"status": "idle"})
            elif path == "/api/last":
                p = ROOT / "reports" / "web_last_run.json"
                if p.exists():
                    self._json(json.loads(p.read_text(encoding="utf-8")))
                else:
                    self._json({"error": "no last run"}, 404)
            elif path == "/api/results":
                job = self.state.jobs.latest()
                if not job or not job.result:
                    self._json({"error": "no result yet"}, 404)
                else:
                    self._json(job.result)
            elif path == "/api/board":
                qs = urllib.parse.parse_qs(urllib.parse.urlparse(self.path).query)
                raw = qs.get("symbols", [""])[0]
                cfg = load_config(self.state.config_path)
                if raw:
                    symbols = [normalize_symbol(x) for x in re.split(r"[\s,，;；]+", raw)]
                else:
                    symbols = list(cfg.watchlist) + list(cfg.portfolio.positions.keys())
                symbols = [s for i, s in enumerate(dict.fromkeys(symbols)) if s]
                quotes = fetch_quotes(symbols, offline=False) if symbols else {}
                rows = []
                idxq = fetch_quotes(["sh000001"], offline=False).get("sh000001")
                if idxq is not None:
                    rows.append({
                        "symbol": "sh000001", "code": "000001", "name": "上证指数",
                        "price": idxq.price, "change_pct": idxq.change_pct, "change": idxq.change,
                        "speed": idxq.speed, "big_net": None, "total_net": None,
                        "volume": idxq.volume, "turnover": idxq.turnover,
                        "volume_ratio": idxq.volume_ratio, "open": idxq.open,
                        "prev_close": idxq.prev_close, "high": idxq.high, "low": idxq.low,
                        "pe": idxq.pe, "pb": idxq.pb, "weibi": idxq.weibi,
                        "held": False, "quantity": 0, "cost": 0,
                        "strategy": None, "index": True,
                    })
                stock_metas = {}
                try:
                    for meta in list_reports(200, kind="stock"):
                        sym0 = meta.get("symbol")
                        if sym0 and sym0 not in stock_metas:
                            stock_metas[sym0] = meta
                except Exception:  # noqa: BLE001
                    stock_metas = {}
                active = active_strategy()
                for sym in symbols:
                    q = quotes.get(sym)
                    if q is None:
                        continue
                    mf = fetch_money_flow(sym) or {}
                    pos = cfg.portfolio.positions.get(sym)
                    sig = latest_signal(sym, active["template"], active["params"], rules=active.get("rules")) if active else None
                    strategy_payload = {}
                    if active:
                        strategy_payload = {
                            "strategy": active,
                            "in_pos": sig.get("in_pos") if sig else None,
                            "latest": sig.get("latest") if sig else None,
                            "entry_date": sig.get("entry_date") if sig else None,
                            "entry_price": sig.get("entry_price") if sig else None,
                            "last_exit_reason": sig.get("last_exit_reason") if sig else None,
                        }
                    if sig:
                        sig = dict(sig)
                        sig["strategy_name"] = active.get("name") or ""
                        sig["strategy_id"] = active.get("id") or ""
                    research_meta = stock_metas.get(sym)
                    decision = build_decision(
                        research_meta, strategy_payload, pos,
                        current_price=q.price,
                        research_at=(research_meta or {}).get("created_at"),
                        report_id=(research_meta or {}).get("id"),
                    )
                    rows.append({
                        "symbol": sym, "code": sym[2:], "name": q.name,
                        "price": q.price, "change_pct": q.change_pct, "change": q.change,
                        "speed": q.speed, "big_net": mf.get("big_net"),
                        "total_net": mf.get("total_net"),
                        "volume": q.volume, "turnover": q.turnover,
                        "volume_ratio": q.volume_ratio, "open": q.open,
                        "prev_close": q.prev_close, "high": q.high, "low": q.low,
                        "pe": q.pe, "pb": q.pb, "weibi": q.weibi,
                        "held": bool(pos and pos.quantity > 0),
                        "quantity": pos.quantity if pos else 0,
                        "cost": pos.cost if pos else 0,
                        "strategy": sig,
                        "decision": decision,
                    })
                self._json({"rows": rows, "updated_at": datetime.now().isoformat(timespec="seconds")})
            elif path == "/api/paper":
                self._json(PaperAccount.load().to_dict())
            elif path == "/api/quant/universe":
                self._json({"codes": load_universe()})
            elif path == "/api/backtest/universe":
                self._json({
                    "codes": load_backtest_universe(),
                    "default_codes": list(DEFAULT_CODES),
                    "is_custom": (ROOT / "config" / "backtest_universe.json").exists(),
                    "screen": latest_screen_pool(),
                })
            elif path == "/api/memory":
                store = MemoryStore(self.state.config.memory)
                rows = store.list(50)
                for r in rows:
                    r.pop("reasons", None)
                self._json({
                    "pending": store.pending_count(),
                    "stats": store.stats(),
                    "decisions": rows,
                })
            elif path == "/report.md":
                self._file(ROOT / "reports" / "report.md", "text/markdown; charset=utf-8")
            elif path == "/favicon.ico":
                self.send_response(204); self.end_headers()
            else:
                self._json({"error": "not found"}, 404)
        except Exception as exc:  # noqa: BLE001
            self._json({"error": str(exc)}, 500)

    # ---------- POST ----------
    def do_POST(self):  # noqa: N802
        try:
            path = self.path.split("?")[0]
            data = self._body()
            if path == "/api/run":
                raw_symbols = data.get("symbols") or []
                symbols: list[str] = []
                for x in raw_symbols:
                    s = normalize_symbol(x)
                    if s and s not in symbols:
                        symbols.append(s)
                score_filters = {
                    "min_score": data.get("min_score"),
                    "stance": data.get("stance") or "",
                    "top": data.get("top"),
                }
                options = {
                    "offline": bool(data.get("offline", False)),
                    "no_cache": bool(data.get("no_cache", False)),
                    "llm": bool(data.get("llm", False)),
                    "rounds": int(data.get("rounds", 2)),
                    "backtest": bool(data.get("backtest", True)),
                    "backtest_only": bool(data.get("backtest_only", False)),
                    "template": data.get("template", "neutral"),
                    "screen": bool(data.get("screen", False)),
                    "daily": bool(data.get("daily", False)),
                    "quant": data.get("quant") or {},
                    "profile": data.get("profile") or "",
                    "max_position_wan": data.get("max_position_wan"),
                    "filters": data.get("filters") or {},
                    "score_filters": score_filters,
                    "symbols": symbols,
                    "use_strategy": data.get("use_strategy", False),
                }
                job_id = self.state.jobs.start(self.state.config_path, options)
                self._json({"job_id": job_id})
            elif path == "/api/backtest/universe":
                try:
                    saved = save_backtest_universe(data.get("codes") or [])
                except ValueError as exc:
                    self._json({"error": str(exc)}, 400)
                else:
                    self._json({"ok": True, "codes": saved})
            elif path == "/api/strategies":
                item = save_strategy(data)
                if bool(data.get("activate")):
                    item = activate_strategy(item["id"]) or item
                self._json({"ok": True, "item": item})
            elif path == "/api/strategies/activate":
                item = activate_strategy(str(data.get("id", "")))
                if item is None:
                    self._json({"error": "strategy not found"}, 404)
                else:
                    self._json({"ok": True, "item": item})
            elif path == "/api/strategies/backtest":
                sid = str(data.get("strategy_id", "") or "").strip()
                saved = get_strategy(sid) if sid else None
                template = str(data.get("template") or (saved or {}).get("template") or "trend")
                params = data.get("params") or (saved or {}).get("params") or {}
                days = int(data.get("days") or (saved or {}).get("days") or 700)
                max_positions = int(data.get("max_positions") or (saved or {}).get("max_positions") or 5)
                raw_universe = data.get("universe", (saved or {}).get("universe", "default"))
                universe_mode = raw_universe if isinstance(raw_universe, str) else "custom"
                universe = raw_universe
                if isinstance(universe, str):
                    if universe == "watchlist":
                        cfg = load_config(self.state.config_path)
                        universe = list(cfg.watchlist) + list(cfg.portfolio.positions.keys())
                    elif universe == "custom":
                        universe = load_backtest_universe()
                    elif universe == "screen":
                        pool = latest_screen_pool()
                        if not pool.get("codes"):
                            self._json({"error": "还没有策略选股结果，请先在「策略选股」扫描一次"}, 400)
                            return
                        universe = pool["codes"]
                    else:
                        universe = load_universe()
                universe = [normalize_symbol(x) for x in universe if normalize_symbol(x)]
                result = run_strategy_backtest(
                    template, params, universe=universe, days=days,
                    max_positions=max_positions, offline=bool(data.get("offline", False)),
                    rules=data.get("rules") or (saved or {}).get("rules"),
                )
                if saved:
                    save_backtest_summary(saved["id"], result)
                strategy_name = (saved or {}).get("name") or str(data.get("name") or "").strip() or "策略配置草稿"
                history = None
                try:
                    history = save_backtest_run(
                        result,
                        strategy_id=(saved or {}).get("id"),
                        strategy_name=strategy_name,
                        universe_mode=universe_mode,
                        universe_codes=universe,
                    )
                except Exception:  # noqa: BLE001
                    history = None
                self._json({"ok": True, "result": result, "strategy_id": sid or None,
                            "backtest_id": (history or {}).get("id")})
            elif path == "/api/backtests/delete":
                rid = str(data.get("id", "") or "").strip()
                ok = delete_backtest_run(rid)
                self._json({"ok": ok, "id": rid}, 200 if ok else 404)
            elif path == "/api/watchlist":
                cfg_raw = self.state.effective_config()
                raw_sym = str(data.get("symbol", "")).strip()
                found = resolve_stock(raw_sym)
                sym = found["symbol"] if found else normalize_symbol(raw_sym)
                action = str(data.get("action", "add"))
                watch = [str(x) for x in cfg_raw.get("watchlist", [])]
                if sym:
                    if action == "remove":
                        watch = [x for x in watch if x != sym]
                    elif sym not in watch:
                        watch.append(sym)
                    cfg_raw["watchlist"] = watch
                    self.state.save_config(cfg_raw)
                self._json({"ok": True, "watchlist": watch})
            elif path == "/api/reset":
                if str(data.get("confirm", "")) != "RESET":
                    self._json({"ok": False, "error": "确认串不正确"}, 400)
                    return
                j = self.state.jobs.latest()
                if j is not None and getattr(j, "status", "") == "running":
                    self._json({"ok": False, "error": "有分析任务在运行，等结束再初始化"}, 400)
                    return
                from .reset import reset_all
                res = reset_all(self.state.config_path)
                self.state.reload()
                self._json({"ok": True, **res, "setup_wizard": True})
            elif path == "/api/ask":
                from .ask import answer
                self._json(answer(
                    str(data.get("question", "")),
                    str(data.get("symbol", "")),
                    config_path=self.state.config_path,
                    report_id=str(data.get("report_id", "")),
                ))
            elif path == "/api/config":
                self.state.save_config(data.get("config", {}))
                self._json({"ok": True, "path": str(self.state.config_path.relative_to(ROOT))})
            elif path == "/api/key":
                self.state.save_key(str(data.get("api_key", "")).strip())
                self.state.reload()
                self._json({"ok": True, "key_set": self.state.key_status()})
            elif path == "/api/llm/test":
                # The key can exist while llm.enabled is false (default). Test the
                # key that is actually saved, not the enabled flag.
                cfg = replace(self.state.config.llm, enabled=True)
                client = LLMClient(cfg)
                if not client.enabled:
                    self._json({
                        "ok": False,
                        "msg": "未找到 Key：可在本页设置，或设置 DEEPSEEK_API_KEY，或写 config/llm.local.json",
                    })
                else:
                    ok, msg, dt = client.ping()
                    self._json({"ok": ok, "msg": msg, "latency": round(dt, 2),
                                "model": cfg.model})
            elif path == "/api/trades/import":
                text = str(data.get("text", ""))
                trades, errors = parse_trades(text)
                if not trades:
                    self._json({"ok": False, "error": "没有可导入的交易", "errors": errors}, 400)
                    return
                if errors and len(errors) >= len(trades):
                    self._json({"ok": False, "error": "导入格式有误", "errors": errors}, 400)
                    return
                try:
                    result = rebuild_trades(trades)
                except ValueError as exc:
                    self._json({"ok": False, "error": str(exc), "errors": errors}, 400)
                    return
                raw = self.state.effective_config()
                raw["portfolio"] = raw.get("portfolio") or {}
                raw["portfolio"]["positions"] = {
                    sym: {"quantity": v["quantity"], "cost": v["cost"]}
                    for sym, v in result["positions"].items()
                }
                raw["portfolio"]["holdings"] = {
                    sym: round(v["quantity"] * v["cost"] / 10000, 2)
                    for sym, v in result["positions"].items()
                }
                watch = raw.get("watchlist") or []
                for sym in result["positions"]:
                    if sym not in watch:
                        watch.append(sym)
                raw["watchlist"] = watch
                self.state.save_config(raw)
                try:
                    import json as _json
                    (ROOT / "data" / "trades_import.json").write_text(
                        _json.dumps({"trades": trades, "result": result}, ensure_ascii=False, indent=1),
                        encoding="utf-8",
                    )
                except Exception:  # noqa: BLE001
                    pass
                self._json({"ok": True, "summary": result["summary"], "positions": result["positions"],
                            "realized": result["realized"], "errors": errors, "count": len(trades)})
            elif path == "/api/market/analyze":
                t0 = time.perf_counter()
                market_review, _context = build_live_market_review()
                elapsed = round(time.perf_counter() - t0, 2)
                meta = save_market(market_review, session="手动", elapsed_sec=elapsed)
                data_out = get_report(meta["id"]) or {}
                self._json({
                    "ok": True, "report": data_out, "report_meta": meta,
                    "market_review": market_review, "elapsed_sec": elapsed,
                })
            elif path == "/api/reports/batch":
                raw_ids = data.get("report_ids") or []
                if isinstance(raw_ids, str):
                    raw_ids = re.split(r"[,\s，;；]+", raw_ids)
                ids = [str(x).strip() for x in raw_ids if str(x).strip()]
                if not ids:
                    self._json({"error": "report_ids required"}, 400)
                    return
                raw_syms = data.get("symbols") or []
                if isinstance(raw_syms, str):
                    raw_syms = re.split(r"[,\s，;；]+", raw_syms)
                meta = save_batch(
                    ids,
                    symbols=[str(x).strip() for x in raw_syms if str(x).strip()],
                    title=str(data.get("title") or "").strip() or None,
                    source=str(data.get("source") or "manual"),
                )
                self._json({"ok": True, "report": get_report(meta["id"]), "report_meta": meta})
            elif path == "/api/analyze":
                raw_sym = str(data.get("symbol", "")).strip()
                found = resolve_stock(raw_sym)
                sym = found["symbol"] if found else normalize_symbol(raw_sym)
                if not sym:
                    self._json({"error": "symbol required"}, 400)
                    return
                t0 = time.perf_counter()
                cfg = load_config(self.state.config_path)
                # Use the configured LLM when a key exists; otherwise rules-only.
                llm_client = None
                if self.state.key_status():
                    from dataclasses import replace as _replace
                    llm_client = LLMClient(_replace(cfg.llm, enabled=True))
                bundle = run_scan(cfg, symbols=[sym], offline=False, rounds=2, llm=llm_client)
                payload = bundle_payload(bundle)
                if not payload.get("results"):
                    self._json({"error": f"无法分析 {sym}"}, 500)
                    return
                strategy_payload = {}
                active = active_strategy()
                if active:
                    try:
                        snap = scan_symbol(sym, active["template"], active["params"],
                                           days=520, offline=False, rules=active.get("rules"))
                        strategy_payload = {
                            "strategy": active,
                            "signals": snap.get("signals") or snap.get("points") or [],
                            "in_pos": snap.get("in_pos"),
                            "latest": snap.get("latest"),
                            "entry_date": snap.get("entry_date"),
                            "entry_price": snap.get("entry_price"),
                            "last_exit_reason": snap.get("last_exit_reason"),
                        }
                    except Exception:  # noqa: BLE001
                        strategy_payload = {"strategy": active, "signals": []}
                kline = []
                try:
                    bars = fetch_bars(sym, days=120, use_cache=True, offline=False)
                    for _, row in bars.tail(120).iterrows():
                        kline.append({
                            "date": str(row["date"].date()),
                            "open": round(float(row["open"]), 2),
                            "high": round(float(row["high"]), 2),
                            "low": round(float(row["low"]), 2),
                            "close": round(float(row["close"]), 2),
                            "volume": round(float(row["volume"]), 0)
                            if "volume" in row and row["volume"] == row["volume"] else None,
                        })
                except Exception:  # noqa: BLE001
                    pass
                if kline and strategy_payload.get("signals"):
                    cutoff = kline[0]["date"]
                    strategy_payload["signals"] = [
                        p for p in strategy_payload["signals"] if str(p.get("date") or "") >= cutoff
                    ]
                enriched = enrich_analysis(sym, payload["results"][0], kline)
                payload["results"][0]["enriched"] = enriched
                decision = build_decision(
                    payload["results"][0], strategy_payload,
                    cfg.portfolio.positions.get(sym),
                    current_price=payload["results"][0].get("price"),
                )
                elapsed = round(time.perf_counter() - t0, 2)
                report = save_analysis(payload["results"][0], kline, strategy_payload, elapsed_sec=elapsed)
                self._json({
                    "result": payload["results"][0], "kline": kline,
                    "report_id": report["id"], "report_meta": report,
                    "decision": decision,
                    "elapsed_sec": elapsed,
                })
            elif path == "/api/paper":
                action = data.get("action", "run")
                account = PaperAccount.load()
                if action in ("init", "reset"):
                    capital = float(data.get("capital", 1_000_000))
                    account.reset(capital)
                    self._json({"ok": True, "account": account.to_dict()})
                elif action == "strategy_run":
                    result = run_strategy_paper_update(
                        account, strategy=data.get("strategy"),
                        offline=bool(data.get("offline", False)),
                        config_path=self.state.config_path,
                    )
                    self._json({"ok": True, **result})
                else:
                    result = run_paper_update(
                        account,
                        codes=data.get("codes") or None,
                        top=int(data.get("top", 10)),
                        max_weight=float(data.get("max_weight", 0.10)),
                        offline=bool(data.get("offline", False)),
                        regime=bool(data.get("regime", True)),
                    )
                    self._json({"ok": True, **result})
            elif path == "/api/memory/review":
                n = review_decisions(self.state.config, offline=True)
                self._json({"ok": True, "reviewed": n})
            else:
                self._json({"error": "not found"}, 404)
        except Exception as exc:  # noqa: BLE001
            self._json({"error": str(exc)}, 500)


def serve(port: int = 8765, config_path: str | None = None, open_browser: bool = False) -> None:
    state = AppState(Path(config_path) if config_path else None)
    Handler.state = state
    ThreadingHTTPServer.allow_reuse_address = True
    httpd = ThreadingHTTPServer(("127.0.0.1", port), Handler)
    # Automatic reviews are intentionally disabled. Analysis is manual only.
    start_auction_tracker(str(state.config_path))
    url = f"http://127.0.0.1:{port}/"
    print(f"stocklab 操作后台：{url}")
    print(f"配置文件：{state.config_path}")
    print("Ctrl+C 停止")
    if open_browser:
        webbrowser.open(url)
    try:
        httpd.serve_forever()
    except KeyboardInterrupt:
        print("\n已停止。")
    finally:
        httpd.server_close()
