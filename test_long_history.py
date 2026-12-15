import tempfile
import unittest
from datetime import date,timedelta
from pathlib import Path
from unittest.mock import patch
import server


class LongHistory(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.allbars=[]
        for i in range(4300):
            day=date(2015,1,1)+timedelta(days=i)
            if day.weekday()<5:
                price=10+i/1000
                cls.allbars.append(dict(date=day.isoformat(),open=price,close=price,high=price,low=price,volume=100))
        cls.symbol='sh601318'
        cls.rule=dict(fast=5,slow=30,weight=20,stop=10)
        cls.account=dict(stocks={cls.symbol:dict(rule='test')},capital=300000,rules={'test':cls.rule})

    def setUp(self):
        tmp=tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        def page(symbol,history):
            end=history[2]['date']
            return [r for r in self.allbars if r['date']<=end][-640:]
        files={'account.json':self.account,'catalog.json':{self.symbol:{'name':'股票'}}}
        for target,options in [('DATA',dict(new=Path(tmp.name))),('bars',dict(return_value=self.allbars[-640:])),
                               ('read',dict(side_effect=files.__getitem__)),('prior_page',dict(side_effect=page))]:
            mock=patch.object(server,target,**options)
            value=mock.start()
            self.addCleanup(mock.stop)
            if target=='prior_page':
                self.fetch=value

    def test_calendar_boundaries(self):
        self.assertEqual(server.cutoff_date('2024-02-29','10y'),'2014-02-28')
        self.assertEqual(server.cutoff_date('2026-08-31','6m'),'2026-02-28')
        for invalid in ['11y','invalid',-1,None]:
            with self.assertRaises(ValueError):
                server.period_value(invalid)

    def test_ten_year_chart_comparison_batch_and_incremental_cache(self):
        b=dict(symbol=self.symbol,days='10y')
        chart=server.dispatch('/api/history',b)
        count=chart['days']
        self.assertFalse(chart['short'])
        self.assertGreater(count,2500)
        self.assertGreater(self.fetch.call_count,2)
        cutoff=server.cutoff_date(chart['end'],'10y')
        self.assertEqual(chart['begin'],next(r['date'] for r in self.allbars if r['date']>cutoff))
        report=server.dispatch('/api/compare',b)['reports'][0]
        self.assertEqual((report['days'],report['warmup']),(count,30))
        batch=server.dispatch('/api/scan',dict(days='10y'))[0]
        self.assertEqual((batch['total'],batch['begin']),(report['total'],report['begin']))
        self.fetch.reset_mock()
        recent=self.allbars[-630:]+[dict(self.allbars[-1],date='2026-12-01')]
        rows,n,short=server.period_history(self.symbol,recent,'10y',30)
        self.assertFalse(short)
        self.assertEqual(rows[-1]['date'],'2026-12-01')
        self.fetch.assert_not_called()
        for period in ['6m','1y','2y','3y','5y','10y']:
            c=server.dispatch('/api/history',dict(symbol='sh000300',days=period))
            self.assertFalse(c['short'])
            self.assertEqual(c['days'],sum(r['date']>server.cutoff_date(c['end'],period) for r in self.allbars))
        self.fetch.assert_not_called()

    def test_short_listing_partial_chart_excluded_from_comparison(self):
        self.fetch.side_effect=lambda symbol,history:history[:3]
        b=dict(symbol=self.symbol,days='10y')
        self.assertTrue(server.dispatch('/api/history',b)['short'])
        with patch.object(server,'research_history_fallback',return_value=None),self.assertRaisesRegex(ValueError,'历史区间不足'):
            server.dispatch('/api/compare',b)

    def test_imported_basis_replaced_as_whole_without_changing_saved_bars(self):
        original=[dict(r,close=r['close']+5,volume=r['volume']*100) for r in self.allbars[-520:]]
        unchanged=[dict(r) for r in original]
        fresh=self.allbars[-640:]+[dict(self.allbars[-1],date='2026-12-01')]
        with patch.object(server,'download_daily',return_value=(fresh,'')) as download:
            rows,n,short=server.period_history(self.symbol,original,'10y',30)
            self.assertFalse(short)
            self.assertGreater(n,2500)
            self.assertEqual(rows[-1],self.allbars[-1])
            self.assertEqual(original,unchanged)
            download.assert_called_once_with(self.symbol)
            self.fetch.reset_mock()
            again=server.period_history(self.symbol,original,'10y',30)
            self.assertEqual(again,(rows,n,short))
            self.assertLessEqual(self.fetch.call_count,1)

    def test_market_ranking_includes_only_full_period(self):
        state=dict(leaders=[],entries=[],valid=0,short=0,failed=0,done=0)
        def page(symbol,history):
            return [r for r in self.allbars if r['date']<=history[2]['date']][-640:] if symbol!='sz000002' else []
        self.fetch.side_effect=page
        with patch.object(server,'scan_state',state),patch.object(server,'snapshot',return_value={'stocks':{self.symbol:'股票','sz000002':'新股'}}), \
                patch.object(server,'download_daily',return_value=(self.allbars[-640:],'')),patch.object(server,'market_history',return_value=self.allbars[-640:]):
            server.market_worker(self.rule,300000,'10y')
        self.assertEqual(state['status'],'已完成')
        self.assertEqual((state['valid'],state['short']),(1,1))
        self.assertEqual(state['leaders'][0]['days'],state['effectiveDays'])
        self.assertGreater(state['effectiveDays'],2500)
