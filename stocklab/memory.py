"""Decision memory: store each research decision and review it after N days.

The review uses the price *after* the decision date (from daily bars), never
future data at decision time.  It records both the absolute forward return and
the return versus a benchmark (default CSI 300), then writes a short reflection.

This is the "reflect on what happened" loop from TradingAgents, implemented with
SQLite so it survives restarts.
"""
from __future__ import annotations

import json
import sqlite3
from dataclasses import asdict
from datetime import datetime
from pathlib import Path

from .config import MemoryConfig
from .data import fetch_bars

ROOT = Path(__file__).resolve().parent.parent


class MemoryStore:
    def __init__(self, cfg: MemoryConfig) -> None:
        self.cfg = cfg
        p = Path(cfg.db_path)
        if not p.is_absolute():
            p = ROOT / p
        p.parent.mkdir(parents=True, exist_ok=True)
        self.path = p
        self._init()

    def _conn(self) -> sqlite3.Connection:
        conn = sqlite3.connect(self.path)
        conn.row_factory = sqlite3.Row
        return conn

    def _init(self) -> None:
        with self._conn() as conn:
            conn.execute(
                """
                CREATE TABLE IF NOT EXISTS decisions (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    date TEXT NOT NULL,
                    symbol TEXT NOT NULL,
                    name TEXT,
                    composite REAL,
                    stance TEXT,
                    price REAL,
                    entry_low REAL,
                    entry_high REAL,
                    stop REAL,
                    tp1 REAL,
                    tp2 REAL,
                    position_wan REAL,
                    target_wan REAL,
                    reasons TEXT,
                    source TEXT,
                    created_at TEXT,
                    reviewed_at TEXT,
                    fwd_return REAL,
                    hit INTEGER,
                    UNIQUE(date, symbol)
                )
                """
            )
            cols = {r["name"] for r in conn.execute("PRAGMA table_info(decisions)")}
            for name, typ in {
                "benchmark_symbol": "TEXT",
                "benchmark_return": "REAL",
                "alpha": "REAL",
                "reflection": "TEXT",
                "memo": "TEXT",
                "risk_decision": "TEXT",
            }.items():
                if name not in cols:
                    conn.execute(f"ALTER TABLE decisions ADD COLUMN {name} {typ}")

    # ---------------------------------------------------------------- save
    def save(self, result, source: str = "default") -> None:
        s, p = result.snapshot, result.proposal
        memo = getattr(result, "memo", None)
        risk = getattr(result, "risk_decision", None)
        if memo is not None:
            reasons = {
                "bull": list(memo.catalysts)[:3],
                "bear": list(memo.risks)[:3],
                "rationale": result.rationale,
            }
        else:
            reasons = {
                "bull": result.reports["技术面"].positives[:2] + result.reports["基本面"].positives[:2],
                "bear": result.reports["技术面"].negatives[:2] + result.reports["基本面"].negatives[:2],
                "rationale": result.rationale,
            }
        with self._conn() as conn:
            conn.execute(
                """
                INSERT INTO decisions
                (date, symbol, name, composite, stance, price, entry_low, entry_high,
                 stop, tp1, tp2, position_wan, target_wan, reasons, source, created_at,
                 benchmark_symbol, memo, risk_decision)
                VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)
                ON CONFLICT(date, symbol) DO UPDATE SET
                    composite=excluded.composite, stance=excluded.stance, price=excluded.price,
                    entry_low=excluded.entry_low, entry_high=excluded.entry_high,
                    stop=excluded.stop, tp1=excluded.tp1, tp2=excluded.tp2,
                    position_wan=excluded.position_wan, target_wan=excluded.target_wan,
                    reasons=excluded.reasons, source=excluded.source,
                    created_at=excluded.created_at, benchmark_symbol=excluded.benchmark_symbol,
                    memo=excluded.memo, risk_decision=excluded.risk_decision
                """,
                (
                    s.date, s.symbol, s.name, result.composite, result.stance, s.close,
                    p.entry_low, p.entry_high, p.stop, p.tp1, p.tp2,
                    p.position_wan, result.target_wan,
                    json.dumps(reasons, ensure_ascii=False), source,
                    datetime.now().isoformat(timespec="seconds"),
                    self.cfg.benchmark,
                    json.dumps(memo.to_dict(), ensure_ascii=False) if memo is not None else None,
                    json.dumps(asdict(risk), ensure_ascii=False) if risk is not None else None,
                ),
            )

    # ---------------------------------------------------------------- read
    def list(self, limit: int = 30) -> list[dict]:
        with self._conn() as conn:
            rows = conn.execute(
                "SELECT * FROM decisions ORDER BY date DESC, id DESC LIMIT ?", (limit,)
            ).fetchall()
        return [dict(r) for r in rows]

    def pending_count(self) -> int:
        with self._conn() as conn:
            row = conn.execute(
                "SELECT COUNT(*) AS n FROM decisions WHERE reviewed_at IS NULL"
            ).fetchone()
        return int(row["n"]) if row else 0

    def pending(self) -> list[dict]:
        with self._conn() as conn:
            rows = conn.execute(
                "SELECT * FROM decisions WHERE reviewed_at IS NULL ORDER BY date ASC"
            ).fetchall()
        return [dict(r) for r in rows]

    # ---------------------------------------------------------------- review
    def _benchmark(self, offline: bool):
        try:
            bars = fetch_bars(self.cfg.benchmark, days=520, use_cache=True, offline=offline)
            bars = bars.sort_values("date").reset_index(drop=True)
            return bars, [str(d.date()) for d in bars["date"]]
        except Exception:  # noqa: BLE001
            return None, []

    @staticmethod
    def _reflect(row: dict, fwd: float | None, bench: float | None,
                 alpha: float | None, hit: int | None) -> str:
        parts = []
        if fwd is not None:
            parts.append(f"20日 {fwd * 100:+.1f}%")
        if bench is not None:
            parts.append(f"基准 {bench * 100:+.1f}%")
        if alpha is not None:
            parts.append(f"Alpha {alpha * 100:+.1f}%")
        if hit == 1:
            verdict = "命中"
        elif hit == 0:
            verdict = "未命中"
        else:
            verdict = "不判定"
        text = "；".join(parts) + f"；结论 {row['stance']}，{verdict}。"
        try:
            reasons = json.loads(row.get("reasons") or "{}")
        except Exception:  # noqa: BLE001
            reasons = {}
        bears = reasons.get("bear") or []
        bulls = reasons.get("bull") or []
        if hit == 0 and bears:
            text += f" 事后看，空头提示的「{bears[0]}」更接近实际。"
        elif hit == 1 and bulls:
            text += f" 主要支撑来自「{bulls[0]}」。"
        return text

    def review_all(self, horizon_days: int = 20, offline: bool = False) -> list[dict]:
        reviewed = []
        bench_bars, bench_dates = self._benchmark(offline)
        for row in self.pending():
            try:
                bars = fetch_bars(row["symbol"], days=520, use_cache=True, offline=offline)
            except Exception:  # noqa: BLE001
                continue
            bars = bars.sort_values("date").reset_index(drop=True)
            dates = [str(d.date()) for d in bars["date"]]
            if row["date"] not in dates:
                continue
            i = dates.index(row["date"])
            j = i + horizon_days
            if j >= len(bars):
                continue  # not matured yet
            fwd = float(bars["close"].iloc[j]) / float(row["price"]) - 1 if row["price"] else None

            bench = None
            if bench_bars is not None and row["date"] in bench_dates:
                bi = bench_dates.index(row["date"])
                bj = bi + horizon_days
                if bj < len(bench_bars):
                    b0 = float(bench_bars["close"].iloc[bi])
                    b1 = float(bench_bars["close"].iloc[bj])
                    if b0:
                        bench = b1 / b0 - 1
            alpha = (fwd - bench) if (fwd is not None and bench is not None) else None

            hit = None
            if fwd is not None:
                if row["stance"] in ("BUY", "BUY_HALF"):
                    hit = 1 if ((alpha if alpha is not None else fwd) > 0) else 0
                elif row["stance"] == "AVOID":
                    hit = 1 if ((alpha if alpha is not None else fwd) < 0) else 0

            reflection = self._reflect(row, fwd, bench, alpha, hit)
            with self._conn() as conn:
                conn.execute(
                    """UPDATE decisions
                       SET reviewed_at=?, fwd_return=?, benchmark_return=?, alpha=?,
                           hit=?, reflection=?
                       WHERE id=?""",
                    (datetime.now().isoformat(timespec="seconds"), fwd, bench, alpha,
                     hit, reflection, row["id"]),
                )
            row.update({"fwd_return": fwd, "benchmark_return": bench,
                        "alpha": alpha, "hit": hit, "reflection": reflection})
            reviewed.append(row)
        return reviewed

    def stats(self) -> list[dict]:
        with self._conn() as conn:
            rows = conn.execute(
                """
                SELECT stance, COUNT(*) AS n,
                       AVG(fwd_return) AS avg_fwd,
                       AVG(alpha) AS avg_alpha,
                       SUM(CASE WHEN hit IS NOT NULL THEN 1 ELSE 0 END) AS judged,
                       SUM(CASE WHEN hit=1 THEN 1 ELSE 0 END) AS wins,
                       SUM(CASE WHEN alpha IS NOT NULL
                                  AND stance IN ('BUY','BUY_HALF','AVOID')
                                THEN 1 ELSE 0 END) AS alpha_judged,
                       SUM(CASE WHEN (stance IN ('BUY','BUY_HALF') AND alpha>0)
                                  OR (stance='AVOID' AND alpha<0)
                                THEN 1 ELSE 0 END) AS alpha_wins
                FROM decisions
                WHERE reviewed_at IS NOT NULL
                GROUP BY stance
                """
            ).fetchall()
        out = []
        for r in rows:
            d = dict(r)
            d["hit_rate"] = (d["wins"] / d["judged"]) if d["judged"] else None
            d["alpha_hit_rate"] = (d["alpha_wins"] / d["alpha_judged"]) if d["alpha_judged"] else None
            out.append(d)
        return out
