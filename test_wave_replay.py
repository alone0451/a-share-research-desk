from unittest.mock import patch
import json
import engine
import intraday
import server
import wave_replay as replay
from fixture_data import FixtureCase


class ReplayTests(FixtureCase):
    def setUp(self):
        super().setUp()
        self.enterContext(patch.object(intraday,'ENABLED',True))
        self.hist=engine.bars('sh600000')[-130:]
        self.index=[dict(day,close=i+1) for i,day in enumerate(self.hist)]
        for b in self.hist:b.update(open=10,close=10,high=11,low=9,volume=80000000)
        self.rule=dict(intraday.DEFAULT)
        self.days=[b['date'] for b in self.hist[-5:]]
        self.raw=[]
        for day in self.days:
            for t in [replay.clock(m) for start in (570,780) for m in range(start+5,start+121,5)]:
                self.raw.append(dict(day=day+' '+t,open=10,close=10,low=10,high=10,volume=1000000,amount=10000000))
        self.raw[0].update(low=9.5,high=10.5)
        self.raw[48+5].update(high=10.7,close=10.7,volume=30000000,amount=309000000)
        self.raw[48+6].update(open=10.8,high=10.9,low=8)
        self.raw[96].update(open=11,high=11)
        self.minutes=replay.group(self.raw,5)
        for b in self.hist[-5:]:
            rows=self.minutes[b['date']]
            b.update(open=rows[0]['open'],high=max(r['high'] for r in rows),low=min(r['low'] for r in rows))

    def report(self,limit=0):
        return replay.replay(self.hist,self.index,self.minutes,self.rule,'示例',100000,100,5,limit)

    def test_next_open_t1_fees_and_win(self):
        r=self.report()
        self.assertEqual(r['days'],4)
        buy,sell=r['trades']
        self.assertEqual((buy['signal'],buy['price'],buy['qty']),('10:00',10.8,1300))
        self.assertEqual((sell['date'],sell['time'],sell['price']),(self.days[2],'09:30',11))
        self.assertEqual(r['count'],1)
        self.assertEqual(r['win'],100)
        self.assertAlmostEqual(sell['pnl'],260-r['fees'],places=2)
        self.assertGreater(r['drawdown'],0)
        self.assertEqual(self.report(2)['trades'],[])

    def test_cross_volume_not_end_volume(self):
        self.minutes[self.days[1]][5]['volume']=1000000
        self.minutes[self.days[1]][5]['amount']=10000000
        self.assertEqual(self.report()['trades'],[])
        self.assertEqual(self.report()['filters']['上穿时量能不足'],1)

    def test_gap_and_incomplete_recent(self):
        self.minutes.pop(self.days[2])
        self.assertEqual(self.report()['days'],1)
        self.assertIn(self.days[2],self.report()['warning'])
        self.minutes.pop(self.days[-1])
        with self.assertRaises(ValueError):self.report()

    def test_mismatch_and_duplicate(self):
        self.assertNotIn(self.days[0],replay.group(self.raw[1:],5))
        self.assertNotIn(self.days[0],replay.group(self.raw[:1]+self.raw,5))
        self.hist[-1]['high']=15
        with self.assertRaisesRegex(ValueError,'不一致'):self.report()

    def test_one_minute_closing_auction_and_cutoff(self):
        times=[replay.clock(m) for base in (570,780) for m in range(base+1,base+121)]
        rows=[dict(self.raw[0],day=self.days[0]+' '+t) for t in times[:-3]+['15:00']]
        self.assertEqual(len(replay.group(rows,1)[self.days[0]]),238)
        with self.assertRaises(ValueError):replay.group(rows[:-1],1)
        with self.assertRaises(ValueError):replay.group(rows[:10]+rows[11:],1)

    def test_stop_trailing_and_timed_exit(self):
        bars,_,_=replay.align(self.minutes[self.days[-1]],self.hist[-1])
        def exit_at(age):return replay.sell(bars,age,10,10,1,self.rule)
        self.assertEqual(exit_at(3)[:2],(47,'14:55'))
        bars[1].update(close=11.6,vwap=10.8)
        bars[2].update(close=10.3,vwap=10.5)
        self.assertEqual(exit_at(1)[0],3)
        bars[2]['low']=9.5
        self.assertIn('止损',exit_at(1)[2])

    def test_api_cache_no_mutation(self):
        account=(server.DATA/'account.json').read_bytes()
        request=dict(symbol='sh600000',rule=intraday.NAME)
        with patch.object(server,'query',return_value=self.raw) as query,patch.object(engine,'confirmed_bars',side_effect=lambda s:self.index if s=='sh000300' else self.hist):
            r=server.dispatch('/api/wave/test',request)
            self.assertEqual(r['count'],1)
            self.assertEqual(server.wave_test(request)['trades'],r['trades'])
            self.assertEqual(query.call_count,1)
            query.side_effect=OSError()
            self.assertIn('更新失败',server.wave_test(dict(request,refresh=True))['warning'])
            with self.assertRaises(ValueError):server.wave_test(dict(request,step=3))
            json.dumps(r,allow_nan=False)
        self.assertEqual(account,(server.DATA/'account.json').read_bytes())

    def test_batch_wave_uses_snapshot_and_actual_coverage(self):
        import threading
        snapshot=server.batch_snapshot(dict(symbols=['sh600000'],step=5))
        snapshot['account']['stocks']['sh600000']['rule']=intraday.NAME
        rows=[]
        with patch.object(server,'query',return_value=self.raw),patch.object(engine,'confirmed_bars',side_effect=lambda s:self.index if s=='sh000300' else self.hist):
            server.batch_worker(snapshot,'10y',snapshot['symbols'],threading.Event(),lambda *args:None,rows.append)
        self.assertEqual((rows[0]['step'],rows[0]['days'],rows[0]['count']),(5,4,1))
        self.assertNotIn('trades',rows[0])
