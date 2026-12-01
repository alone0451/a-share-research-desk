import unittest

from stocklab.ask import _trade_calc
from stocklab.config import load_config, PositionConfig


class TradeCalcTest(unittest.TestCase):
    def setUp(self):
        self.cfg = load_config()
        self.cfg.portfolio.positions["sz000651"] = PositionConfig(quantity=1200, cost=39.47)

    def test_sell_average_and_diluted(self):
        text = _trade_calc("40.5 卖出 300 股，成本会变成多少？", "sz000651", self.cfg)
        self.assertIn("剩余 900 股", text)
        self.assertIn("39.47", text)
        self.assertIn("39.13", text)
        self.assertIn("+309.00", text)

    def test_sell_needs_price(self):
        text = _trade_calc("卖出 300 股，成本会变成多少？", "sz000651", self.cfg)
        self.assertIn("成交价格", text)

    def test_buy(self):
        text = _trade_calc("40 买入 300 股", "sz000651", self.cfg)
        self.assertIn("1500", text)
        self.assertIn("39.58", text)


if __name__ == "__main__":
    unittest.main()
