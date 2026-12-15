import json
import unittest
from unittest.mock import patch
import engine
import intraday
import server
import strategy_ai
from combinations import pullback_rule
from fixture_data import FixtureCase


class DailyLimitTests(FixtureCase):
    def setUp(self):
        super().setUp()
        self.sym='sh600000'
        self.rule=dict(fast=2,slow=3,weight=20,stop=6,maxHoldDays=3)
        self.rows=[dict(date=f'2024-01-{i:02}',open=10+i/10,close=10+i/10) for i in range(1,13)]

    def test_no_wave_projection_or_mutation(self):
        raw=engine.read('account.json',for_update=True)
        raw['intraday']={intraday.NAME:intraday.DEFAULT}
        raw['stocks'][self.sym]['rule']=intraday.NAME
        server.store('account.json',raw)
        with patch.object(server,'wave_action',side_effect=AssertionError):
            d=engine.dashboard()
            self.assertNotIn('intraday',d['account'])
            h=d['account']['stocks'][self.sym]
            self.assertEqual(h['rule'],'')
            self.assertTrue(h['bindingPaused'])
            server.dispatch('/api/account',dict(symbol=self.sym,qty=h['qty'],cost=h['cost'],rule='',keepPaused=True,capital=raw['capital']))
        stored=engine.read('account.json',for_update=True)
        self.assertEqual(stored['stocks'][self.sym]['rule'],intraday.NAME)
        self.assertEqual(stored['intraday'],raw['intraday'])
        for api in ('wave/test','screen/monitor','batch-rule','rule','screen/start'):
            with self.assertRaises((ValueError,KeyError)):
                server.dispatch('/api/'+api,dict(intraday.DEFAULT,rule=intraday.NAME,symbols=[self.sym],name='隐藏'))
        self.assertNotIn('range_breakout',strategy_ai.DRAFT_SYSTEM)

    def test_time_exit_same_across_replay_and_actual(self):
        r=engine.replay(self.rows[3:],self.rule,100000,warmup=self.rows[:3])
        first,sale=r['trades'][0],next(t for t in r['trades'] if t['qty']<0 and 'reason' in t)
        self.assertEqual(first['date'],self.rows[3]['date'])
        self.assertEqual(sale['signal'],self.rows[5]['date'])
        self.assertEqual(sale['date'],self.rows[6]['date'])
        self.assertEqual(sale['price'],self.rows[6]['open'])
        for qty in (100,300):
            p=dict(qty=qty,buyDate=first['date'])
            sig=engine.holding_signal(self.rows[:6],self.rule,p)
            self.assertEqual(sig['heldDays'],3)
            self.assertEqual(engine.order(sig,10,qty,0,100000),-qty)
            self.assertNotIn('timed',engine.holding_signal(self.rows[:5],self.rule,p))
        self.assertTrue(server.scan_item('sh600000','测试',self.rows[:6],3,self.rule,100000)['signalLabel'].endswith('清仓条件'))
        self.assertEqual(engine.holding_signal(self.rows,self.rule,dict(qty=100))['stage'],'unknown')

    def test_template_copy_and_validation(self):
        a=engine.read('account.json')
        for name,original in a['rules'].items():
            cmd=dict(original,name=name+'副本',saveAs=True)
            server.dispatch('/api/rule',cmd)
            self.assertEqual(engine.read('account.json')['rules'][cmd['name']],original)
            with self.assertRaises(ValueError):server.dispatch('/api/rule',dict(cmd,name=name))
        for spec in (self.rule,pullback_rule()):
            for limit in (-1,0,1.2,501,True):
                with self.assertRaises(ValueError):server.dispatch('/api/rule',dict(spec,maxHoldDays=limit,name='无效期限'))
        capped=dict(pullback_rule(),maxHoldDays=3)
        self.assertEqual(strategy_ai.validate_rule(capped,server.number),capped)
        self.assertEqual(engine.read('account.json')['stocks'],a['stocks'])
