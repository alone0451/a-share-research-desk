import unittest
from dataclasses import replace
from types import SimpleNamespace

import numpy as np
import pandas as pd

from stocklab.agents import Debate, ResearchPipeline
from stocklab.config import load_config
from stocklab.indicators import snapshot
from stocklab.llm import LLMClient
from stocklab.news import NewsItem, classify, classify_event, news_score


class TestLLMNews(unittest.TestCase):
    def test_classify(self):
        self.assertEqual(classify("公司回购股份"), 2)
        self.assertEqual(classify("股东减持公告"), -2)
        self.assertEqual(classify("董事会决议"), 0)
        self.assertEqual(classify_event("关于回购公司股份的公告"), "回购")
        self.assertEqual(classify_event("股东减持计划"), "减持")

    def test_news_score_cap(self):
        items = [NewsItem("2026-01-01", "回购", score=2) for _ in range(10)]
        self.assertEqual(news_score(items), 10)

    def test_mock_llm_debate(self):
        cfg = load_config()
        cfg.llm = replace(cfg.llm, provider="mock", enabled=True)
        client = LLMClient(cfg.llm)
        self.assertTrue(client.enabled)

        n = 120
        close = pd.Series(np.linspace(10, 15, n))
        bars = pd.DataFrame({
            "date": pd.date_range("2025-01-01", periods=n),
            "open": close - 0.1, "high": close + 0.2, "low": close - 0.2,
            "close": close, "volume": np.full(n, 1_000_000.0),
        })
        q = SimpleNamespace(price=15.0, change_pct=1.0, pe=12.0, pb=1.3,
                            total_cap=1000.0, turnover=2.0, volume_ratio=1.1)
        s = snapshot(bars, "sh600900", "长江电力", None, q)
        res = ResearchPipeline(cfg).run(s, cfg.universe["sh600900"], 5.0)
        d = Debate(); d.build(res, rounds=2, llm=client)
        self.assertTrue(any(sp.source == "llm" for sp in d.transcript))


if __name__ == "__main__":
    unittest.main()
