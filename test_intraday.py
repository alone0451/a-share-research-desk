import json
import shutil
import subprocess
import threading
import time
from unittest.mock import patch

import engine
import intraday
import server
from fixture_data import FixtureCase
from live_quotes import minute_points
from strategy_ai import parse_draft


class WaveTests(FixtureCase):
    def setUp(self):
        super().setUp()
        self.enterContext(patch.object(intraday,'ENABLED',True))
        self.r=dict(intraday.DEFAULT)
        self.symbol='sh600000'
        self.index=engine.bars('sh000300')[-150:]
        for i,b in enumerate(self.index):b['close']=100+i
        self.hist=[dict(date=b['date'],open=10,close=10,low=9,high=11,volume=1000) for b in self.index]
        self.hist[-1].update(low=9.5,high=10.5)
        self.date='2025-01-02'
        self.bar=dict(date=self.date,open=10,low=10,high=10.8,close=10.7,volume=800)
        self.q=dict(name='测试',symbol=self.symbol,at=self.date+'T10:02:00+08:00',date=self.date,session='trading',
                    history=self.hist+[self.bar],price=10.7,previous=10,confirmed=False,stale=False,
                    points=[dict(time='09:30',price=10,lots=100,vwap=10),dict(time='10:01',price=10.65,lots=700,vwap=10.4)])
        self.base=intraday.setup(self.hist,'测试',self.index,self.r,lambda day:4e8)[0]
        self.enterContext(patch.object(server,'wave_index',return_value=self.index))
        self.enterContext(patch.object(server,'live_cache',{}))

    def test_filter(self):
        self.assertEqual(self.base['width'],1)
        for name,index,hist,amount in [('ST测试',self.index,self.hist,4e8),('新股',self.index,self.hist[-100:],4e8),
                                       ('低额',self.index,self.hist,3e8),('弱市',self.index[-20:][::-1],self.hist,4e8)]:
            if name=='弱市':
                self.assertFalse(intraday.environment(index,self.r))
            else:self.assertIsNone(intraday.setup(hist,name,index,self.r,lambda d:amount)[0])
        self.hist[-1].update(low=9,high=11)
        self.assertIsNone(intraday.setup(self.hist,'宽幅',self.index,self.r,lambda d:4e8)[0])

    def test_time_and_volume_at_crossing(self):
        def check():return intraday.entry(self.q,self.base,self.r)
        self.assertEqual(check()['lines']['突破'],10.6)
        self.assertEqual(check()['action'],'已突破')
        self.q['points'][-1]['lots']=600
        self.assertEqual(check()['action'],'等待再突破')
        self.q['points'][-1].update(time='09:58',lots=700)
        self.assertEqual(check()['action'],'待核实')
        self.q['points'].append(dict(time='10:01',price=10.7,lots=800))
        self.assertEqual(check()['action'],'等待再突破')
        self.q['at']=self.date+'T14:31:00+08:00'
        self.assertEqual(check()['action'],'窗口已结束')
        self.q['stale']=True
        self.assertEqual(check()['action'],'待更新')

    def test_hold_t1_open_stop_and_deadline(self):
        holding=dict(cost=10,buyDate=self.date,qty=100)
        def check():return intraday.position(self.q,holding,self.r,{b['date'] for b in self.q['history']})
        self.bar['open']=10.2
        self.assertEqual(check()['age'],0)
        self.assertEqual(check()['action'],'持有')
        holding['buyDate']=self.hist[-1]['date']
        self.assertIn('盈利退出',check()['reason'])
        self.bar['open']=9.99
        self.assertIn('低开',check()['reason'])
        self.bar.update(open=10,low=9.69)
        self.assertEqual(check()['lines']['止损'],9.7)
        self.assertIn('止损',check()['reason'])
        self.bar.update(low=10)
        self.assertEqual(check()['action'],'持有')
        holding['buyDate']=self.hist[-3]['date']
        self.q['at']=self.date+'T14:55:00+08:00'
        self.assertIn('持仓期限',check()['reason'])
        holding['buyDate']=''
        self.assertEqual(check()['action'],'待补录')

    def test_trail_vwap_and_amount(self):
        data=dict(date='20250102',data=['0930 10 100 100000','1000 11.6 200 216000','1001 10.2 300 318000'])
        self.q['points']=minute_points(dict(data=data),self.date,'20250102100200')
        self.assertAlmostEqual(self.q['points'][-1]['vwap'],10.6)
        held=dict(cost=10,buyDate=self.hist[-1]['date'],qty=100)
        result=intraday.position(self.q,held,dict(self.r,trail=.75),{b['date'] for b in self.q['history']})
        self.assertIn('跌破分时均价',result['reason'])
        data['data']+=['1500 10 500 500000','1530 10 600 600000']
        with patch.object(server,'turnovers',{}),patch.object(server,'query',return_value={'data':{self.symbol:{'data':[data]}}}):
            self.assertEqual(server.session_amount(self.symbol,self.date),500000)

    def test_binding_live_and_draft(self):
        a=engine.read('account.json')
        self.assertIn(intraday.NAME,a['intraday'])
        draft=dict(name='测试波幅',rule=dict(self.r,factor=.7),assumptions=[],missing=[],unsupported=[])
        self.assertTrue(parse_draft(json.dumps(draft),server.number)['executable'])
        with self.assertRaises(ValueError):intraday.validate(dict(self.r,start='12:00'),server.number)
        with self.assertRaises(ValueError):intraday.validate(dict(self.r,extra=True),server.number)
        server.dispatch('/api/rule',dict(self.r,name='波幅副本'))
        server.dispatch('/api/account',dict(symbol=self.symbol,qty=0,cost=0,capital=a['capital'],rule=intraday.NAME))
        with patch.object(server,'download_live',return_value=self.q),patch.object(server,'session_amount',return_value=4e8):
            result=server.live_quote(self.symbol)
            self.assertEqual(result['current_action']['action'],'买入')
            self.assertGreater(result['current_action']['n'],0)
            self.assertEqual(result['marker']['side'],'B')
        self.assertEqual(engine.read('account.json')['stocks'][self.symbol]['qty'],0)
        server.dispatch('/api/account',dict(symbol=self.symbol,qty=100,cost=10,buyDate=self.date,capital=a['capital'],rule=intraday.NAME))
        self.assertEqual(engine.read('account.json')['stocks'][self.symbol]['buyDate'],self.date)
        self.assertNotIn(intraday.NAME,[row['rule'] for row in server.dispatch('/api/compare',dict(symbol=self.symbol,days=60))['reports']])
        self.assertEqual(next(i for i in engine.dashboard()['items'] if i['symbol']==self.symbol)['trades'],[])

    def test_scan_restore_and_monitor(self):
        with patch.object(server,'scan_state',{}),patch.object(server,'stop_scan',threading.Event()), \
                patch.object(server,'snapshot',return_value=dict(stocks={self.symbol:'测试','sh600001':'ST测试'})), \
                patch.object(server,'download_daily',return_value=(self.index,'')),patch.object(server,'market_history',return_value=self.hist), \
                patch.object(server,'session_amount',return_value=4e8),patch.object(server,'download_live',return_value=self.q):
            server.dispatch('/api/screen/start',dict(rule=intraday.NAME,days='2y'))
            for _ in range(300):
                s=server.dispatch('/api/screen/status',{})
                if s['status']!='扫描中':break
                time.sleep(.01)
            self.assertEqual((s['status'],s['done'],s['matched']),('已完成',2,1))
            server.scan_state.clear()
            server.restore_scan()
            self.assertEqual(server.dispatch('/api/screen/monitor',{})['rows'][0]['symbol'],self.symbol)
            result=server.dispatch('/api/screen/monitor',dict(symbols=[self.symbol]))
            self.assertEqual(result['rows'][0]['action'],'已突破')

    def test_wave_index_fallback(self):
        with patch.object(server,'download_daily',side_effect=OSError()),patch.object(server,'fresh_quote',return_value=self.q):
            self.assertEqual(server.wave_daily_index(),self.hist)
            self.q['stale']=True
            with self.assertRaises(ValueError):server.wave_daily_index()

    def test_index_gate_skips_universe(self):
        self.index[-1]['close']=90
        with patch.object(server,'scan_state',{}),patch.object(server,'stop_scan',threading.Event()), \
                patch.object(server,'snapshot') as fetch,patch.object(server,'download_daily',return_value=(self.index,'')):
            server.dispatch('/api/screen/start',dict(rule=intraday.NAME))
            for _ in range(300):
                s=server.dispatch('/api/screen/status',{})
                if s['status']!='扫描中':break
                time.sleep(.01)
            self.assertEqual(s['status'],'已完成')
            self.assertIn('沪深300',s['filterNote'])
            fetch.assert_not_called()

    def test_wave_ui(self):
        if not shutil.which('node') or subprocess.run(['node','-e',"require.resolve('jsdom')"],capture_output=True).returncode:
            self.skipTest('Requires Node and jsdom')
        server.dispatch('/api/account',dict(symbol=self.symbol,qty=0,cost=0,capital=100000,rule=intraday.NAME))
        with patch.object(server,'download_live',return_value=self.q),patch.object(server,'session_amount',return_value=4e8):
            live=server.live_quote(self.symbol)
        subprocess.run(['node','test_intraday.cjs'],input=json.dumps(dict(dashboard=engine.dashboard(),live=live,base=self.base)),
                       text=True,check=True,cwd=server.ROOT)
