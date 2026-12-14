from fixture_data import FixtureCase
import server
import engine


class PortfolioTests(FixtureCase):
    def test_cash_survives_new_closes_and_repeated_initialization(self):
        original=engine.dashboard()
        server.ensure_account_cash()
        cash=engine.read('account.json')['cash']
        self.assertAlmostEqual(cash,original['cash'])
        rows=engine.bars('sh600000')
        rows[-1]['close']+=2
        engine.CLOSING_HISTORIES['sh600000']=rows
        server.ensure_account_cash()
        current=engine.dashboard()
        self.assertEqual(current['cash'],cash)
        self.assertEqual(current['mv']-original['mv'],200)

    def test_settings_recalibrate_only_for_capital_or_quantity_changes(self):
        server.ensure_account_cash()
        acct=engine.read('account.json')
        cash=acct['cash']
        args=dict(capital=acct['capital'],symbol='sh600000',qty=100,cost=20,rule='')
        server.update('/api/account',args)
        self.assertEqual(engine.read('account.json')['cash'],cash)
        args['capital']+=1000
        server.update('/api/account',args)
        self.assertAlmostEqual(engine.read('account.json')['cash'],cash+1000)
        args['qty']=200
        server.update('/api/account',args)
        self.assertAlmostEqual(engine.read('account.json')['cash'],cash+1000-engine.bars('sh600000')[-1]['close']*100)

    def test_quantity_uses_latest_close_without_erasing_profit(self):
        server.ensure_account_cash()
        rows=engine.bars('sh600000')
        rows[-1]['close']+=5
        engine.CLOSING_HISTORIES['sh600000']=rows
        before=engine.dashboard()
        args=dict(symbol='sh600000',qty=200,capital=before['account']['capital'],cost=10,rule='')
        server.update('/api/account',args)
        after=engine.dashboard()
        self.assertAlmostEqual(before['cash']-after['cash'],100*rows[-1]['close'])
        self.assertAlmostEqual(before['cash']+before['mv'],after['cash']+after['mv'])
        args['capital']+=2000
        server.update('/api/account',args)
        calibrated=engine.dashboard()
        self.assertAlmostEqual(calibrated['cash']+calibrated['mv'],args['capital'])

    def test_reduce_obeys_cap_without_unnecessary_odd_lot_sale(self):
        sig=dict(stage='reduce',fraction=.07)
        for qty,expected in [(350,-200),(305,-100),(210,0),(205,0),(600,-400)]:
            change=engine.order(sig,100,qty,0,300000)
            self.assertEqual(change,expected)
            self.assertLessEqual(qty+change,210)
        self.assertEqual(engine.order(sig,100,80,0,10000),-80)
