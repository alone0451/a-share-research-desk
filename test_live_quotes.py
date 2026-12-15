import copy
import json
import shutil
import subprocess
from datetime import datetime, timedelta
from unittest.mock import patch, MagicMock
from zoneinfo import ZoneInfo
from fixture_data import FixtureCase
import engine
import server
from live_quotes import download_live, download_quotes, download_fallback, session


def source_data():
    quote=['']*45
    for index,v in {1:'测试股票',2:'600000',3:'42.5',4:'42',5:'42.1',6:'2000',30:'20261211103000',33:'43',34:'41.9'}.items():
        quote[index]=v
    rows=[]
    for i in range(80):
        day=(datetime(2026,9,22)+timedelta(days=i)).date().isoformat()
        p=40+i*.02
        rows.append([day,str(p),str(p),str(p+.1),str(p-.1),'1000'])
    rows=[r for r in rows if r[0]<'2026-12-11']
    rows.append(['2026-12-11','42.1','42.5','43','41.9','2000'])
    daily=dict(data={'sh600000':dict(qfqday=rows,qt={'sh600000':quote})})
    minute=dict(data={'sh600000':dict(data=dict(date='20261211',data=['0930 42.1 100 421000','1000 42.3 150 633000','1030 42.5 200 845000','1031 42.6 250 1000000']))})
    return daily,minute


