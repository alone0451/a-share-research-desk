import json
from unittest.mock import patch
from fixture_data import FixtureCase
import server
from batch_backtest import BatchJobs


class IntegrityTests(FixtureCase):
    def setUp(self):
        super().setUp()
        self.symbol='sh600000'
        self.rows=server.bars(self.symbol)
        self.path=server.DATA/(self.symbol+'.csv')

    def test_full_refresh_keeps_original_on_truncation_or_invalid_rows(self):
        original=self.path.read_bytes()
        for changes in (dict(date=self.rows[-2]['date']),dict(high=0.5),dict(low=1000),
                        dict(date='2024-02-30'),dict(volume=-1),dict(close=float('nan'))):
            invalid=self.rows[:-1]+[dict(self.rows[-1],**changes)]
            with patch.object(server,'download_daily',return_value=(invalid,'test')):
                self.assertFalse(server.refresh_one(self.symbol))
                self.assertEqual(self.path.read_bytes(),original)
        for short in (self.rows[-40:],self.rows[:-1],self.rows[:100]+self.rows[101:]+[dict(self.rows[-1],date='2024-12-30')]):
            with patch.object(server,'download_daily',return_value=(short,'test')):
                self.assertFalse(server.refresh_one(self.symbol))
                self.assertEqual(self.path.read_bytes(),original)

    def test_incremental_rejects_invalid_price_and_duplicate(self):
        target='2024-12-30'
        for new in ([dict(self.rows[-1],date=target,volume=-1)],
                    [self.rows[-1],dict(self.rows[-1],date=target)]):
            with patch.object(server,'download_daily',return_value=(self.rows[-39:]+new,'test')):
                self.assertFalse(server.update_tail(self.symbol,target))
                self.assertEqual(server.bars(self.symbol),self.rows)

    def test_index_and_market_cache_keep_history(self):
        server.store('indices.json',{'sz399001':self.rows})
        cache=server.DATA/'daily-cache'
        cache.mkdir(exist_ok=True)
        file=cache/(self.symbol+'.json')
        file.write_text(json.dumps(self.rows))
        target='2024-12-30'
        short=self.rows[-39:]+[dict(self.rows[-1],date=target)]
        with patch.object(server,'download_daily',return_value=(short,'test')):
            self.assertEqual(server.index_histories(True)['sz399001'],self.rows)
            with self.assertRaisesRegex(ValueError,'数量异常'):
                server.market_history(self.symbol,target)
        self.assertEqual(json.loads(file.read_bytes()),self.rows)

    def test_assistant_uses_selected_frozen_rule_and_rates(self):
        jobs=BatchJobs()
        snap=server.batch_snapshot(dict(symbols=[self.symbol]))
        account=snap['account']
        rule=account['stocks'][self.symbol]['rule']
        account['rules'][rule]=dict(fast=3,slow=15,weight=20,stop=8)
        account['feeRates']=dict(server.engine.DEFAULT_FEES,commission=7)
        import threading
        ready=threading.Event()
        def worker(*args):
            try:server.batch_worker(*args)
            finally:ready.set()
        job=jobs.start(snap,60,worker)
        self.assertTrue(ready.wait(3))
        body=dict(page='strategy',question='解释',symbol=self.symbol,days=60,batchId=job['id'],rule=rule,result={'feeRates':{}})
        with patch.object(server,'batch_jobs',jobs),patch.object(server.models,'current',return_value=dict(enabled=True)),patch.object(server.models,'chat',return_value='ok') as chat:
            server.dispatch('/api/ask',body)
            data=json.loads(chat.call_args.args[1][1]['content'].splitlines()[0])
            self.assertEqual(data['rules'],{rule:account['rules'][rule]})
            self.assertEqual(data['result']['feeRates'],account['feeRates'])
            self.assertEqual(data['end'],self.rows[-1]['date'])
            self.assertNotIn('stocks',data)
            with self.assertRaisesRegex(ValueError,'失效'):
                server.dispatch('/api/ask',dict(body,batchId='removed'))
            chat.assert_called_once()
