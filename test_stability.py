from datetime import datetime
from unittest.mock import patch
from zoneinfo import ZoneInfo
from fixture_data import FixtureCase
import history_evidence as evidence
import industries
import server


class StabilityTests(FixtureCase):
    def test_gap_sources_are_separate_and_reusable(self):
        dates=['2026-12-%02d'%i for i in range(7,12)]
        history=[dict(date=dates[1])]
        def records(root,kind,online):
            if kind=='listing':return {'600000':dates[1]}
            return {'600000':[[dates[2]+'T09:30:00',dates[2]+'T15:00:00'],
                              [dates[4]+'T10:00:00',dates[4]+'T15:00:00']]}
        with patch.object(evidence,'records',records),patch.object(evidence,'traded_dates',return_value={dates[3]}) as probe:
            for allow in (True,False):
                result=evidence.diagnose(server.DATA,'sh600000',history,dates,online=True,probe=allow)
                for tag,day in zip(('上市时间不足','停牌记录覆盖','数据源缺失','缺口待核实'),dates[1:]):
                    self.assertTrue(any(tag in m and day in m for m in result.split('；')))
            probe.assert_called_once_with('sh600000',dates[3:])
        self.assertEqual(len(history),1)

    def test_sector_chunks_and_partial_directory(self):
        symbols=['sh%06d'%(600000+i) for i in range(45)]
        codes={'板块'+str(i):str(881000+i) for i in range(90)}
        items={n:dict(code=c,name=n) for n,c in codes.items()}
        with patch.object(industries,'page',return_value=''),patch.object(industries,'table',return_value=(codes,items)),patch.object(industries,'classify',return_value='板块0'):
            self.assertEqual(len(industries.fetch(server.DATA,symbols,'test')['groups']),45)
        self.assertFalse(industries.valid_directory(dict(list(codes.items())[:50])))
        catalog={symbols[-1]:dict(sector='原分类')}
        industries.cover_catalog(server.DATA,catalog)
        self.assertEqual(catalog[symbols[-1]],dict(parentSector='原分类',sector='板块0'))

    def test_industry_fetch_reads_second_page(self):
        codes={'板块'+str(i):str(881000+i) for i in range(90)}
        first={n:dict(code=c,name=n) for n,c in list(codes.items())[:50]}
        second={n:dict(code=c,name=n) for n,c in list(codes.items())[50:]}
        html='<span class="page_info">1/2</span>'
        with patch.object(industries,'page',side_effect=[html,html]) as get, \
                patch.object(industries,'table',side_effect=[(codes,first),(codes,second)]), \
                patch.object(industries.time,'sleep'):
            result=industries.fetch(server.DATA,[],'test')
        self.assertEqual(len(result['rows']),90)
        self.assertTrue(result['done'])
        self.assertEqual(get.call_args_list[1].args[0],
                         'https://q.10jqka.com.cn/thshy/index/page/2/')

    def test_resume_prior_close_once(self):
        clock=datetime(2026,12,15,9,tzinfo=ZoneInfo('Asia/Shanghai'))
        with patch.object(server,'update_tail',return_value=True) as tail,patch.object(server,'refresh_fund',return_value=True):
            for _ in range(2):server.run_close(clock,catch_up=True)
            self.assertEqual(tail.call_count,5)
            self.assertEqual(server.close_status()['date'],'2026-12-14')

    def test_newest_valid_price_for_cash(self):
        clock=datetime(2026,12,15,10,tzinfo=ZoneInfo('Asia/Shanghai'))
        symbol='sh600000'
        q=dict(price=20,at=clock.isoformat())
        old=dict(price=19,at=clock.replace(hour=9,minute=59).isoformat())
        with patch.object(server,'datetime',wraps=datetime) as d,patch.object(server,'quote_cache',{symbol:(0,q)}),patch.object(server,'live_cache',{symbol:(0,old)}):
            d.now.return_value=clock
            self.assertEqual(server.cash_price(symbol),20)
            q['stale']=True
            self.assertEqual(server.cash_price(symbol),19)
            old['stale']=True
            self.assertEqual(server.cash_price(symbol),server.engine.confirmed_bars(symbol)[-1]['close'])