class LiveTests(FixtureCase):
    def setUp(self):
        super().setUp()
        self.daily,self.minute=source_data()
        self.now=datetime(2026,12,11,10,30,30,tzinfo=ZoneInfo('Asia/Shanghai'))
        self.enterContext(patch.object(server,'live_cache',{}))
        self.enterContext(patch.object(server,'quote_cache',{}))
        self.enterContext(patch.object(server,'sina_adjusted',side_effect=OSError('测试源离线')))

    def query(self,url):
        return copy.deepcopy(self.minute if 'minute/query' in url else self.daily)

    def test_live_bar_minute_units_and_future_points(self):
        data=download_live('sh600000',self.query,self.now)
        self.assertFalse(data['confirmed'])
        self.assertFalse(data['stale'])
        self.assertEqual(data['points'][-1]['time'],'10:30')
        self.assertEqual(data['points'][1]['volume'],5000)
        self.assertEqual(data['history'][-1]['close'],42.5)
        self.assertEqual(len([r for r in data['history'] if r['date']==data['date']]),1)

    def test_missing_today_bar_is_synthesized_without_touching_history(self):
        self.daily['data']['sh600000']['qfqday'].pop()
        before=copy.deepcopy(self.daily)
        data=download_live('sh600000',self.query,self.now)
        self.assertEqual(data['history'][-1]['date'],'2026-12-11')
        self.assertEqual(self.daily,before)

    def test_mismatch_and_bad_quotes_are_rejected(self):
        self.daily['data']['sh600000']['qfqday'][-1][2]='41'
        with self.assertRaises(ValueError):
            download_live('sh600000',self.query,self.now)
        self.daily,self.minute=source_data()
        self.daily['data']['sh600000']['qt']['sh600000'][3]='NaN'
        with self.assertRaises(ValueError):
            download_live('sh600000',self.query,self.now)

    def test_minute_failure_does_not_remove_daily_and_old_quotes_are_not_live(self):
        self.minute['data']['sh600000']['data']['date']='20261210'
        d=download_live('sh600000',self.query,self.now)
        self.assertEqual(d['points'],[])
        self.assertTrue(d['minute_message'])
        later=self.now+timedelta(minutes=10)
        self.assertTrue(download_live('sh600000',self.query,later)['stale'])
        monday=self.now+timedelta(days=3)
        self.assertTrue(download_live('sh600000',self.query,monday)['stale'])

    def test_auction_and_close_use_only_matching_confirmed_day(self):
        symbol='sh600000'
        clock=self.enterContext(patch.object(server,'datetime',wraps=datetime))
        rows=download_live(symbol,self.query,self.now)['history']
        engine.CLOSING_HISTORIES[symbol]=rows
        fetch=self.enterContext(patch.object(server,'fresh_quote',side_effect=ValueError('报价未形成')))
        with patch.object(server,'download_quotes',side_effect=AssertionError('集合竞价不使用批量报价')):
            clock.now.return_value=(self.now+timedelta(days=3)).replace(hour=9,minute=25)
            live=server.live_quote(symbol)
            listed=server.list_quotes([symbol])['quotes'][0]
            fetch.assert_not_called()
            self.assertEqual(live['session'],'preopen')
            self.assertTrue(live['confirmed'])
            self.assertFalse(live['is_today'])
            self.assertEqual(live['current_action'],listed['current_action'])
            self.assertFalse(live['current_action']['temporary'])
            self.assertEqual(live['current_action']['date'],'2026-12-11')
        clock.now.return_value=clock.now.return_value.replace(minute=30)
        with self.assertRaisesRegex(ValueError,'报价未形成'):server.live_quote(symbol)
        clock.now.return_value=self.now.replace(hour=15)
        self.assertTrue(server.live_quote(symbol)['is_today'])
        clock.now.return_value+=timedelta(days=3)
        with self.assertRaisesRegex(ValueError,'报价未形成'):server.live_quote(symbol)

    def test_lunch_preserves_recent_morning_snapshot_only(self):
        symbol='sh600000'
        clock=self.enterContext(patch.object(server,'datetime',wraps=datetime))
        clock.now.return_value=self.now.replace(hour=12)
        self.daily['data'][symbol]['qt'][symbol][30]='20261211112958'
        data=download_live(symbol,self.query,self.now.replace(hour=11,minute=29,second=59))
        server.live_cache[symbol]=(0,data)
        with patch.object(server,'fresh_quote',side_effect=ValueError('连接超时')) as fetch:
            lunch=server.live_quote(symbol)
            fetch.assert_not_called()
            self.assertEqual(lunch['session'],'lunch')
            self.assertTrue(lunch['current_action']['temporary'])
            self.assertEqual(lunch['at'],data['at'])
            server.dispatch('/api/live',dict(symbol=symbol,retry=True))
            fetch.assert_called_once_with(symbol)
            fetch.reset_mock()
            clock.now.return_value=self.now.replace(hour=13)
            failed=server.live_quote(symbol)
            self.assertIsNone(failed['current_action'])
            self.assertIn('连接超时',failed['fetch_message'])

    def test_market_sessions_and_weekend_display(self):
        self.assertEqual(session(self.now.replace(hour=8)),'preopen')
        self.assertEqual(session(self.now.replace(hour=12)),'lunch')
        self.assertEqual(session(self.now.replace(hour=16)),'closed')
        self.daily['data']['sh600000']['qt']['sh600000'][30]='20261211150000'
        data=download_live('sh600000',self.query,self.now+timedelta(days=2))
        self.assertTrue(data['confirmed'])
        self.assertFalse(data['is_today'])

    def test_temporary_markers_cache_and_saved_data_isolation(self):
        data=download_live('sh600000',self.query,self.now)
        before={p.name:p.read_bytes() for p in server.DATA.iterdir() if p.is_file()}
        replay=server.dispatch('/api/compare',dict(symbol='sh600000',days=60))
        with patch.object(server,'download_live',return_value=data) as fetch,patch.object(server,'order',return_value=100):
            result=server.live_quote('sh600000')
            self.assertEqual(result['marker']['label'],'加仓·盘中')
            self.assertTrue(result['marker']['temporary'])
            server.live_quote('sh600000')
            fetch.assert_called_once()
        self.assertEqual(before,{p.name:p.read_bytes() for p in server.DATA.iterdir() if p.is_file()})
        self.assertEqual(replay,server.dispatch('/api/compare',dict(symbol='sh600000',days=60)))
        with patch.object(server,'download_live',side_effect=OSError),patch.object(server,'live_cache',{'sh600000':(0,data)}):
            stale=server.live_quote('sh600000')
            self.assertTrue(stale['stale'])
            self.assertIsNone(stale['marker'])

    def test_fallback_uses_checked_history_fresh_quote_and_minute(self):
        q=self.daily['data']['sh600000']['qt']['sh600000']
        rows=[['2026-12-10',41,42,43,40,20000],['2026-12-11',42.1,41,43,40,10000]]
        response=MagicMock()
        response.__enter__.return_value.read.return_value=('v_sh600000="'+'~'.join(q)+'";').encode('gb18030')
        minutes=[dict(day='2026-12-11 10:30:00',close='42.5',volume='5000')]
        with patch('live_quotes.urlopen',return_value=response):
            data=download_fallback('sh600000',rows,lambda url:minutes,self.now)
            self.assertFalse(data['stale'])
            self.assertEqual(data['history'][-1]['close'],42.5)
            self.assertEqual(data['history'][0]['volume'],200)
            self.assertEqual(data['points'][0]['volume'],5000)
            rows[0][2]=39
            with self.assertRaisesRegex(ValueError,'复权口径'):
                download_fallback('sh600000',rows,lambda url:minutes,self.now)

    def test_primary_failure_recovers_with_fallback(self):
        data=download_live('sh600000',self.query,self.now)
        with patch.object(server,'download_live',side_effect=OSError),patch.object(server,'sina_adjusted',return_value=[]),patch.object(server,'download_fallback',return_value=data):
            recovered=server.live_quote('sh600000')
            self.assertFalse(recovered['stale'])
            self.assertIsNotNone(recovered['current_action'])

    def test_previous_friday_is_not_monday_close(self):
        self.daily['data']['sh600000']['qt']['sh600000'][30]='20261211150000'
        monday=self.now+timedelta(days=3)
        self.assertTrue(download_live('sh600000',self.query,monday.replace(hour=8))['confirmed'])
        data=download_live('sh600000',self.query,monday.replace(hour=15,minute=5))
        self.assertTrue(data['stale'])
        self.assertFalse(data['confirmed'])
        with patch.object(server,'download_live',return_value=data):
            self.assertIsNone(server.live_quote('sh600000')['current_action'])

    def test_lunch_boundary_never_revives_stale_quote(self):
        for stamp in ('112659','112710'):
            self.daily['data']['sh600000']['qt']['sh600000'][30]='20261211'+stamp
            states=[download_live('sh600000',self.query,self.now.replace(hour=11,minute=m,second=s))['stale']
                    for m,s in [(29,59),(30,0),(30,50),(31,0)]]
            self.assertEqual(states,sorted(states))
            self.assertEqual(states[-1],stamp=='112659')

    def test_lunch_does_not_revive_old_quote(self):
        for hour,minute,stamp,stale in [(10,40,'103000',True),(12,40,'103000',True),
                (12,40,'112959',False),(13,5,'112959',True),(15,5,'145959',True),(15,5,'150000',False)]:
            self.daily['data']['sh600000']['qt']['sh600000'][30]='20261211'+stamp
            data=download_live('sh600000',self.query,self.now.replace(hour=hour,minute=minute))
            self.assertEqual(data['stale'],stale)
            with patch.object(server,'download_live',return_value=data),patch.object(server,'live_cache',{}):
                result=server.live_quote('sh600000')
            if stale:self.assertIsNone(result['current_action'])
            else:self.assertIsNotNone(result['current_action'])

    def test_live_ui(self):
        if not shutil.which('node') or subprocess.run(['node','-e',"require.resolve('jsdom')"],capture_output=True).returncode:
            self.skipTest('Requires Node and jsdom')
        data=download_live('sh600000',self.query,self.now)
        data.update(trades=[],marker=dict(side='S',label='减仓·盘中',date=data['date'],price=data['price'],temporary=True),signal_message='盘中预估 · 减仓100股')
        subprocess.run(['node','test_live_quotes.cjs'],input=json.dumps(data),text=True,check=True,cwd=server.ROOT)

    def test_close_labels_replace_temporary_markers_and_missing_close_hides_them(self):
        data=download_live('sh600000',self.query,self.now)
        data.update(confirmed=True,session='closed')
        with patch.object(server,'download_live',return_value=data),patch.object(server,'order',return_value=-100),patch.object(engine,'order',return_value=-100):
            result=server.live_quote('sh600000')
            self.assertEqual(result['marker']['label'],'清仓·收盘')
            self.assertEqual(result['closing']['action'],result['current_action']['action'])
            self.assertFalse(result['marker']['temporary'])
        server.live_cache.clear()
        data['confirmed']=False
        with patch.object(server,'download_live',return_value=data):
            result=server.live_quote('sh600000')
            self.assertIsNone(result['marker'])
            self.assertIn('已隐藏',result['signal_message'])

    def test_intraday_never_overwrites_closing_and_replay_does_not_change_it(self):
        clock=self.enterContext(patch.object(server,'datetime',wraps=datetime))
        clock.now.return_value=self.now
        data=download_live('sh600000',self.query,self.now)
        with patch.object(server,'download_live',return_value=data),patch.object(server,'order',return_value=100):
            first=server.live_quote('sh600000')
        self.assertEqual(first['closing']['date'],'2026-12-10')
        self.assertEqual(first['trades'],[])
        with patch.object(server,'order',return_value=-100):
            second=server.live_quote('sh600000')
        self.assertNotEqual(first['current_action']['action'],second['current_action']['action'])
        self.assertEqual(first['closing'],second['closing'])
        account=engine.read('account.json')
        baseline=engine.dashboard()
        server.dispatch('/api/compare',dict(symbol='sh600000',days=60))
        self.assertEqual(baseline,engine.dashboard())
        self.assertEqual(account,engine.read('account.json'))

    def test_action_views_are_separate_in_real_ui(self):
        if not shutil.which('node') or subprocess.run(['node','-e',"require.resolve('jsdom')"],capture_output=True).returncode:
            self.skipTest('Requires Node and jsdom')
        dashboard=engine.dashboard()
        compare=server.dispatch('/api/compare',dict(symbol='sh600000',days=60))
        data=download_live('sh600000',self.query,self.now)
        with patch.object(server,'download_live',return_value=data),patch.object(server,'order',return_value=-100):
            live=server.live_quote('sh600000')
        quotes=[dict(symbol='sz000001',price=12,pct=-1,at=live['at'],current_action=dict(action='持有',n=0,temporary=True)),{k:live[k] for k in ('symbol','price','pct','at','current_action')}]
        from test_financials import statements,source
        from fundamentals import financial_history,financial_view
        finance=financial_view(financial_history('sh600000',source(statements())))
        subprocess.run(['node','test_action_views.cjs'],input=json.dumps(dict(dashboard=dashboard,compare=compare,live=live,quotes=quotes,finance=finance)),
                       text=True,check=True,cwd=server.ROOT)

    def test_first_prices_are_scoped_fresh_and_independent_of_replay(self):
        clock=self.enterContext(patch.object(server,'datetime',wraps=datetime))
        clock.now.return_value=self.now
        symbol='sh600000'
        q=dict(symbol=symbol,price=42.5,pct=1.19,at=self.now.isoformat())
        with patch.object(server,'download_quotes',return_value=[q]),patch.object(server,'live_quote',side_effect=AssertionError):
            fast=server.dispatch('/api/prices',dict(symbols=[symbol]))
            self.assertEqual(fast['quotes'][0]['price'],42.5)
            with self.assertRaises(ValueError):server.dispatch('/api/prices',dict(symbols=['sh601318']))
        self.assertEqual(server.dashboard_view()['prices'],[q])
        clock.now.return_value+=timedelta(seconds=16)
        self.assertEqual(server.dashboard_view()['prices'],[])
        data=download_live(symbol,self.query,self.now)
        with patch.object(server,'download_live',return_value=data),patch.object(engine,'replay',side_effect=AssertionError):
            live=server.live_quote(symbol)
        item=next(i for i in engine.dashboard()['items'] if i['symbol']==symbol)
        self.assertEqual(live['closing'],{k:item[k] for k in live['closing']})

    def test_batch_daily_action_matches_chart_and_rejects_basis_mismatch(self):
        symbol='sh600000'
        data=download_live(symbol,self.query,self.now)
        rows=[dict(data['history'][0],date=(self.now.date()-timedelta(days=i)).isoformat())
              for i in range(640,0,-1)]
        rows[-1]['close']=data['previous']
        engine.CLOSING_HISTORIES[symbol]=rows
        account=engine.read('account.json')
        account['cash']=100000
        server.store('account.json',account)
        q={k:data[k] for k in ('symbol','price','pct','at','previous')}
        q['bar']=data['history'][-1]
        clock=self.enterContext(patch.object(server,'datetime',wraps=datetime))
        clock.now.return_value=self.now
        with patch.object(server,'download_quotes',return_value=[q]),patch.object(server,'fresh_quote',side_effect=AssertionError):
            fast=server.list_quotes([symbol])['quotes'][0]
        data['history']=rows+[q['bar']]
        with patch.object(server,'fresh_quote',return_value=data):
            full=server.live_quote(symbol)
        self.assertEqual(full['current_action'],fast['current_action'])
        self.assertTrue(fast['current_action']['temporary'])
        with patch.object(server,'live_quote',return_value=full) as fallback:
            q['previous']+=1
            server.list_quotes([symbol])
            fallback.assert_called_once_with(symbol)

    def test_batch_quote_parser_and_timestamp_validation(self):
        q=self.daily['data']['sh600000']['qt']['sh600000']
        text='v_sh600000="'+'~'.join(q)+'";'
        response=MagicMock();response.__enter__.return_value.read.return_value=text.encode('gb18030')
        with patch('live_quotes.urlopen',return_value=response):
            quotes=download_quotes(['sh600000'],self.now)
        self.assertEqual(quotes[0]['price'],42.5)
        self.assertEqual(quotes[0]['bar']['volume'],2000)
        self.assertEqual(quotes[0]['pct'],1.19)
        with patch('live_quotes.urlopen',return_value=response):
            self.assertEqual(download_quotes(['sh600000'],self.now-timedelta(days=1)),[])

    def test_batch_quotes_reuse_cache_and_do_not_replace_newer_data(self):
        account=engine.read('account.json');account['stocks']['sh600000']['rule']='';server.store('account.json',account)
        q=dict(symbol='sh600000',price=42.5,pct=1.19,at='2026-12-11T10:30:00+08:00')
        with patch.object(server,'download_quotes',return_value=[q]) as fetch:
            self.assertEqual(server.list_quotes(['sh600000'])['quotes'][0]['price'],42.5)
            server.list_quotes(['sh600000']);fetch.assert_called_once()
        server.quote_cache['sh600000']=(0,q)
        with patch.object(server,'download_quotes',return_value=[dict(q,at='2026-12-11T10:00:00+08:00',price=1,pct=-99)]):
            data=server.list_quotes(['sh600000'])
        self.assertEqual(data['quotes'][0]['price'],42.5)
        self.assertTrue(data['quotes'][0]['stale'])
        with self.assertRaises(ValueError):server.list_quotes(['sh601318'])

    def test_list_current_action_uses_matching_live_quote(self):
        q=dict(symbol='sh600000',price=42.5,pct=1.19,at='2026-12-11T10:30:00+08:00')
        live=dict(q,stale=False,current_action=dict(action='加仓',n=100,temporary=True))
        with patch.object(server,'download_quotes',return_value=[dict(q,price=43)]),patch.object(server,'live_quote',return_value=live):
            result=server.list_quotes(['sh600000'])['quotes'][0]
        self.assertEqual(result['price'],42.5)
        self.assertEqual(result['current_action']['action'],'加仓')

    def test_market_indices_have_live_bars_without_portfolio_actions(self):
        data=download_live('sh600000',self.query,self.now)
        data['symbol']='sh000300'
        with patch.object(server,'download_live',return_value=data):
            result=server.live_quote('sh000300')
        self.assertIsNone(result['closing']);self.assertIsNone(result['current_action'])
        self.assertEqual(result['history'][-1]['date'],'2026-12-11')

    def test_market_live_ui(self):
        if not shutil.which('node') or subprocess.run(['node','-e',"require.resolve('jsdom')"],capture_output=True).returncode:
            self.skipTest('Requires Node and jsdom')
        data=download_live('sh600000',self.query,self.now);data['symbol']='sh000300'
        subprocess.run(['node','test_market_live.cjs'],input=json.dumps(data),text=True,check=True,cwd=server.ROOT)
