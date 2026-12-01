"""Optional LLM client.

The LLM only writes the *narrative* of the bull/bear debate.  The decision
(score, stance, entry, stop, size) stays rule-based and deterministic, so a
hallucinated sentence cannot silently change the position.

Key resolution (first hit wins):
  1. env var named by `llm.api_key_env` (e.g. DEEPSEEK_API_KEY)
  2. provider default env (DEEPSEEK_API_KEY / OPENAI_API_KEY)
  3. `config/llm.local.json`  -> {"api_key": "<your-api-key>", "base_url": "...", "model": "..."}
  4. `.env` file in the project root

Supported providers: any OpenAI-compatible chat/completions endpoint.
`provider: "mock"` returns a deterministic string for tests.
"""
from __future__ import annotations

import json
import os
import time
import urllib.error
import urllib.request
from pathlib import Path
from typing import TYPE_CHECKING

from .config import LLMConfig

if TYPE_CHECKING:  # pragma: no cover
    from .agents import ResearchResult

ROOT = Path(__file__).resolve().parent.parent


def _read_json_key(path: Path) -> str:
    if not path.exists():
        return ""
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
        return str(data.get("api_key", "")).strip()
    except Exception:  # noqa: BLE001
        return ""


def _read_dotenv(path: Path, name: str) -> str:
    if not path.exists():
        return ""
    try:
        for line in path.read_text(encoding="utf-8").splitlines():
            line = line.strip()
            if not line or line.startswith("#") or "=" not in line:
                continue
            k, v = line.split("=", 1)
            if k.strip() == name:
                return v.strip().strip('"').strip("'")
    except Exception:  # noqa: BLE001
        return ""
    return ""


def resolve_key(cfg: LLMConfig) -> str:
    key = os.getenv(cfg.api_key_env, "").strip()
    if not key:
        fallback = "OPENAI_API_KEY" if cfg.provider == "openai" else "DEEPSEEK_API_KEY"
        key = os.getenv(fallback, "").strip()
    if not key:
        p = Path(cfg.api_key_file)
        if not p.is_absolute():
            p = ROOT / p
        key = _read_json_key(p)
    if not key:
        key = _read_dotenv(ROOT / ".env", cfg.api_key_env)
    return key


