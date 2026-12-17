from fixture_data import FixtureCase
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch
import engine
import server


class WarmupTests(FixtureCase):
    def setUp(self):
        super().setUp()
        self.account=engine.read('account.json')
        self.symbol=next(iter(self.account['stocks']))
        self.history=engine.bars(self.symbol)
        self.rule=dict(fast=2,slow=3,weight=50,stop=10)

    def test_first_open_uses_only_previous_close(self):
        rows=[dict(date=str(i),open=p,close=p) for i,p in enumerate([10,11,12,13,14,15])]
        result=server.formal_replay(rows,3,self.rule,100000,100)
        self.assertEqual(result['begin'],'3')
        self.assertEqual(result['end'],'5')
        self.assertEqual(len(result['curve']),3)
        trade=result['trades'][0]
        self.assertEqual((trade['signal'],trade['date'],trade['price']),('2','3',13))
        self.assertEqual(result['curve'][0],round(100000-13*trade['qty']*.00031,2))
        rows[3]['close']=1
        changed=server.formal_replay(rows,3,self.rule,100000,100)
        self.assertEqual(changed['trades'][0],trade)
        with self.assertRaises(ValueError):
            server.formal_replay(rows[1:],3,self.rule,100000,100)

    def test_short_window_and_tail_start_fully_warmed(self):
        data=server.dispatch('/api/compare',dict(symbol=self.symbol,days=60))
        self.assertEqual(len(data['bars']),60)
        for report in data['reports']:
            rule=self.account['rules'][report['rule']]
            self.assertEqual(report['warmup'],engine.lookback(rule))
            self.assertEqual(report['days'],60)
            self.assertEqual(len(report['curve']),60)
            self.assertEqual(report['begin'],self.history[-60]['date'])
            self.assertEqual(report['end'],self.history[-1]['date'])
            self.assertEqual(report['holdoutDays'],18)
            self.assertEqual(report['holdoutBegin'],self.history[-18]['date'])
            tail=engine.replay(self.history[-18:],rule,self.account['capital'],warmup=self.history[:-18])
            self.assertEqual(report['holdout'],tail['total'])
            self.assertEqual(report['holdoutTrades'],len(tail['trades']))
            self.assertTrue(all(report['begin']<=t['date']<=report['end'] for t in report['trades']))

    def test_batch_rejects_date_gaps(self):
        rule=next(iter(self.account['rules']))
        history=[dict(r) for r in self.history]
        history[-9]['date']='2001-01-01'
        real=engine.bars
        with patch.object(server,'bars',side_effect=lambda s: history if s==self.symbol else real(s)):
            batch=server.scan_strategy(dict(symbols=[self.symbol],rule=rule,days=120))
        self.assertIn('reason',batch[0])

    def test_single_and_draft_warn_about_calendar_gaps_and_use_same_open(self):
        from combinations import pullback_rule
        rows=self.history.copy()
        missing=rows.pop(-10)['date']
        with patch.object(server,'bars',side_effect=lambda s: rows if s==self.symbol else engine.bars(s)):
            args=dict(symbol=self.symbol,days=60)
            result=server.dispatch('/api/compare',args)
            draft=server.test_strategy_draft(dict(args,rule=pullback_rule()))
            self.assertIn(missing,result['calendar_warning'])
            self.assertEqual(draft['calendar_warning'],result['calendar_warning'])
            self.assertEqual(draft['buy_hold'],result['reports'][0]['buy_hold'])
            self.assertEqual(draft['buy_hold'],round((rows[-1]['close']/rows[-60]['open']-1)*100,2))

    def test_page_join_and_adjustment_guard(self):
        rows=self.history[-110:]
        page=[[r[k] for k in ('date','open','close','high','low','volume')] for r in rows[:13]]
        response={'data':{self.symbol:{'qfqday':page}}}
        with tempfile.TemporaryDirectory() as temp,patch.object(server,'DATA',Path(temp)),patch.object(server,'query',return_value=response) as fetch:
            self.assertEqual(server.with_prior_bars(self.symbol,rows[10:],110),rows)
            self.assertEqual(server.with_prior_bars(self.symbol,rows[10:],110),rows)
            self.assertEqual(fetch.call_count,1)
            rows[10]['close']+=1
            with patch.object(server,'download_daily',side_effect=OSError('offline')):
                self.assertEqual(server.with_prior_bars(self.symbol,rows[10:],110),rows[10:])
