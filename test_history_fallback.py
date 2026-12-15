import copy
from unittest.mock import patch
from fixture_data import FixtureCase
import engine
import server
from server import research_history_fallback as fallback


class HistoryFallbackTests(FixtureCase):
    def setUp(self):
        super().setUp()
        self.rows=engine.bars('sh600000')
        self.raw=[[r['date'],r['open'],r['close'],r['high'],r['low'],r['volume']] for r in self.rows]

    def test_failed_primary_extends_whole_series_and_cache_is_reused(self):
        original=copy.deepcopy(self.rows[-100:]);unchanged=copy.deepcopy(original)
        raw=copy.deepcopy(self.raw)
        raw[-50][2]-=.01
        with patch.object(server,'research_history_fallback',side_effect=fallback),patch.object(server,'prior_page',side_effect=OSError('HTTP501')),patch.object(server,'sina_adjusted',return_value=raw) as sina:
            extended=server.with_prior_bars('sh600000',original,300)
            self.assertEqual(len(extended),len(raw));self.assertEqual(extended[-50]['close'],raw[-50][2])
            self.assertEqual(original,unchanged)
            again=server.with_prior_bars('sh600000',original,300)
            self.assertEqual(again,extended);sina.assert_called_once_with('sh600000',1970)

    def test_mismatched_last_close_and_invalid_order_are_rejected(self):
        original=self.rows[-100:]
        raw=copy.deepcopy(self.raw);raw[-1][2]+=1
        with patch.object(server,'sina_adjusted',return_value=raw),patch.object(server,'query',side_effect=OSError):
            self.assertIsNone(fallback('sh600000',original,lambda r:len(r)>=300))
        raw=copy.deepcopy(self.raw);raw[10][0]=raw[9][0]
        with patch.object(server,'sina_adjusted',return_value=raw),patch.object(server,'query',side_effect=OSError):
            self.assertIsNone(fallback('sh600000',original,lambda r:len(r)>=300))

    def test_eastmoney_positive_suffix_volume_units_and_cancellation(self):
        raw=copy.deepcopy(self.raw);raw[10][1]=-1
        lines=[','.join(map(str,r)) for r in raw]
        with patch.object(server,'sina_adjusted',side_effect=OSError),patch.object(server,'query',return_value={'data':{'klines':lines}}):
            result=fallback('sh600000',self.rows[-100:],lambda r:len(r)>=300)
            self.assertEqual(result[0]['date'],raw[11][0])
            self.assertEqual(result[-1]['volume'],self.rows[-1]['volume']*100)
        import threading
        cancel=threading.Event();cancel.set()
        with patch.object(server,'sina_adjusted',side_effect=AssertionError),patch.object(server,'query',side_effect=AssertionError):
            self.assertIsNone(fallback('sh600036',self.rows[-100:],lambda r:len(r)>=300,cancel))

    def test_roll_cache_only_with_matching_overlap(self):
        import json
        path=server.DATA/'daily-cache'/'sh600000-research.json'
        path.parent.mkdir(exist_ok=True)
        old=self.rows[:-1]
        path.write_text(json.dumps(dict(history=old,end=old[-1]['date'],source='sina')))
        with patch.object(server,'prior_page',side_effect=AssertionError('unnecessary download')):
            self.assertEqual(server.with_prior_bars('sh600000',self.rows[-100:],300),self.rows)
        revised=copy.deepcopy(self.rows[-100:])
        revised[-20]['close']+=1
        with patch.object(server,'prior_page',side_effect=OSError):
            self.assertEqual(server.with_prior_bars('sh600000',revised,300),revised)

    def test_shorter_download_keeps_longer_cache(self):
        import json
        path=server.DATA/'daily-cache'/'sh600000-research.json'
        with patch.object(server,'sina_adjusted',side_effect=[self.raw,self.raw[-200:]]),patch.object(server,'query',side_effect=OSError):
            for n in (500,600):
                result=fallback('sh600000',self.rows[-90:],lambda rows:len(rows)>=n)
                self.assertEqual(len(result),520)
                self.assertEqual(len(json.loads(path.read_bytes())['history']),520)

    def test_batch_can_use_ths(self):
        import threading
        original=server.bars
        snapshot=server.batch_snapshot(dict(symbols=['sh600000']))
        results=[]
        with patch.object(server,'bars',side_effect=lambda s:self.rows[-70:] if s=='sh600000' else original(s)),patch.object(server,'prior_page',side_effect=OSError),patch.object(server,'research_history_fallback',side_effect=fallback),patch.object(server,'sina_adjusted',side_effect=OSError),patch.object(server,'query',side_effect=OSError),patch.object(server.ths_history,'adjusted',return_value=self.raw) as ths:
            server.batch_worker(snapshot,60,snapshot['symbols'],threading.Event(),lambda *args:None,results.append)
        ths.assert_called_once_with('sh600000')
        self.assertNotIn('reason',results[0])

    def test_initialize_removes_only_unused_daily_history(self):
        folder=server.DATA/'daily-cache'
        folder.mkdir(exist_ok=True)
        for symbol in ('sh600000','sz000001','sh000300','sh600099'):
            for suffix in ('','-prior','-research','-m5'):
                (folder/(symbol+suffix+'.json')).write_text('[]')
        (server.DATA/'screen-progress.json').write_text('{}')
        with patch.object(server,'scan_state',{'status':'已完成'}):
            server.dispatch('/api/initialize',dict(choices=['cache'],confirm='初始化'))
            self.assertFalse(server.scan_state)
        self.assertFalse((server.DATA/'screen-progress.json').exists())
        self.assertEqual(len(list(folder.glob('*.json'))),12)
        self.assertFalse(list(folder.glob('sh600099*')))
