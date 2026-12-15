from datetime import datetime, timedelta, date
from zoneinfo import ZoneInfo
from unittest.mock import patch
import json

from fixture_data import FixtureCase
import industries
import market_insight
import server
import trading_calendar as calendar
from live_quotes import session, quote_stale

NOW=datetime(2026,12,15,15,20,tzinfo=ZoneInfo('Asia/Shanghai'))


class MajorRelease(FixtureCase):
    def test_holiday_and_first_session(self):
        for day in ['2026-01-02','2026-02-23','2026-05-04','2026-06-19','2026-09-25','2026-10-07']:
            instant=datetime.fromisoformat(day+'T10:00:00+08:00')
            self.assertEqual(session(instant),'closed')
        start=datetime.fromisoformat('2026-10-08T08:00:00+08:00')
        self.assertEqual(calendar.previous_weekday(start.date()),date(2026,9,30))
        self.assertFalse(quote_stale(datetime.fromisoformat('2026-09-30T15:00:00+08:00'),start))
        self.assertEqual(server.insight_period(start)[0],date(2026,9,30))
        self.assertEqual(session(start.replace(hour=10)),'trading')
        self.assertEqual(calendar.parse_schedule('2027年休市安排 1月1日休市',2027),set())

    def test_positions_reconcile_with_live_total(self):
        acct=server.read('account.json')
        acct.update(cash=2000,capital=99999)
        quotes=[dict(symbol=s,price=10,at=NOW.isoformat()) for s in acct['stocks']]
        with patch.object(server,'list_quotes',return_value={'quotes':quotes}):
            view=server.portfolio_evidence(acct,{'stocks':{}},NOW)
        self.assertEqual(view['exposure_pct'],60)
        self.assertEqual([r['weight_pct'] for r in view['positions']],[20]*3)
        self.assertNotIn('99999',json.dumps(view))

    def test_model_formats(self):
        for label in ['600000','sh600000','浦发银行（600000）','1. **SH600000**']:
            body,p=market_insight.parse_portfolio('市场\n组合观察：分散\n'+label+'：均线走强',{'sh600000'})
            self.assertEqual(body,'市场')
            self.assertEqual(p['notes'],{'sh600000':'均线走强'})
        raw=json.dumps(dict(market='市场正文',summary='组合',notes={'600000':'测试','sh600001':'忽略'}))
        body,p=market_insight.parse_portfolio('```json\n'+raw+'\n```',{'sh600000'})
        self.assertEqual(body,'市场正文')
        self.assertEqual(p['notes'],{'sh600000':'测试'})
        with self.assertRaises(ValueError):market_insight.parse_portfolio('{"market":',set())

    def test_archive_retention_and_private_mode(self):
        days=[NOW.date()-timedelta(days=n) for n in range(60)]
        for d in reversed([day for day in days if calendar.is_open_day(day)]):
            record=dict(period=[str(d),'收盘总结',None],response=dict(data=dict(answer='解读',portfolio={'summary':'组合'})))
            server.archive_close(record)
        record['response']['data']['answer']='更新'
        server.archive_close(record)
        with patch.object(server.models,'current',return_value={'holdingInsight':True}):
            entries=server.dispatch('/api/market/history',{})
            self.assertEqual(len(entries),30)
            self.assertEqual(entries[0]['answer'],'更新')
            self.assertEqual(entries[0]['portfolio']['summary'],'组合')
        with patch.object(server.models,'current',return_value={}):
            self.assertIsNone(server.close_history()[0]['portfolio'])
        server.clear_insight(purge=True)
        self.assertEqual(server.close_history(),[])

    def test_incremental_and_rebase(self):
        symbol='sh600000'
        rows=server.bars(symbol)
        target=str(date.fromisoformat(rows[-1]['date'])+timedelta(days=1))
        tail=rows[-39:]+[dict(rows[-1],date=target)]
        with patch.object(server,'download_daily',return_value=(tail,'name')) as download:
            self.assertTrue(server.update_tail(symbol,target))
            self.assertTrue(server.update_tail(symbol,target))
            download.assert_called_once_with(symbol,limit=40)
        self.assertEqual(len(server.bars(symbol)),len(rows)+1)
        adjusted=[dict(r,close=r['close']+1) for r in tail]
        with patch.object(server,'download_daily',return_value=(adjusted,'name')),patch.object(server,'refresh_one',return_value=False) as full:
            self.assertFalse(server.update_tail(symbol,'2026-12-15'))
            full.assert_called_once_with(symbol)
        self.assertEqual(server.bars(symbol)[-1],tail[-1])

    def test_close_retries_only_failed_and_runs_once(self):
        with patch.object(server,'update_tail',side_effect=lambda s,t:s!='sh600000') as daily,patch.object(server,'refresh_fund',return_value=True) as reports:
            server.run_close(NOW.replace(hour=14))
            server.run_close(NOW.replace(month=10,day=1))
            daily.assert_not_called()
            server.run_close(NOW)
            server.run_close(NOW)
            self.assertEqual(daily.call_count,5)
            self.assertEqual(server.close_status()['status'],'待重试')
            daily.side_effect=None
            daily.return_value=True
            server.run_close(NOW+timedelta(minutes=16))
            server.run_close(NOW+timedelta(minutes=30))
            self.assertEqual(daily.call_count,6)
            self.assertEqual(reports.call_count,3)
            self.assertEqual(server.close_status()['status'],'已完成')

    def test_merge_only_matching_stationary_snapshot(self):
        codes={'银行':'881155','保险':'881156'}
        rows={k:dict(code=v,day=1) for k,v in codes.items()}
        for period,count in [('2026-12-15/收盘总结/None',2),('2026-12-15/盘中解读/True',1)]:
            old=dict(period=period,count=2,rows=rows)
            new=dict(period=period,rows={'银行':rows['银行']})
            self.assertEqual(len(industries.merge_session(old,new,codes)['rows']),count)
        old=dict(period='2026-12-15/收盘总结/None',count=2,rows=rows)
        new=dict(period=old['period'],rows={'银行':dict(code='881155',day=2)})
        self.assertEqual(len(industries.merge_session(old,new,codes)['rows']),1)
        new.update(period='2026-12-16/收盘总结/None',rows={'银行':rows['银行']})
        self.assertEqual(len(industries.merge_session(old,new,codes)['rows']),1)

    def test_industry_parse_and_fallback(self):
        html='净流入（亿元）<tr><td>1</td><td><a href="/thshy/detail/code/881155/">银行</a></td>'+''.join('<td>'+x+'</td>' for x in '1.2 11 300 -12.5 8 10 20 A B C'.split())+'</tr>'
        codes,rows=industries.table(html)
        self.assertEqual(rows['银行']['flow'],-12.5)
        self.assertEqual(industries.classify('600000 三级行业分类：银行 -- 股份制银行Ⅱ （共9家）','600000',codes),'银行')
        self.assertEqual(industries.classify('600000 三级行业分类：食品饮料 -- 非白酒 -- 啤酒 （共7家）','600000',{'饮料制造'}),'饮料制造')
        detail=industries.detail('银行 881155 板块涨幅 -0.2% 涨跌家数 1 2 资金净流入(亿) -2.8 成交额(亿) 200','银行','881155')
        self.assertEqual(detail['flow'],-2.8)
        m=dict(at=NOW.isoformat(),stocks={},boards=[dict(name='金融行业',day=1)],moves={'sh600000':[2,'大盘']})
        ext=dict(period=server.industry_period(NOW),at=NOW.isoformat(),groups={'sh600000':'银行'},count=2,rows=rows)
        with patch.object(server,'industry_data',return_value=ext):
            partial=server.attach_industry(m,NOW,[])
            self.assertEqual(partial['boards'],m['boards'])
            ext['count']=1
            complete=server.attach_industry(m,NOW,[])
            self.assertEqual(complete['boardSource'],'同花顺')
            holding=server.holding_comparisons(complete,['sh600000'])[0]
            self.assertEqual(holding['gap'],.8)
            self.assertEqual(holding['flow_yi'],-12.5)
            self.assertNotIn('industry',server.attach_industry(m,NOW.replace(hour=10),[]))
