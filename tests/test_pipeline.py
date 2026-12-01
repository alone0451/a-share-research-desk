import unittest
from types import SimpleNamespace

import numpy as np
import pandas as pd

from stocklab.agents import Debate, ResearchPipeline
from stocklab.config import load_config
from stocklab.indicators import snapshot

CFG = load_config()


def make_snapshot(price=15.0):
    n = 120
    close = pd.Series(np.linspace(10, price, n))
    bars = pd.DataFrame({
        "date": pd.date_range("2025-01-01", periods=n),
        "open": close - 0.1,
        "high": close + 0.2,
        "low": close - 0.2,
        "close": close,
        "volume": np.full(n, 1_000_000.0),
    })
    q = SimpleNamespace(price=price, change_pct=1.0, pe=12.0, pb=1.3,
                        total_cap=1000.0, turnover=2.0, volume_ratio=1.1)
    return snapshot(bars, "sh600900", "长江电力", None, q)


class TestPipeline(unittest.TestCase):
    def test_pipeline_outputs_decision(self):
        s = make_snapshot()
        p = CFG.universe["sh600900"]
        res = ResearchPipeline(CFG).run(s, p, target_wan=5.0)
        self.assertGreaterEqual(res.composite, 0)
        self.assertLessEqual(res.composite, 100)
        self.assertIn(res.stance, {"BUY", "BUY_HALF", "HOLD", "AVOID"})
        pr = res.proposal
        self.assertLessEqual(pr.entry_low, pr.entry_high)
        self.assertLess(pr.stop, pr.entry_low)
        self.assertGreater(pr.tp1, pr.stop)
        self.assertGreater(pr.tp2, pr.tp1)
        self.assertGreaterEqual(pr.position_wan, 0)
        self.assertLessEqual(pr.position_wan, 6.0)
        self.assertIsInstance(res.risk_flags, list)
        self.assertIsNotNone(res.memo)
        self.assertIsNotNone(res.risk_decision)
        self.assertEqual(len(res.risk_decision.votes), 3)
        self.assertLessEqual(res.risk_decision.final_position_wan, 6.0)
        self.assertTrue(res.research_stance)

    def test_debate_rounds(self):
        s = make_snapshot()
        p = CFG.universe["sh600900"]
        res = ResearchPipeline(CFG).run(s, p)
        d2 = Debate(); d2.build(res, rounds=2)
        self.assertEqual(len(d2.transcript), 4)
        self.assertIsNotNone(d2.verdict)
        self.assertIn(d2.verdict.winner, {"bull", "bear", "draw"})
        self.assertTrue(d2.verdict.summary)
        self.assertTrue(d2.verdict.impact)
        d3 = Debate(); d3.build(res, rounds=3)
        self.assertEqual(len(d3.transcript), 6)


if __name__ == "__main__":
    unittest.main()
