import unittest
from types import SimpleNamespace

from stocklab.brief import _new_pick
from stocklab.config import load_config
from stocklab.strategy import apply_profile, get_profile


class TestBrief(unittest.TestCase):
    def test_profiles_change_thresholds_and_cap(self):
        cfg = load_config()
        c, p = apply_profile(cfg, "conservative", 3)
        self.assertEqual(p.label, "稳健")
        self.assertEqual(c.scoring.thresholds["BUY"], 72.0)
        self.assertEqual(c.risk.max_position_wan, 3.0)
        self.assertEqual(p.screen.max_pe, 25)

    def test_new_pick_in_buy_zone_is_actionable(self):
        s = SimpleNamespace(symbol="sh600000", name="测试", close=9.7, ma20=9.5, rsi14=50)
        prop = SimpleNamespace(position_wan=3, entry_low=9.5, entry_high=10.0,
                               stop=9.0, tp1=11.0)
        r = SimpleNamespace(
            snapshot=s, proposal=prop, stance="BUY_HALF", risk_decision=None,
            composite=65, memo=SimpleNamespace(summary="测试简报"), rationale="测试",
        )
        cfg = load_config()
        cfg.portfolio.cash_wan = 4
        pick, reason = _new_pick([r], cfg, get_profile("balanced"), 4, set())
        self.assertTrue(pick.has_pick)
        self.assertEqual(pick.action, "BUY")
        self.assertIn("半仓", pick.action_label)
        self.assertLessEqual(pick.position_wan, 4)


if __name__ == "__main__":
    unittest.main()
