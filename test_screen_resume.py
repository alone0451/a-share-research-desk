import threading
import time
from unittest.mock import patch

import server
from fixture_data import FixtureCase


class ScreenResume(FixtureCase):
    def setUp(self):
        super().setUp()
        self.enterContext(patch.object(server,'scan_state',{}))
        self.enterContext(patch.object(server,'stop_scan',threading.Event()))
        self.rows=server.bars('sh000300')
        self.names={'sh600000':'甲','sz000001':'乙','sh600036':'丙'}
        self.snapshot=self.enterContext(patch.object(server,'snapshot',return_value={'stocks':self.names}))
        self.enterContext(patch.object(server,'download_daily',return_value=(self.rows,'')))
        self.params=dict(rule='均线趋势',days=60)

    def call(self,action='status'):
        return server.dispatch('/api/screen/'+action,self.params)

    def wait(self,condition=lambda s:s['status']!='扫描中'):
        for _ in range(500):
            result=self.call()
            if condition(result):return result
            time.sleep(.01)
        self.fail('扫描未按预期推进')

    def test_stop_restart_resume_then_retry_only_failed(self):
        def fetch(symbol,end):
            if symbol!='sh600000':server.stop_scan.wait(3)
            return self.rows
        with patch.object(server,'market_history',side_effect=fetch):
            self.call('start')
            self.wait(lambda s:s['done']==1)
            with self.assertRaises(ValueError):self.call('start')
            with self.assertRaises(ValueError):server.dispatch('/api/cache/clear',dict(group='recent'))
            self.call('stop')
            self.assertTrue(self.wait()['canResume'])
        server.scan_state.clear()
        server.restore_scan()
        self.assertEqual(self.call()['savedDone'],1)
        self.params['days']='10y'
        def retry(symbol,end):
            if symbol=='sz000001':raise ValueError('数据异常')
            return self.rows
        with patch.object(server,'market_history',side_effect=retry) as history:
            self.call('resume')
            s=self.wait()
            self.assertEqual(history.call_count,2)
            self.assertEqual((s['done'],s['valid'],s['failed'],s['days']),(3,2,1,60))
            self.assertEqual(s['issues'][0]['reason'],'数据异常')
            self.assertTrue(s['canRetry'])
        with patch.object(server,'market_history',side_effect=[TimeoutError(),self.rows]) as history:
            self.call('retry')
            s=self.wait()
            self.assertEqual({c.args[0] for c in history.call_args_list},{'sz000001'})
            self.assertEqual((s['done'],s['valid'],s['failed'],s['autoRetries']),(3,3,0,1))
            self.assertFalse(s['canRetry'])
            self.assertEqual(len(s['leaders']),len({i['symbol'] for i in s['leaders']}))
            self.assertFalse(any(k.startswith('_') for k in s))
        self.snapshot.assert_called_once()

    def test_crash_restores_latest_checkpoint_and_short_is_not_retried(self):
        self.names.clear()
        self.names['sh600000']='甲'
        with patch.object(server,'market_history',return_value=self.rows[-2:]):
            self.call('start')
            s=self.wait()
            self.assertEqual((s['short'],s['failed']),(1,0))
            self.assertFalse(s['canRetry'])
        server.scan_state['status']='扫描中'
        server.save_scan()
        server.scan_state.clear()
        server.restore_scan()
        self.assertEqual(self.call()['status'],'已中断')
        self.assertTrue(self.call()['canResume'])

    def test_cache_groups_keep_watchlist_and_index(self):
        folder=server.DATA/'daily-cache'
        folder.mkdir(exist_ok=True)
        for name in ('sh600000','sh000300-prior','sz000999','sz000999-research','sz000999-prior'):
            (folder/(name+'.json')).write_text('[]')
        self.assertEqual(server.dispatch('/api/cache/status',{})['groups']['history']['removable'],4)
        self.assertEqual(server.dispatch('/api/cache/clear',dict(group='history'))['removed'],4)
        self.assertTrue((folder/'sz000999.json').exists())
        self.assertEqual(server.dispatch('/api/cache/clear',dict(group='recent'))['removed'],2)
        self.assertEqual({p.stem for p in folder.iterdir()},{'sh600000','sh000300-prior'})

    def test_resume_trims_newer_cache_to_frozen_date(self):
        with patch.object(server,'download_daily',return_value=(self.rows,'')) as download:
            for i in (2,1):
                self.assertEqual(server.market_history('sh600000',self.rows[-i]['date'])[-1],self.rows[-i])
            download.assert_called_once()

    def test_skip_verified_limits_before_backfill_and_recover_saved_failures(self):
        import json
        calendar=[r['date'] for r in self.rows[-60:]]
        first=self.rows[-70]['date']
        def records(root,kind,online):
            if kind=='listing':return {'600000':calendar[3],'600036':first}
            return {'000001':[[calendar[-1]+'T09:30:00',calendar[-1]+'T15:00:00']]}
        errors={s:dict(symbol=s,name=name,reason='补取失败',kind='failed') for s,name in self.names.items()}
        errors['sh601000']=dict(symbol='sh601000',name='未知',kind='failed',reason='网络失败')
        folder=server.DATA/'daily-cache'
        folder.mkdir(exist_ok=True)
        (folder/'sh600036.json').write_text(json.dumps(self.rows[-70:]))
        state=dict(status='已完成',_rule={},_capital=1,days=60,_calendar=calendar,warmup=30,
                   _errors=errors,_short=[],failed=4,short=2,valid=5,done=11,total=11,leaders=[dict(symbol='sh601001')])
        path=server.DATA/'screen-progress.json'
        path.write_text(json.dumps(state))
        before=path.read_bytes()
        with patch.object(server.history_evidence,'records',records),patch.object(server,'with_prior_bars',side_effect=AssertionError):
            for s in self.names:
                with patch.object(server,'market_history',side_effect=(lambda symbol,end:self.rows[-70:]) if s=='sh600036' else ValueError('未取得完整日线')):
                    kind,why=server.evaluate_scan_stock(s,'测试',calendar,{},100000,30)
                    self.assertEqual(kind,'short')
            server.restore_scan()
            server.review_saved_failures(server.scan_state)
        result=server.scan_view()
        self.assertEqual((result['done'],result['valid'],result['short'],result['failed']),(11,5,5,1))
        self.assertEqual(list(server.scan_state['_errors']),['sh601000'])
        self.assertEqual(result['leaders'][0]['symbol'],'sh601001')
        self.assertEqual(path.read_bytes(),before)
