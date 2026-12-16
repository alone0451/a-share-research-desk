from fixture_data import FixtureCase
import shutil
import subprocess
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch
import engine
import server


class MarketViews(FixtureCase):
    def test_market_summary_matches_dates_missing_data_and_cached_state(self):
        if not shutil.which('node') or subprocess.run(['node','-e',"require.resolve('jsdom')"],capture_output=True).returncode:
            self.skipTest('Requires Node and jsdom')
        subprocess.run(['node','test_market_summary.cjs'],check=True,cwd=server.ROOT)

    def test_stock_refresh_only_updates_positions_and_benchmarks(self):
        stocks=set(engine.read('account.json')['stocks'])
        with patch.object(server,'refresh_one',return_value=True) as daily, \
                patch.object(server,'refresh_fund',return_value=True) as funds, \
                patch.object(server,'market_snapshot',side_effect=AssertionError), \
                patch.object(server,'query',side_effect=AssertionError):
            server.dispatch('/api/refresh',{'mode':'force'})
        self.assertCountEqual([c.args[0] for c in daily.call_args_list],stocks|{'sh000001','sh000300'})
        self.assertCountEqual([c.args[0] for c in funds.call_args_list],stocks)

    def test_retry_only_missing(self):
        with patch.object(server,'update_tail',side_effect=lambda s,t:s!='sh000300') as daily,patch.object(server,'refresh_fund',return_value=True) as funds:
            server.dispatch('/api/refresh',{'mode':'check'})
            self.assertEqual(server.close_status()['missing'],['sh000300'])
            daily.reset_mock()
            funds.reset_mock()
            daily.side_effect=None
            daily.return_value=True
            server.dispatch('/api/refresh',{'mode':'retry'})
            server.dispatch('/api/refresh',{'mode':'retry'})
            daily.assert_called_once_with('sh000300',server.close_status()['date'])
            funds.assert_not_called()
            self.assertEqual(server.close_status()['status'],'已完成')

    def test_retry_across_close_keeps_failed_scope(self):
        from datetime import datetime
        state=dict(date='2026-12-14',status='部分失败',attempts=3,missing=['sh000300'],
                   missingReports=[],complete=['sh000001']+list(engine.read('account.json')['stocks']),
                   reports=list(engine.read('account.json')['stocks']))
        server.store(server.CLOSE_FILE,state)
        with patch.object(server,'update_tail',return_value=True) as daily,patch.object(server,'refresh_fund') as funds:
            result=server.run_close(datetime(2026,12,15,15,5),mode='retry')
            daily.assert_called_once_with('sh000300','2026-12-14')
            funds.assert_not_called()
            self.assertEqual(result['status'],'已完成')

    def test_overview_reuses_recent_data_and_preserves_last_success(self):
        from datetime import datetime,timedelta
        now=datetime.now(server.ZoneInfo('Asia/Shanghai'))
        old=dict(at=(now-timedelta(minutes=5)).isoformat(),stocks={'a':'A'})
        fresh=dict(old,at=now.isoformat())
        server.store('overview.json',old)
        with patch.object(server,'market_snapshot',return_value=fresh) as fetch, \
                patch.object(server,'download_daily',side_effect=AssertionError):
            for _ in range(2):
                result=server.dispatch('/api/overview',{'auto':True})
                self.assertEqual(result['coverage'],1)
                self.assertNotIn('stocks',result)
            fetch.assert_called_once()
            server.dispatch('/api/overview',{'refresh':True})
            self.assertEqual(fetch.call_count,2)
            server.store('overview.json',old)
            fetch.side_effect=OSError
            self.assertTrue(server.dispatch('/api/overview',{'auto':True})['stale'])
            self.assertEqual(server.snapshot(),old)

    def test_indices_offline_and_cache(self):
        with tempfile.TemporaryDirectory() as tmp, patch.object(server,'DATA',Path(tmp)), \
                patch.object(server,'read',lambda name: server.json.loads((Path(tmp)/name).read_bytes())):
            with patch.object(server,'download_daily',side_effect=OSError):
                self.assertEqual(set(server.index_histories(True)),{'sh000001','sh000300'})
            with patch.object(server,'download_daily',return_value=(engine.bars('sh000001'),'test')):
                self.assertEqual(set(server.index_histories(True)),set(server.INDEX_CODES))
            with patch.object(server,'download_daily',side_effect=OSError):
                self.assertEqual(set(server.index_histories(True)),set(server.INDEX_CODES))

    def test_manual_order_persists_without_changing_holdings(self):
        initial=engine.read('account.json',for_update=True)
        order=list(reversed(initial['stocks']))
        server.dispatch('/api/stock-order',dict(symbols=order))
        self.assertEqual(engine.dashboard()['account']['stockOrder'],order)
        for invalid in (order[:-1],order[:-1]+order[:1],order[:-1]+['sh600999'],[[]]*3):
            with self.assertRaises(ValueError):
                server.dispatch('/api/stock-order',dict(symbols=invalid))
        self.assertEqual(engine.read('account.json',for_update=True),dict(initial,stockOrder=order))
        server.dispatch('/api/stock-order',dict(symbols=None))
        self.assertEqual(engine.read('account.json',for_update=True),initial)
        server.dispatch('/api/stock-order',dict(symbols=order))
        server.dispatch('/api/initialize',dict(choices=['stocks'],confirm='初始化'))
        self.assertNotIn('stockOrder',engine.read('account.json'))

    def test_watch_does_not_replace_existing_position(self):
        with tempfile.TemporaryDirectory() as tmp:
            root=Path(tmp)
            account=engine.read('account.json')
            code=next(iter(account['stocks']))
            with patch.object(server,'DATA',root),patch.object(engine,'DATA',root):
                server.store('account.json',account)
                server.store('catalog.json',{code:{}})
                server.dispatch('/api/watch',{'symbol':code})
                self.assertEqual(engine.read('account.json'),account)

    def test_new_entry_compares_previous_close(self):
        rows=engine.bars('sh000300')
        rule=dict(fast=5,slow=10,weight=15,stop=8)
        for before,after,expected in [(0,.15,True),(.15,.15,False),(.15,0,False)]:
            with patch.object(server,'signal',side_effect=[dict(fraction=after),dict(fraction=before)]):
                result=server.scan_item('sh600000','test',rows,120,rule,300000)
                self.assertEqual(result['newEntry'],expected)

    def test_new_entries_rank_independently(self):
        rows=engine.bars('sh000300')
        universe={str(i):str(i) for i in range(15)}
        universe['14']='ST测试'
        state=dict(leaders=[],entries=[],excludeST=True,valid=0,done=0,minCount=1,maxDD=20)
        def item(s,name,*args):
            return dict(name=name,total=int(s),trades=2,count=1,drawdown=1,newEntry=s in ('0','14'))
        with patch.object(server,'scan_state',state),patch.object(server,'snapshot',return_value=dict(stocks=universe)), \
                patch.object(server,'download_daily',return_value=(rows,'')),patch.object(server,'market_history',return_value=rows), \
                patch.object(server,'scan_item',side_effect=item):
            server.market_worker(dict(slow=60),300000,120)
        self.assertEqual([r['total'] for r in state['leaders']],list(range(13,3,-1)))
        self.assertEqual([r['total'] for r in state['entries']],[0])

    def test_screen_assistant_uses_current_ranking_only(self):
        import json
        rule=next(iter(engine.read('account.json')['rules']))
        scan=dict(rule=rule,days=520,status='已完成',leaders=[{'name':'历史榜'}],
                  entries=[{'name':'新增榜'}])
        with patch.object(server,'scan_state',scan),patch.object(server.models,'current',return_value={'enabled':True}), \
                patch.object(server.models,'chat',return_value='ok') as chat,patch.object(server,'dashboard',side_effect=AssertionError):
            for mode in ('entries','leaders'):
                server.analyze(dict(page='screen',mode=mode,question='测试',symbol='sh601318'))
                payload=chat.call_args.args[1][1]['content'].split('\n')[0]
                self.assertEqual(json.loads(payload)['榜单数据'],scan[mode])
                self.assertNotIn('sh601318',payload)
            scan.clear()
            server.analyze(dict(page='screen',question='测试',filters=dict(rule=rule,days=250)))
            self.assertIn('250',chat.call_args.args[1][1]['content'])

    def test_compare_matches_single_replays_without_binding(self):
        account=engine.read('account.json')
        params=dict(symbol=next(iter(account['stocks'])),days=250)
        data=server.dispatch('/api/compare',params)
        self.assertEqual(set(account['rules']),{r['rule'] for r in data['reports']})
        returns=[r['total'] for r in data['reports'] if r.get('trades')]
        self.assertEqual(returns,sorted(returns,reverse=True))
        for r in data['reports']:
            one=server.dispatch('/api/test',dict(params,rule=r['rule']))
            self.assertEqual(one,dict(bars=data['bars'],**{k:v for k,v in r.items() if k!='rule'}))
        self.assertEqual(engine.read('account.json'),account)

    def test_compare_reports_short_history(self):
        account=engine.read('account.json')
        account['rules']['long']=dict(slow=120,fast=5,stop=8,weight=20)
        original=engine.read
        short=engine.bars(next(iter(account['stocks'])))[-100:]
        with patch.object(server,'read',side_effect=lambda f:account if f=='account.json' else original(f)), \
                patch.object(server,'bars',return_value=short),patch.object(server,'query',side_effect=OSError):
            data=server.dispatch('/api/compare',dict(symbol=next(iter(account['stocks'])),days=60))
        self.assertIn('reason',next(r for r in data['reports'] if r['rule']=='long'))
