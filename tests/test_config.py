import unittest

from stocklab.config import load_config


class TestConfig(unittest.TestCase):
    def test_default_is_general(self):
        cfg = load_config()
        self.assertEqual(len(cfg.universe), 12)
        self.assertEqual(cfg.portfolio.holdings, {})
        self.assertEqual(cfg.portfolio.capital_wan, 100.0)

    def test_personal_example_is_clean(self):
        cfg = load_config("config/personal.example.json")
        self.assertEqual(len(cfg.active_symbols), 12)
        self.assertEqual(cfg.portfolio.holdings, {})
        self.assertEqual(cfg.portfolio.capital_wan, 0.0)
        self.assertEqual(cfg.watchlist, [])
        self.assertFalse(cfg.setup_completed)


if __name__ == "__main__":
    unittest.main()
