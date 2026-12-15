from unittest.mock import patch
from fixture_data import FixtureCase
import server
import ths_history


class ReplaySources(FixtureCase):
    def test_decode_and_reject_corrupt_history(self):
        block=dict(start='20251231',dates='1231,0105',volumn='300,500',priceFactor=100,
                   price='-5,4,10,3,100,2,9,4',total=2,sortYear=[[2025,1],[2026,1]])
        self.assertEqual(ths_history.decode(block)[1],['2026-01-05',1.02,1.04,1.09,1,500])
        for changes in (dict(volumn='3'),dict(priceFactor=0),dict(dates='1231,0231'),dict(price='5,4,1,3,100,2,9,4')):
            with self.assertRaises(ValueError):ths_history.decode(dict(block,**changes))

    def test_ths_only_when_recent_prices_match(self):
        # FixtureCase isolates public services. Exercise the actual fallback explicitly.
        rows=server.bars('sh600000')
        raw=[[r[k] for k in ('date','open','close','high','low','volume')] for r in rows]
        with patch.object(server,'sina_adjusted',side_effect=OSError),patch.object(server,'query',side_effect=OSError),patch.object(ths_history,'adjusted',return_value=raw):
            notes=[]
            fallback=self.original
            raw[3][4]=0
            self.assertEqual(fallback('sh600000',rows[-90:],lambda a:len(a)>600,notes=notes),rows[4:])
            self.assertIn('零或负值',''.join(notes))
            raw[-2][2]+=.04
            self.assertIsNone(fallback('sh600000',rows[-90:],lambda a:len(a)>600,notes=notes))
            self.assertIn('最近三个交易日',''.join(notes))

    def setUp(self):
        self.original=server.research_history_fallback
        super().setUp()

    def test_distinct_reasons(self):
        symbol='sh600000'
        rows=server.bars(symbol)
        args=dict(symbol=symbol,days='10y')
        with patch.object(server.history_evidence,'records',return_value={'600000':rows[0]['date']}),patch.object(server,'prior_page',side_effect=AssertionError):
            with self.assertRaisesRegex(ValueError,'上市时间不足.*'+rows[0]['date']):
                server.dispatch('/api/compare',args)
        with patch.object(server,'bars',return_value=rows[-78:]),patch.object(server,'prior_page',side_effect=TimeoutError):
            with self.assertRaisesRegex(ValueError,'策略预热不足.*18 根.*还差 12 根。.*\\n腾讯请求超时'):
                server.dispatch('/api/compare',dict(symbol=symbol,days=60))
