import unittest

from stocklab.decision import build_decision


def stock(stance="BUY_HALF", price=10.0, entry_high=10.5, stop=9.0):
    return {
        "stance": stance,
        "composite": 66.0,
        "price": price,
        "entry_low": 9.8,
        "entry_high": entry_high,
        "stop": stop,
    }


def strategy_payload(in_pos=False, latest=None, name="测试策略"):
    return {
        "strategy": {"id": "s_test", "name": name, "template": "trend"},
        "in_pos": in_pos,
        "latest": latest or {"type": "S", "date": "2026-04-28", "price": 57.63,
                             "reason": "持有满 120 日"},
    }


class DecisionTest(unittest.TestCase):
    def test_no_strategy_research_buy(self):
        d = build_decision(stock(), None, None, current_price=10.0)
        self.assertEqual(d["action"], "买入")
        self.assertEqual(d["owner"], "研究")
        self.assertFalse(d["conflict"])

    def test_no_strategy_above_entry_waits_pullback(self):
        d = build_decision(stock(), None, None, current_price=11.0)
        self.assertEqual(d["action"], "等回踩")

    def test_active_strategy_empty_waits_for_b(self):
        d = build_decision(stock(), strategy_payload(False), None, current_price=10.0)
        self.assertEqual(d["action"], "等待 B")
        self.assertEqual(d["owner"], "策略")
        self.assertTrue(d["conflict"])
        self.assertIn("研究结论偏多", d["conflict_note"])

    def test_active_strategy_holding_and_held(self):
        d = build_decision(stock(), strategy_payload(True), {"quantity": 100}, current_price=10.0)
        self.assertEqual(d["action"], "持有")
        self.assertEqual(d["strategy"]["state"], "持仓")

    def test_active_strategy_empty_but_account_held(self):
        d = build_decision(stock(), strategy_payload(False), {"quantity": 100}, current_price=10.0)
        self.assertEqual(d["action"], "减仓")
        self.assertTrue(d["conflict"])
        self.assertIn("账户仍持有", d["conflict_note"])

    def test_stop_break_wins_over_strategy(self):
        d = build_decision(stock(stop=9.0), strategy_payload(True), {"quantity": 100}, current_price=8.5)
        self.assertEqual(d["action"], "清仓")
        self.assertEqual(d["owner"], "风控")

    def test_no_report_is_pending(self):
        d = build_decision(None, None, None)
        self.assertEqual(d["action"], "待分析")
        self.assertEqual(d["owner"], "—")

    def test_no_strategy_held_avoid(self):
        d = build_decision(stock("AVOID"), None, {"quantity": 100}, current_price=10.0)
        self.assertEqual(d["action"], "清仓")
        self.assertEqual(d["owner"], "研究")

    def test_strategy_holds_but_account_empty(self):
        d = build_decision(stock(), strategy_payload(True), None, current_price=10.0)
        self.assertEqual(d["action"], "观察")
        self.assertTrue(d["conflict"])


if __name__ == "__main__":
    unittest.main()
