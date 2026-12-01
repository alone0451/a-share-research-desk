"""Scheduled intraday reviews: auction, midday, close, plus next-day plan."""
from __future__ import annotations

import json
import threading
import time
import traceback
from datetime import datetime, timedelta
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
REPORT_DIR = ROOT / "reports"
REPORT_DIR.mkdir(parents=True, exist_ok=True)
LATEST = REPORT_DIR / "close_review.json"
HISTORY_DIR = REPORT_DIR / "reviews"
HISTORY_DIR.mkdir(parents=True, exist_ok=True)
SCHEDULE_STATE = ROOT / "data" / "session_schedule.json"


def session_label(dt: datetime | None = None) -> str:
    now = dt or datetime.now()
    hm = now.hour * 60 + now.minute
    if 9 * 60 + 15 <= hm < 9 * 60 + 30:
        return "集合竞价"
    if 11 * 60 + 25 <= hm < 13 * 60:
        return "午间"
    if 14 * 60 + 40 <= hm < 15 * 60:
        return "尾盘"
    if 15 * 60 <= hm < 16 * 60:
        return "收盘"
    return "手动"


def _market_review(payload: dict) -> dict:
    from .market_review import build_market_review
    return build_market_review(payload)


def _stock_extra(result: dict | None) -> dict:
    """Compact evidence for a holding/watch card; never changes the advice."""
    r = result or {}
    reports = r.get("reports") or {}
    scores = {}
    for key in ("技术面", "基本面", "情绪/资金", "风险"):
        scores[key] = ((reports.get(key) or {}).get("score"))
    bull = [x for x in (r.get("bull") or []) if x]
    bear = [x for x in (r.get("bear") or []) if x]
    return {
        "trend": r.get("trend") or "",
        "scores": scores,
        "bull": bull[:2],
        "bear": bear[:2],
        "rationale": r.get("rationale") or "",
    }


def build(payload: dict, session: str = "手动") -> dict:
    brief = payload.get("brief") or {}
    results = {r.get("symbol"): r for r in (payload.get("results") or [])}
    holdings = []
    today_pnl = 0.0
    for h in brief.get("holdings") or []:
        r = results.get(h.get("symbol")) or {}
        chg = r.get("change_pct")
        pos = r.get("position") or {}
        qty = float(pos.get("quantity") or 0)
        price = float(r.get("price") or 0)
        day_pnl = qty * price * (float(chg) / 100.0) / (1 + float(chg) / 100.0) if (chg is not None and price and qty) else 0.0
        today_pnl += day_pnl
        holdings.append({
            "symbol": h.get("symbol"), "name": h.get("name"), "code": h.get("code"),
            "action": h.get("action"), "action_label": h.get("action_label"),
            "detail": h.get("action_detail"), "change_pct": chg,
            "today_pnl": round(day_pnl, 2),
            "composite": h.get("composite"), "stance": h.get("stance"),
            "reason": h.get("reason"), "stop": h.get("stop"),
            "pnl_pct": h.get("pnl_pct"), "price": h.get("price"),
            "cost": h.get("cost"), "market_value_wan": h.get("market_value_wan"),
            **_stock_extra(results.get(h.get("symbol"))),
        })
    watch = []
    for w in brief.get("watchlist") or []:
        row = dict(w)
        row.setdefault("detail", row.get("action_detail") or "")
        row.update(_stock_extra(results.get(row.get("symbol"))))
        watch.append(row)
    pick = brief.get("new_pick") or {}
    idx = payload.get("index") or {}
    summary = brief.get("summary") or ""
    ups = sum(1 for h in holdings if (h.get("change_pct") or 0) > 0)
    downs = sum(1 for h in holdings if (h.get("change_pct") or 0) < 0)
    best = max(holdings, key=lambda x: x.get("change_pct") or -999, default=None)
    worst = min(holdings, key=lambda x: x.get("change_pct") or 999, default=None)
    review = (
        f"今日持仓 {len(holdings)} 只：上涨 {ups}、下跌 {downs}，"
        f"持仓当日估算盈亏 {today_pnl:+.0f} 元。"
        + (f" 最强 {best['name']} {(best.get('change_pct') or 0):+.2f}%；" if best else "")
        + (f" 最弱 {worst['name']} {(worst.get('change_pct') or 0):+.2f}%。" if worst else "")
    )
    return {
        "date": str(payload.get("generated_at") or datetime.now().isoformat())[:10],
        "generated_at": payload.get("generated_at") or datetime.now().isoformat(timespec="seconds"),
        "session": session,
        "title": f"{session}分析",
        "market": {"close": idx.get("close"), "change_pct": idx.get("change_pct"),
                   "ret20": idx.get("ret20"), "dd60": idx.get("dd60")},
        "market_context": payload.get("market_context") or {},
        "market_review": _market_review(payload),
        "auction": payload.get("auction") or [],
        "summary": summary,
        "review": review,
        "today_pnl": round(today_pnl, 2),
        "holdings": holdings,
        "watchlist": watch,
        "new_pick": pick,
        "next_day": summary,
        "no_pick_reason": brief.get("no_pick_reason") or "",
    }


