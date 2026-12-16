from unittest.mock import patch
import json
import server
import market_trends as trends
from fixture_data import FixtureCase


def market(day,time='15:15',amount=1000,flow=2):
    at=f'2026-12-{day}T{time}:00+08:00'
    return dict(at=at,amount=amount,up=55,flat=5,down=40,sizes=[dict(name='小盘',day=.15)],
                industry=dict(at=at,count=1,rows={'银行':dict(flow=flow)}))


class Trends(FixtureCase):
    def test_live_turnover_requires_matched_time(self):
        book={}
        for time in ('10:00','11:35','15:20'):
            trends.observe(book,market(11,time))
        for time,expected in [('10:02',True),('10:03',False),('13:00',False),('12:15',True),('15:10',True)]:
            m=market(14,time,1250)
            result=trends.turnover(book,trends.stamp(m['at']),trends.summary(m))
            self.assertEqual(bool(result),expected)
            if expected:self.assertEqual(result['change_pct'],25)
        self.assertFalse(trends.observe(book,market(12)))
        self.assertFalse(trends.observe(book,market(14,'09:25')))
        self.assertFalse(trends.observe(book,dict(market(14),stale=True)))
        self.assertFalse(trends.observe(book,market(14,amount=0)))

    def test_sector_gap_breaks_streak(self):
        book={}
        for day in (10,14,15):
            trends.observe(book,market(day,flow=day))
        m=market(16,'13:30')
        h,_=trends.compare(book,m,trends.summary(m),{},None)
        self.assertEqual(h['ths_flow_yi']['by_sector_newest_first']['银行'],[15,14])
        self.assertEqual(len(h['recent_closes']),3)
        self.assertNotIn('prior_session_turnover',h)
        self.assertNotIn('previous',h)

    def test_comparison_permissions_and_baseline(self):
        cfg=dict(enabled=True,model='test',holdingInsight=True)
        old=market(15)
        portfolio=dict(positions=[dict(symbol='sh600000',qty=400,cost=10,label='银行',gap=-1,weight_pct=12,action='持有'),
                                  dict(symbol='sz000001',weight_pct=4)])
        account=server.read('account.json')
        data=dict(answer='后市展望\n观察上涨占比是否过半',snapshot_at=old['at'],generated_at=old['at'])
        record=dict(started=1,config=server.insight_key(cfg,account),scope=server.insight_key(cfg,{}),
                    baseline=trends.snapshot(old,portfolio),period=['2026-12-15','收盘总结',None],response=dict(data=data,failed=False))
        server.remember_insight(record)
        m=dict(market(16),up=60,down=35)
        current=dict(positions=[dict(symbol='sh600000',label='金融',gap=.2,action='减仓')])
        ctx={}
        server.add_comparison(cfg,account,m,current,ctx,{})
        h=ctx['history']
        self.assertEqual(h['previous']['up_delta_pp'],5)
        self.assertIn('过半',h['previous']['outlook'])
        self.assertEqual(h['previous_positions']['positions']['sh600000']['action'],'持有')
        for word in ('qty','cost','sz000001','gap'):
            self.assertNotIn(word,json.dumps(ctx))
        self.assertNotIn('baseline',server.close_history()[0])
        server.clear_insight()
        ctx={}
        server.add_comparison(cfg,account,m,current,ctx,{})
        self.assertIn('previous_positions',ctx['history'])
        ctx={}
        server.add_comparison(dict(cfg,holdingInsight=False),{},m,None,ctx,{})
        self.assertNotIn('previous_positions',ctx.get('history',{}))
        self.assertNotIn('sh600000',(server.DATA/trends.FILE).read_text())

    def test_relative_close_series_is_scoped_and_gap_safe(self):
        point=dict(at=market(16)['at'],positions={'sh600000':dict(label='银行',gap=-1)})
        archive={}
        for day in (10,14,15):
            archive[f'2026-12-{day}']=dict(scope='a',baseline=dict(point,at=market(day)['at']))
        self.assertEqual(trends.relative_history(archive,'b',point),{})
        history=trends.relative_history(archive,'a',point)
        self.assertEqual(len(history['sh600000']['gap_pp']),2)
        archive['2026-12-15']['baseline']['positions']={'sh600000':dict(label='金融',gap=-1)}
        self.assertEqual(trends.relative_history(archive,'a',point),{})

    def test_close_collection_reuses_snapshot_without_model(self):
        m=market(15)
        server.store('overview.json',m)
        with patch.object(server,'attach_industry',return_value=m),patch.object(server,'snapshot',side_effect=AssertionError),patch.object(server.models,'chat',side_effect=AssertionError):
            self.assertTrue(server.collect_market_close(trends.stamp(m['at'])))
        self.assertEqual(server.read(trends.FILE)['2026-12-15']['flows']['银行'],2)
