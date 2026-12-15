import threading
from unittest.mock import patch
import server
import engine
import strategy_ai
from combinations import pullback_rule
from fixture_data import FixtureCase


class DailyControls(FixtureCase):
    def setUp(self):
        super().setUp()
        self.rule=dict(fast=2,slow=3,weight=20,stop=60)
        self.rows=[dict(date=f'2024-02-{i:02}',open=p,close=p,volume=1000)
                   for i,p in enumerate([7,8,9,10,11,12,13,14,15,16,17,18],1)]
        self.opts=dict(stopLossPct=5,takeProfitPct=10,trailPct=6,marketDays=3,cooldownDays=2)
        self.pos=dict(qty=100,cost=10,buyDate=self.rows[3]['date'])

    def test_cost_triggers_and_high_water(self):
        def signal(closes,**opts):
            rows=[dict(b,close=v) for b,v in zip(self.rows,closes)]
            return engine.holding_signal(rows,dict(self.rule,**opts),self.pos,[])
        self.assertIn('止损',signal([7,8,9,10,9.5],stopLossPct=5,marketDays=3)['reason'])
        self.assertIn('止盈',signal([7,8,9,10,11],takeProfitPct=10)['reason'])
        self.assertIn('回落',signal([7,8,15,10,12,11.4],trailPct=5)['reason'])
        self.assertFalse(signal([7,8,15,10,10,9.4],trailPct=5).get('risk'))
        self.assertFalse(signal([7,8,15,10,10.1,10.2],trailPct=5).get('risk'))

    def test_next_open_and_cooldown(self):
        rule=dict(self.rule,takeProfitPct=9,cooldownDays=2)
        report=engine.replay(self.rows[3:],rule,100000,warmup=self.rows[:3])
        trades=report['trades']
        sale=next(t for t in trades if t.get('reason'))
        self.assertIn('止盈',sale['reason'])
        self.assertEqual((sale['signal'],sale['date'],sale['price']),('2024-02-05','2024-02-06',12))
        self.assertEqual(trades[trades.index(sale)+1]['date'],'2024-02-09')
        for count,blocked in [(6,True),(7,True),(8,False)]:
            sig=engine.holding_signal(self.rows[:count],rule,dict(qty=0,lastExitDate=sale['date']))
            self.assertEqual(bool(sig.get('blocked')),blocked)

    def test_index_alignment_and_no_lookahead(self):
        rule=dict(self.rule,marketDays=3)
        index=[dict(b,close=30-i) for i,b in enumerate(self.rows)]
        self.assertFalse(server.formal_replay(self.rows,9,rule,100000,100,index)['trades'])
        index[4]['close']=40
        r=server.formal_replay(self.rows,9,rule,100000,100,index)
        self.assertEqual(r['trades'][0]['date'],self.rows[5]['date'])
        self.assertFalse(server.scan_item('sh600000','测试',self.rows,9,rule,100000,index)['entry'])
        with self.assertRaisesRegex(ValueError,'沪深300'):
            server.formal_replay(self.rows,9,rule,100000,100,index[1:])
        sig=engine.holding_signal(self.rows,rule,self.pos,index)
        self.assertEqual(engine.order(sig,18,100,100000,100000),0)
        self.assertLess(engine.order(sig,18,2000,100000,100000),0)
        self.assertTrue(engine.holding_signal(self.rows,rule,dict(qty=0),[])['blocked'])

    def test_options_roundtrip_and_account(self):
        spec=dict(pullback_rule(),**self.opts)
        self.assertEqual(strategy_ai.validate_rule(spec,server.number),spec)
        for key in self.opts:
            with self.assertRaises(ValueError):strategy_ai.validate_rule(dict(spec,**{key:0}),server.number)
        server.dispatch('/api/rule',dict(name='测试风控',**spec))
        account=engine.read('account.json')
        self.assertEqual(account['rules']['测试风控'],spec)
        cmd=dict(symbol='sh600000',capital=account['capital'],rule='测试风控',cost=0,qty=0,lastExitDate='2024-02-06')
        server.dispatch('/api/account',cmd)
        self.assertEqual(engine.read('account.json')['stocks']['sh600000']['lastExitDate'],'2024-02-06')
        server.dispatch('/api/account',dict(cmd,qty=100,cost=10,buyDate='2024-02-09'))
        self.assertNotIn('lastExitDate',engine.read('account.json')['stocks']['sh600000'])
        result=server.dispatch('/api/test',dict(rule='测试风控',symbol='sh600000',days=60))
        snapshot=server.batch_snapshot(dict(symbols=['sh600000']))
        rows=[]
        server.batch_worker(snapshot,60,snapshot['symbols'],threading.Event(),lambda *args:None,rows.append)
        self.assertEqual(rows[0]['total'],result['total'])
        self.assertEqual(rows[0]['count'],result['count'])

    def test_market_screen_and_live_block_adds_only(self):
        rule=dict(self.rule,marketDays=3)
        market=engine.market_flags(self.rows,3)
        self.assertEqual(server.formal_replay(self.rows,9,rule,100000,100,self.rows),
                         server.formal_replay(self.rows,9,rule,100000,100,market))
        with patch.object(server,'live_quote',return_value=dict(stale=False,history=self.rows)):
            sig=server.daily_live_signal(self.rows,rule,dict(qty=0),False)
            self.assertGreater(sig['fraction'],0)
        with patch.object(server,'live_quote',return_value=dict(stale=True)):
            sig=server.daily_live_signal(self.rows,rule,dict(qty=0),False)
            self.assertTrue(sig['blocked'])
        normal=engine.signal(self.rows,rule)
        blocked=engine.holding_signal(self.rows,rule,self.pos,[])
        for qty in [100,1100,1150,1300]:
            self.assertEqual(engine.order(blocked,18,qty,100000,100000),
                             min(0,engine.order(normal,18,qty,100000,100000)))
