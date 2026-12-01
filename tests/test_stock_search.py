import unittest

from stocklab.stock_search import _decode_hint


class StockSearchTest(unittest.TestCase):
    def test_decode_a_share_hint(self):
        raw = r'v_hint="sh~600519~\u8d35\u5dde\u8305\u53f0~gzmt~GP-A^hk~02318~\u4e2d\u56fd\u5e73\u5b89~zgpa~GP"'
        items = _decode_hint(raw)
        self.assertEqual(items[0]["symbol"], "sh600519")
        self.assertEqual(items[0]["name"], "贵州茅台")
        self.assertEqual(items[0]["pinyin"], "gzmt")


if __name__ == "__main__":
    unittest.main()
