import json
from datetime import datetime,timedelta
from unittest.mock import patch
import industries
import server
from fixture_data import FixtureCase


class IndustryIntegrity(FixtureCase):
    def setUp(self):
        super().setUp()
        self.close=datetime.fromisoformat('2026-12-15T15:40:00+08:00')
        self.pre=datetime.fromisoformat('2026-12-16T09:12:00+08:00')
        self.period=server.industry_period(self.close)
        self.codes={f'行业{i}':str(881000+i) for i in range(90)}
        self.items={n:dict(name=n,code=c,flow=1.1,amount=80,up=9,down=2,day=1) for n,c in self.codes.items()}
        self.path=server.DATA/'industry-quotes.json'
        self.old=dict(period=self.period,at=self.close.isoformat(),count=90,rows=self.items,done=True)
        industries.write_cache(self.path,self.old)
        self.enterContext(patch.object(server,'industry_attempt',{}))
        self.enterContext(patch.object(server,'online',True))

    def test_preopen_new_watch_only_updates_mapping(self):
        with patch.object(industries,'request_refresh') as refresh:
            data=server.industry_data(self.pre,['sh600000'],True)
            refresh.assert_called_once_with(server.DATA,['sh600000'],None)
            self.assertEqual(data,self.old)
        with patch.object(industries,'classify',return_value='行业0'),patch.object(industries,'page',return_value='') as page:
            industries.refresh_mapping(server.DATA,['sh600000'])
            self.assertEqual(industries.sector_map(server.DATA)['sh600000'],'行业0')
            self.assertEqual(page.call_count,1)
            self.assertIn('field.html',page.call_args.args[0])
        self.assertEqual(json.loads(self.path.read_bytes()),self.old)

    def test_invalid_or_partial_quote_never_replaces_prior_close(self):
        clock=self.pre.replace(hour=10)
        zero={n:dict(v,amount=0,day=0,flow=0) for n,v in self.items.items()}
        first=dict(list(self.items.items())[:50])
        second=dict(list(self.items.items())[11:51])
        html='<span class="page_info">1/2</span>'
        with patch.object(industries,'datetime',wraps=datetime) as dt,patch.object(industries.time,'sleep'):
            dt.now.return_value=clock
            for pages in [(first,second),(zero,{}),({n:dict(v,flow=0) for n,v in self.items.items()},{}),(dict(self.items,行业0=dict(self.items['行业0'],flow=float('nan'))),{})]:
                with patch.object(industries,'page',side_effect=[html,html]+[OSError()]*3),patch.object(industries,'table',side_effect=[(self.codes,p) for p in pages]):
                    fresh=industries.fetch(server.DATA,[],server.industry_period(clock))
                    self.assertFalse(fresh['published'])
                    self.assertEqual(json.loads(self.path.read_bytes()),self.old)
        industries.write_cache(self.path,dict(self.old,rows=zero))
        self.assertNotIn('industry',server.attach_industry(dict(at=self.close.isoformat()),self.pre,[]))

    def test_valid_complete_replacement_only_in_its_own_session(self):
        clock=self.pre.replace(hour=10)
        with patch.object(industries,'datetime',wraps=datetime) as dt,patch.object(industries,'page',return_value=''),patch.object(industries,'table',return_value=(self.codes,self.items)):
            dt.now.return_value=clock
            self.assertFalse(industries.fetch(server.DATA,[],self.period)['published'])
            self.assertTrue(industries.fetch(server.DATA,[],server.industry_period(clock))['published'])
        self.assertEqual(len(server.industry_data(clock,[])['rows']),90)
        self.assertFalse(server.industry_data(clock+timedelta(minutes=36),[]))