class LLMClient:
    def __init__(self, cfg: LLMConfig) -> None:
        self.cfg = cfg
        self.key = resolve_key(cfg)
        self.calls = 0
        self.last_error: str | None = None

    @property
    def enabled(self) -> bool:
        return bool(self.cfg.enabled and (self.cfg.provider == "mock" or self.key))

    @property
    def remaining(self) -> int:
        return max(0, self.cfg.max_calls - self.calls)

    def chat(self, system: str, user: str, temperature: float | None = None) -> str | None:
        if self.cfg.provider == "mock":
            self.calls += 1
            return "[MOCK-LLM] " + user.replace("\n", " ")[:240]
        if not self.key:
            self.last_error = "missing api key"
            return None
        if self.calls >= self.cfg.max_calls:
            self.last_error = f"max_calls({self.cfg.max_calls}) reached"
            return None

        url = self.cfg.base_url.rstrip("/") + "/chat/completions"
        payload = {
            "model": self.cfg.model,
            "messages": [
                {"role": "system", "content": system},
                {"role": "user", "content": user},
            ],
            "temperature": self.cfg.temperature if temperature is None else temperature,
        }
        req = urllib.request.Request(
            url,
            data=json.dumps(payload).encode("utf-8"),
            headers={
                "Content-Type": "application/json",
                "Authorization": f"Bearer {self.key}",
            },
        )
        self.calls += 1
        try:
            raw = urllib.request.urlopen(req, timeout=self.cfg.timeout).read().decode("utf-8", "ignore")
            data = json.loads(raw)
            out = data["choices"][0]["message"]["content"].strip()
            try:
                from .usage import record as record_usage
                record_usage(data.get("usage"))
            except Exception:  # noqa: BLE001
                pass
            self.last_error = None
            return out
        except urllib.error.HTTPError as exc:
            try:
                body = exc.read().decode("utf-8", "ignore")
            except Exception:  # noqa: BLE001
                body = str(exc)
            self.last_error = f"HTTP {exc.code}: {body[:300]}"
            return None
        except Exception as exc:  # noqa: BLE001
            self.last_error = f"{type(exc).__name__}: {exc}"
            return None

    def ping(self) -> tuple[bool, str, float]:
        t0 = time.time()
        out = self.chat("你是连通性测试助手。", "只回复两个字符：OK", temperature=0)
        return bool(out), (out or self.last_error or "unknown"), time.time() - t0

    def research_memo(self, s, p, fund, news, reports) -> str | None:
        """LLM rewrite of the Research Agent summary.  Data stays rule-based."""
        if not self.enabled:
            return None
        fin = "无最新财报"
        if fund is not None:
            fin = (
                f"{fund.report_type}（{fund.report_date}）：营收同比 "
                f"{fund.revenue_growth if fund.revenue_growth is not None else '—'}%，"
                f"归母净利同比 {fund.profit_growth if fund.profit_growth is not None else '—'}%，"
                f"ROE {fund.roe if fund.roe is not None else '—'}%，"
                f"负债率 {fund.debt_ratio if fund.debt_ratio is not None else '—'}%"
            )
        news_txt = "；".join(n.title for n in (news or [])[:3]) or "无"
        system = (
            "你是A股研究助理。只基于给定数据写4-6条中文要点，覆盖估值、增长、"
            "护城河/盈利质量、催化、风险；不要预测具体价格，不要给买入/卖出指令，"
            "不要编造数据；数据不足时明确说“无法验证”。"
        )
        user = (
            f"股票：{s.name}（{s.symbol}），现价 {s.close:.2f}，PE {s.pe}，PB {s.pb}。\n"
            f"财报：{fin}。\n"
            f"公告：{news_txt}。\n"
            f"人工画像：护城河 {p.moat}/5，估值 {p.valuation}/5，股息 {p.dividend}/5，风险 {p.risk}/5。\n"
            f"技术：MA20 {s.ma20:.2f}，MA60 {s.ma60:.2f}，RSI14 {s.rsi14:.1f}，ATR {s.atr_pct*100:.1f}%。"
        )
        return self.chat(system, user, temperature=0.2)

    def debate(self, result: "ResearchResult", side: str, round_no: int) -> str | None:
        s = result.snapshot
        p = result.profile
        stance = "多头" if side == "bull" else "空头"
        evidence = result.reports
        pos: list[str] = []
        neg: list[str] = []
        for rep in evidence.values():
            pos += rep.positives[:2]
            neg += rep.negatives[:2]
        angles = ("估值、技术位置、波动/回撤、研究缺失" if side == "bear"
                  else "趋势、估值、股息/现金流、相对强弱")
        system = (
            f"你是A股研究团队的{stance}研究员。只基于给定证据，从{angles}四个角度"
            f"用至少3条中文要点表达{stance}逻辑；"
            "不要预测具体价格，不要给出买入/卖出指令，不要编造数据。"
        )

        def num(x, fmt=".1f"):
            return format(x, fmt) if (x is not None and x == x) else "—"

        user = (
            f"股票：{s.name}（{s.symbol}），现价 {s.close:.2f}，"
            f"综合分 {result.composite:.1f}，结论 {result.stance}。\n"
            f"技术指标：MA20 {num(s.ma20, '.2f')}，MA60 {num(s.ma60, '.2f')}，"
            f"RSI14 {num(s.rsi14)}，ATR {num(s.atr_pct * 100)}%，"
            f"PE {num(s.pe)}，PB {num(s.pb)}，20日相对沪深300 {num(s.rs20 * 100, '+.1f')}%。\n"
            f"正面证据：{'；'.join(pos) if pos else '无'}。\n"
            f"负面证据：{'；'.join(neg) if neg else '无'}。\n"
            f"公司逻辑：{'；'.join(p.bull) if side == 'bull' else '；'.join(p.bear)}。\n"
            f"这是第 {round_no} 轮发言。请从{angles}四个角度展开，至少3条，不要重复。"
        )
        return self.chat(system, user)