def write(payload: dict, session: str = "手动") -> dict:
    if not payload.get("market_context"):
        try:
            from .session_analysis import _market_context
            payload = dict(payload)
            payload["market_context"] = _market_context(session)
        except Exception:  # noqa: BLE001
            pass
    data = build(payload, session=session)
    LATEST.write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8")
    try:
        (HISTORY_DIR / f"{data['date']}_{session}.json").write_text(
            json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8"
        )
    except Exception:  # noqa: BLE001
        pass
    lines = [
        f"# {data['title']} {data['date']}", "",
        f"- 市场：{data['market'].get('close')}（{data['market'].get('change_pct')}%）",
        f"- {data['review']}", "", "## 今日持仓", "",
    ]
    for h in data["holdings"]:
        lines.append(f"- {h['name']}（{h['code']}）：{h['action_label']}｜当日 {h.get('change_pct')}%｜{h.get('detail')}")
    lines += ["", "## 明日/下一步建议", "", data.get("next_day") or "—", ""]
    if data.get("watchlist"):
        lines += ["## 自选", ""]
        for w in data["watchlist"]:
            lines.append(f"- {w['name']}：{w['action_label']}｜{w.get('detail')}")
    (REPORT_DIR / f"review_{data['date']}_{session}.md").write_text("\n".join(lines), encoding="utf-8")
    return data


def _enrich(data: dict) -> dict:
    if not data.get("market_review"):
        data = dict(data)
        data["market_review"] = _market_review(data)
    return data


def load_latest() -> dict | None:
    if not LATEST.exists():
        return None
    try:
        return _enrich(json.loads(LATEST.read_text(encoding="utf-8")))
    except Exception:  # noqa: BLE001
        return None


def list_reviews(limit: int = 30) -> list[dict]:
    items = []
    for p in HISTORY_DIR.glob("*.json"):
        try:
            d = json.loads(p.read_text(encoding="utf-8"))
            if d.get("date"):
                items.append(_enrich(d))
        except Exception:  # noqa: BLE001
            continue
    items.sort(key=lambda x: (x.get("date", ""), x.get("generated_at", "")), reverse=True)
    return items[:max(1, min(100, int(limit)))]


def _run_now(config_path: str, session: str) -> None:
    if session in ("集合竞价", "午间", "尾盘"):
        from .session_analysis import run_session
        write(run_session(config_path, session, offline=False), session=session)
        return
    from .config import load_config
    from .service import bundle_payload, run_daily

    cfg = load_config(config_path)
    bundle = run_daily(cfg, cfg.profile, offline=False, rounds=2, llm=None,
                       use_strategy=cfg.selection.use_strategy)
    write(bundle_payload(bundle), session=session)


def _state() -> dict:
    try:
        return json.loads(SCHEDULE_STATE.read_text(encoding="utf-8"))
    except Exception:  # noqa: BLE001
        return {}


def _save_state(d: dict) -> None:
    SCHEDULE_STATE.parent.mkdir(parents=True, exist_ok=True)
    SCHEDULE_STATE.write_text(json.dumps(d, ensure_ascii=False), encoding="utf-8")


def start_scheduler(config_path: str) -> threading.Thread:
    """Run enabled schedule slots on weekdays, once per slot per day.

    Default slots: 09:25 auction, 11:35 midday, 15:35 close.  A slot is
    considered due if the app is running within 30 minutes after its time.
    """
    def loop():
        attempts: dict[str, float] = {}
        while True:
            try:
                from .config import load_config
                cfg = load_config(config_path)
                if not cfg.schedule_enabled:
                    time.sleep(30)
                    continue
                now = datetime.now()
                if now.weekday() >= 5:
                    time.sleep(30)
                    continue
                state = _state()
                today = now.strftime("%Y-%m-%d")
                done = set(state.get(today, []))
                hm = now.strftime("%H:%M")
                for raw in cfg.schedule_times:
                    t = str(raw).strip()
                    if len(t) != 5 or ":" not in t:
                        continue
                    try:
                        th, tm = [int(x) for x in t.split(":")]
                    except ValueError:
                        continue
                    slot = datetime(now.year, now.month, now.day, th, tm)
                    key = f"{today} {t}"
                    if t in done:
                        continue
                    if not (slot <= now <= slot + timedelta(minutes=30)):
                        continue
                    if time.time() - attempts.get(key, 0) < 600:
                        continue
                    attempts[key] = time.time()
                    _run_now(config_path, session_label(slot))
                    done.add(t)
                    state[today] = sorted(done)
                    _save_state(state)
            except Exception:
                traceback.print_exc()
            time.sleep(20)

    t = threading.Thread(target=loop, name="session-scheduler", daemon=True)
    t.start()
    return t
