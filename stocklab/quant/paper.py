"""Persistent paper-trading ledger (Web + CLI).

It applies the latest quant signal at the latest close; this is a signal
tracking ledger, not an execution simulator.  The UI labels that clearly.
"""
from __future__ import annotations

import json
from dataclasses import dataclass, field
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent.parent
DEFAULT_PATH = ROOT / "data" / "paper" / "account.json"


@dataclass
class PaperAccount:
    cash: float = 1_000_000.0
    initial_cash: float = 1_000_000.0
    positions: dict[str, float] = field(default_factory=dict)
    last_prices: dict[str, float] = field(default_factory=dict)
    transactions: list[dict] = field(default_factory=list)
    history: list[dict] = field(default_factory=list)
    last_date: str = ""
    strategy: dict = field(default_factory=dict)
    path: str = str(DEFAULT_PATH)

    @classmethod
    def load(cls, path: Path | None = None) -> "PaperAccount":
        p = Path(path) if path else DEFAULT_PATH
        if p.exists():
            d = json.loads(p.read_text(encoding="utf-8"))
            return cls(
                cash=float(d.get("cash", 1_000_000.0)),
                initial_cash=float(d.get("initial_cash", d.get("cash", 1_000_000.0))),
                positions={k: float(v) for k, v in d.get("positions", {}).items()},
                last_prices={k: float(v) for k, v in d.get("last_prices", {}).items()},
                transactions=d.get("transactions", []),
                history=d.get("history", []),
                last_date=d.get("last_date", ""),
                strategy=d.get("strategy") if isinstance(d.get("strategy"), dict) else {},
                path=str(p),
            )
        a = cls(path=str(p))
        a.save()
        return a

    def save(self) -> None:
        p = Path(self.path)
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text(json.dumps({
            "cash": self.cash, "initial_cash": self.initial_cash,
            "positions": self.positions, "last_prices": self.last_prices,
            "transactions": self.transactions[-500:],
            "history": self.history[-500:], "last_date": self.last_date,
            "strategy": self.strategy or {},
        }, ensure_ascii=False, indent=2), encoding="utf-8")

    def reset(self, capital: float, keep_strategy: bool = True) -> None:
        self.cash = float(capital)
        self.initial_cash = float(capital)
        self.positions = {}
        self.last_prices = {}
        self.transactions = []
        self.history = []
        self.last_date = ""
        if not keep_strategy:
            self.strategy = {}
        self.save()

    def mark(self, prices: dict[str, float] | None = None) -> float:
        p = prices or self.last_prices
        return self.cash + sum(sh * p.get(s, 0.0) for s, sh in self.positions.items())

    def to_dict(self) -> dict:
        prices = self.last_prices
        rows = []
        total = self.cash
        for s, sh in self.positions.items():
            px = float(prices.get(s, 0.0))
            val = sh * px
            total += val
            rows.append({"symbol": s, "shares": round(sh, 2), "price": round(px, 2),
                         "value": round(val, 2)})
        for r in rows:
            r["weight"] = round(r["value"] / total, 4) if total else 0.0
        rows.sort(key=lambda x: x["value"], reverse=True)
        return {
            "cash": round(self.cash, 2),
            "initial_cash": round(self.initial_cash, 2),
            "value": round(total, 2),
            "pnl": round(total - self.initial_cash, 2),
            "pnl_pct": round((total / self.initial_cash - 1), 4) if self.initial_cash else 0.0,
            "positions": rows,
            "last_date": self.last_date,
            "history": self.history[-120:],
            "transactions": self.transactions[-80:],
            "strategy": self.strategy or {},
        }

    def rebalance(self, targets: list[str], prices: dict[str, float], date: str,
                  cost_buy: float = 0.0008, cost_sell: float = 0.0013,
                  max_weight: float = 0.10) -> dict:
        equity = self.mark(prices)
        for s in list(self.positions):
            p = prices.get(s)
            if not p:
                continue
            sh = self.positions.pop(s)
            fee = sh * p * cost_sell
            self.cash += sh * p - fee
            self.transactions.append({"date": date, "side": "sell", "symbol": s,
                                      "shares": round(sh, 2), "price": round(p, 2),
                                      "fee": round(fee, 2)})
        buy = [s for s in targets if prices.get(s)]
        if buy:
            weight = min(1.0 / len(buy), max_weight)
            for s in buy:
                p = prices[s]
                budget = min(equity * weight, self.cash / max(1, len(buy)))
                sh = budget / (p * (1 + cost_buy))
                fee = sh * p * cost_buy
                self.cash -= sh * p + fee
                self.positions[s] = self.positions.get(s, 0.0) + sh
                self.transactions.append({"date": date, "side": "buy", "symbol": s,
                                          "shares": round(sh, 2), "price": round(p, 2),
                                          "fee": round(fee, 2)})
        self.last_prices.update({s: float(p) for s, p in prices.items()})
        self.last_date = date
        value = self.mark(prices)
        rec = {"date": date, "value": round(value / max(1.0, self.initial_cash), 6),
               "total": round(value, 2), "cash": round(self.cash, 2),
               "holdings": len(self.positions)}
        self.history.append(rec)
        self.save()
        return rec

    def apply_targets(self, targets: list[str], prices: dict[str, float], date: str,
                      cost_buy: float = 0.0008, cost_sell: float = 0.0013,
                      max_weight: float = 0.20) -> dict:
        """Incrementally move to target symbols, without daily full churn.

        - keep positions that remain targets;
        - sell only positions that leave the target set;
        - buy only new targets;
        - repeated updates on the same date are a no-op.
        """
        clean = [s for s in dict.fromkeys(targets) if prices.get(s)]
        if self.history and date and date == self.last_date:
            self.last_prices.update({s: float(p) for s, p in prices.items()})
            self.save()
            rec = dict(self.history[-1])
            rec["skipped"] = True
            return rec
        equity = self.mark(prices)
        for s in list(self.positions):
            if s in clean:
                continue
            p = prices.get(s)
            if not p:
                continue
            sh = self.positions.pop(s)
            fee = sh * p * cost_sell
            self.cash += sh * p - fee
            self.transactions.append({"date": date, "side": "sell", "symbol": s,
                                      "shares": round(sh, 2), "price": round(p, 2),
                                      "fee": round(fee, 2)})
        new = [s for s in clean if s not in self.positions]
        if new and clean:
            weight = min(1.0 / len(clean), max_weight)
            for s in new:
                p = prices.get(s)
                if not p:
                    continue
                budget = min(equity * weight, self.cash / max(1, len(new)))
                if budget <= 0:
                    continue
                sh = budget / (p * (1 + cost_buy))
                fee = sh * p * cost_buy
                self.cash -= sh * p + fee
                self.positions[s] = self.positions.get(s, 0.0) + sh
                self.transactions.append({"date": date, "side": "buy", "symbol": s,
                                          "shares": round(sh, 2), "price": round(p, 2),
                                          "fee": round(fee, 2)})
        self.last_prices.update({s: float(p) for s, p in prices.items()})
        self.last_date = date
        value = self.mark(prices)
        rec = {"date": date, "value": round(value / max(1.0, self.initial_cash), 6),
               "total": round(value, 2), "cash": round(self.cash, 2),
               "holdings": len(self.positions)}
        self.history.append(rec)
        self.save()
        return rec
