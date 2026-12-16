import json
import threading
from unittest.mock import patch
import engine
import server
from fixture_data import FixtureCase


class FeeTests(FixtureCase):
    def setUp(self):
        super().setUp()
        self.zero=dict.fromkeys(engine.DEFAULT_FEES,0)
        self.custom=dict(commission=2.5,minimum=1,stamp=4,transfer=.2,slippage=.1)

    def test_standard_and_zero(self):
        for n,expected in [(1000,5.1),(-1000,10.1),(2000,6.2),(-2000,16.2)]:
            fill,parts=engine.execution(10,n,engine.DEFAULT_FEES)
            self.assertEqual(fill,10)
            self.assertAlmostEqual(parts['fee'],expected)
            self.assertEqual(engine.execution(10,n,self.zero)[1]['fee'],0)

    def test_cash_limit_and_execution(self):
        for rates in (self.zero,self.custom,dict(self.custom,minimum=20)):
            fill,parts=engine.execution(10,100,rates)
            needed=fill*100+parts['fee']
            sig=dict(fraction=1)
            self.assertEqual(engine.order(sig,10,0,needed,10000,100,rates),100)
            self.assertEqual(engine.order(sig,10,0,needed-.01,10000,100,rates),0)

    def test_round_trip_cost_identity(self):
        history=[dict(date=str(i),open=10,close=p) for i,p in enumerate([8,9,10,8,8])]
        rule=dict(fast=2,slow=3,weight=50,stop=5)
        result=engine.replay(history[3:],rule,20000,warmup=history[:3],rates=self.custom)
        buy,sale=result['trades']
        self.assertAlmostEqual(buy['price'],10.01)
        self.assertAlmostEqual(sale['price'],9.99)
        self.assertEqual(result['slippage'],20)
        self.assertEqual(buy['stamp'],0)
        self.assertEqual(sale['stamp'],4)
        self.assertEqual(result['gross'],0)
        self.assertEqual(result['win'],0)
        self.assertAlmostEqual(result['curve'][-1],20000-result['fees']-20,places=2)
        self.assertEqual(result['total'],round(-(result['fees']+20)/200,2))
        self.assertEqual(engine.replay(history[3:],rule,20000,warmup=history[:3],rates=self.zero)['total'],0)

    def test_fee_validation_and_isolation(self):
        path=server.DATA/'account.json'
        before=json.loads(path.read_bytes())
        for data in [{},dict(self.custom,stamp=-1),dict(self.custom,commission=True),dict(self.custom,slippage=100),
                     dict(self.custom,transfer=float('nan')),dict(self.custom,minimum='0'),dict(self.custom,other=0)]:
            with self.assertRaises(ValueError):server.dispatch('/api/fees',data)
        self.assertEqual(json.loads(path.read_bytes()),before)
        server.dispatch('/api/fees',self.custom)
        self.assertEqual(json.loads(path.read_bytes()),dict(before,feeRates=self.custom))
        self.assertEqual(engine.dashboard()['account']['feeRates'],self.custom)

    def test_snapshot_consistency(self):
        server.dispatch('/api/fees',self.custom)
        symbol='sh600000'
        snapshot=server.batch_snapshot(dict(symbols=[symbol]))
        rule=snapshot['account']['stocks'][symbol]['rule']
        report=server.dispatch('/api/test',dict(symbol=symbol,rule=rule,days=120))
        self.assertGreater(report['fees'],0)
        self.assertEqual(report['feeRates'],self.custom)
        server.dispatch('/api/fees',self.zero)
        rows=[]
        server.batch_worker(snapshot,120,[symbol],threading.Event(),lambda *args:None,rows.append)
        for key in ('gross','total','fees','slippage','feeRates','holdout'):
            self.assertEqual(rows[0][key],report[key])
        zero=server.dispatch('/api/test',dict(symbol=symbol,rule=rule,days=120))
        self.assertEqual(zero['gross'],zero['total'])
        self.assertEqual(zero['fees'],0)
        history=engine.bars(symbol)
        with patch.object(server,'scan_state',dict(feeRates=self.custom)),patch.object(server,'market_history',return_value=history):
            kind,row=server.evaluate_scan_stock(symbol,'测试',[b['date'] for b in history[-120:]],snapshot['account']['rules'][rule],snapshot['account']['capital'],30)
        self.assertEqual(kind,'valid')
        self.assertEqual(row['fees'],report['fees'])

    def test_research_estimates_use_account_fees(self):
        rates=dict(commission=.85,minimum=1,stamp=5,transfer=.1,slippage=0)
        item=dict(price=10,qty=500,cost=9,date='2026-12-15',n=100)
        live=dict(price=11,at='2026-12-16T10:00:00',current_action=dict(n=-200,temporary=True))
        ctx=server.stock_cost_context(dict(feeRates=rates),item,live)
        self.assertEqual(ctx['feeRates'],rates)
        estimates=ctx['estimates']
        self.assertEqual(estimates['closing_plan']['buy_total'],1001.01)
        self.assertEqual(estimates['closing_plan']['stamp'],0)
        self.assertEqual(estimates['closing_plan']['break_even_quote'],10.03)
        self.assertEqual(estimates['latest_plan']['sell_net'],2197.88)
        self.assertEqual(estimates['latest_plan']['net_profit'],397.88)
        self.assertEqual(estimates['hypothetical_full_sale']['shares'],500)
        stale=server.stock_cost_context({},item,dict(live,stale=True))['estimates']
        self.assertNotIn('latest_plan',stale)
        self.assertEqual(stale['hypothetical_full_sale']['quote'],10)
        self.assertEqual(server.stock_cost_context({},dict(item,qty=0,n=0),None)['estimates'],{})

    def test_break_even_is_minimum_cent(self):
        for rates in (self.custom,self.zero,engine.DEFAULT_FEES):
            for n in (100,10000):
                result=engine.trade_estimate(23.45,n,rates)
                fill,fees=engine.execution(23.45,n,rates)
                outlay=fill*n+fees['fee']
                quote=result['break_even_quote']
                for price,expected in [(quote,True),(quote-.01,False)]:
                    paid,costs=engine.execution(price,-n,rates)
                    self.assertEqual(paid*n-costs['fee']>=outlay-1e-8,expected)
