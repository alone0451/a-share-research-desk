"""Financial semantics, missing data and research-only integration."""
import copy
import json
import math
import shutil
import subprocess
from pathlib import Path
from urllib.parse import parse_qs, urlsplit
from unittest.mock import patch
from fixture_data import FixtureCase
import engine
import server
from fundamentals import financial_history, financial_view, quarters, numeric


def statements(kind='通用'):
    main, balance, income = [], [], []
    for year in range(2022,2027):
        for q, end in enumerate(('03-31','06-30','09-30','12-31'),1):
            if year==2026 and q>3:
                continue
            scale=1+(year-2022)*.1
            meta=dict(SECUCODE='600000.SH',REPORT_DATE=f'{year}-{end}',
                      NOTICE_DATE=f'{year+1}-03-10' if q==4 else f'{year}-{q*3+1:02d}-20',
                      SECURITY_NAME_ABBR='虚构测试公司',ORG_TYPE=kind,CURRENCY='CNY',
                      REPORT_DATE_NAME=f'{year}年{q*3}月',UPDATE_DATE=f'{year}-{end}')
            main.append(dict(meta,TOTALOPERATEREVE=q*100*scale,OPERATE_INCOME_PK=q*100*scale,
                             PARENTNETPROFIT=q*20*scale,KCFJCXSYJLR=q*18*scale,
                             NETCASH_OPERATE_PK=q*25*scale,MLR=q*40*scale,XSMLL=40,
                             XSJLL=22,ROEJQ=q*3,ZCFZL=45,NCO_NETPROFIT=25/22,
                             NET_INTEREST_MARGIN=1.8,NONPERLOAN=.9,BLDKBBL=300,HXYJBCZL=12,NEWCAPITALADER=16))
            balance.append(dict(meta,TOTAL_ASSETS=1000*scale,TOTAL_LIABILITIES=450*scale,
                                MONETARYFUNDS=100*scale,ACCOUNTS_RECE=50*scale,
                                INVENTORY=80*scale,SHORT_LOAN=20*scale,LONG_LOAN=50*scale,
                                BOND_PAYABLE=None,NONCURRENT_LIAB_1YEAR=10*scale))
            income.append(dict(meta,NETPROFIT=q*22*scale))
    return {'RPT_F10_FINANCE_MAINFINADATA':main,'RPT_F10_FINANCE_GBALANCE':balance,
            'RPT_DMSK_FN_BALANCE':balance,'RPT_F10_FINANCE_GINCOME':income}


def source(data):
    def query(url):
        report=parse_qs(urlsplit(url).query)['reportName'][0]
        rows=data[report]
        if isinstance(rows,Exception):
            raise rows
        return dict(result=dict(data=copy.deepcopy(rows)))
    return query


class FinancialTests(FixtureCase):
    def setUp(self):
        super().setUp()
        self.enterContext(patch.object(server,'financial_failures',{}))
        self.raw=statements()
        self.bundle=financial_history('sh600000',source(self.raw))

    def test_actual_periods_yoy_quarters_and_no_ratio_subtraction(self):
        view=financial_view(self.bundle)
        self.assertEqual((len(view['cumulative']),len(view['quarters']),len(view['annual'])),(8,8,3))
        self.assertEqual(view['latest']['date'],'2026-09-30')
        self.assertEqual(view['latest']['notice_date'],'2026-10-20')
        q=view['quarters'][-1]
        self.assertAlmostEqual(q['revenue'],140)
        self.assertAlmostEqual(q['profit'],28)
        self.assertEqual(q['gross_margin'],40)
        self.assertEqual(q['net_margin'],22)
        self.assertIsNone(q['roe'])
        self.assertEqual(q['receivables'],view['latest']['receivables'])
        self.assertEqual(q['yoy']['revenue'],7.69)
        self.assertEqual(view['latest']['cash_profit_ratio'],round(25/22,4))

    def test_missing_preceding_quarter_is_not_treated_as_zero(self):
        rows=[r for r in self.bundle['reports'] if r['date']!='2026-06-30']
        q=quarters(rows)[-1]
        self.assertIsNone(q['revenue'])
        self.assertIsNone(q['gross_margin'])
        self.assertEqual(q['inventory'],self.bundle['reports'][-1]['inventory'])

    def test_negative_base_loss_and_missing_values_are_honest(self):
        raw=self.raw
        for row in raw['RPT_F10_FINANCE_MAINFINADATA']:
            if row['REPORT_DATE']=='2025-09-30':
                row['KCFJCXSYJLR']=-10
                row['NETCASH_OPERATE_PK']=-20
            if row['REPORT_DATE']=='2026-09-30':
                row['XSMLL']='--'
        view=financial_view(financial_history('sh600000',source(raw)))
        self.assertIsNone(view['latest']['yoy']['deducted_profit'])
        self.assertIn('转为盈利',view['analysis']['cards'][1]['detail'])
        self.assertIn('净流入',view['analysis']['cards'][3]['detail'])
        self.assertNotIn('暂无数据',[c['value'] for c in view['analysis']['cards']])
        self.assertIn('净利率',view['analysis']['cards'][2]['detail'])
        self.assertIsNone(numeric(float('nan')))
        self.assertIsNone(numeric(True))
        json.dumps(view,allow_nan=False)

    def test_optional_failure_and_mismatched_dates_do_not_mix_periods(self):
        self.raw['RPT_F10_FINANCE_GINCOME']=OSError('offline')
        self.raw['RPT_F10_FINANCE_GBALANCE']=[r for r in self.raw['RPT_F10_FINANCE_GBALANCE'] if r['REPORT_DATE']!='2026-09-30']
        view=financial_view(financial_history('sh600000',source(self.raw)))
        self.assertIsNone(view['latest']['cash'])
        self.assertIsNone(view['latest']['cash_profit_ratio'])
        self.assertEqual(len(view['warnings']),2)

    def test_future_disclosures_and_wrong_securities_are_rejected(self):
        self.raw['RPT_F10_FINANCE_MAINFINADATA'][-1]['NOTICE_DATE']='2099-01-01'
        view=financial_view(financial_history('sh600000',source(self.raw)))
        self.assertEqual(view['latest']['date'],'2026-06-30')
        self.raw['RPT_F10_FINANCE_MAINFINADATA'][0]['SECUCODE']='000001.SZ'
        with self.assertRaises(ValueError):
            financial_history('sh600000',source(self.raw))

    def test_financial_industries_do_not_receive_general_risk_labels(self):
        for kind,expected in [('银行','bank'),('保险','insurance'),('证券','securities'),('不明','unknown')]:
            view=financial_view(financial_history('sh600000',source(statements(kind))))
            self.assertEqual(view['kind'],expected)
            titles=[c['title'] for c in view['analysis']['cards']]
            self.assertNotIn('债务与资金压力',titles)
            self.assertNotIn('钱是否压在回款和库存',titles)
            if expected=='bank':
                self.assertIn('资本缓冲',titles)
            if expected=='insurance':
                self.assertTrue(any(t['title']=='偿付能力' for t in view['lookup']))
                self.assertNotIn('偿付能力',titles)

    def test_summary_varies_with_facts_and_missing_metrics_are_hidden(self):
        view=financial_view(self.bundle)
        self.assertIn('同步增长',view['analysis']['summary'])
        self.assertNotIn('暂无数据',json.dumps(view['analysis']['cards'],ensure_ascii=False))
        row=self.bundle['reports'][-1]
        row['deducted_profit']=-10
        row['cash_flow']=-20
        text=financial_view(self.bundle)['analysis']['summary']
        self.assertIn('转亏',text)
        self.assertIn('净流出',text)
        row['deducted_profit']=None
        row['profit']=None
        view=financial_view(self.bundle)
        self.assertNotIn('盈利能否延续',[c['title'] for c in view['analysis']['cards']])

    def test_cache_refresh_failure_keeps_good_data_and_assistant_discloses_it(self):
        with patch.object(server,'query',side_effect=source(self.raw)) as fetch:
            first=server.dispatch('/api/fundamentals',dict(symbol='600000'))
            count=fetch.call_count
            again=server.dispatch('/api/fundamentals',dict(symbol='600000'))
            self.assertEqual(first['latest'],again['latest'])
            self.assertEqual(fetch.call_count,count)
        path=server.DATA/'financial-cache/sh600000.json'
        saved=path.read_bytes()
        with patch.object(server,'query',side_effect=OSError('offline')):
            stale=server.dispatch('/api/fundamentals',dict(symbol='600000',refresh=True))
            self.assertTrue(stale['stale'])
            self.assertEqual(path.read_bytes(),saved)
            with patch.object(server.models,'current',return_value=dict(enabled=True)),patch.object(server,'download_quotes',return_value=[]),patch.object(server.models,'chat',return_value='解释') as chat:
                server.analyze(dict(page='stocks',symbol='sh600000',question='解读财报'))
                context=json.loads(chat.call_args.args[1][1]['content'].split('\n')[0])
                self.assertTrue(context['financialAnalysis']['stale'])
                self.assertIn('不参与',context['financialAnalysis']['scope'])
        server.financial_failures.clear()

    def test_no_financial_cache_does_not_generate_conclusions(self):
        with patch.object(server,'query',side_effect=OSError('offline')):
            with self.assertRaisesRegex(ValueError,'暂未取得'):
                server.dispatch('/api/fundamentals',dict(symbol='600000'))
            self.assertIsNone(server.financial_data('600000',cached_only=True))
        for symbol in ('510300','159915','../account'):
            with self.assertRaises(ValueError):
                server.financial_data(symbol)

    def test_cache_cleanup_removes_only_idle_financials(self):
        path=server.DATA/'financial-cache'
        path.mkdir()
        for code in ['sh600000','sh601318']:
            (path/(code+'.json')).write_text('{}')
        server.dispatch('/api/initialize',dict(choices=['cache'],confirm='初始化'))
        self.assertTrue((path/'sh600000.json').exists())
        self.assertFalse((path/'sh601318.json').exists())

    def test_financial_loading_cannot_change_signal_replay_account_or_keys(self):
        before=engine.dashboard()
        replay=server.dispatch('/api/compare',dict(symbol='sh600000',days=60))
        files={p.name:p.read_bytes() for p in engine.DATA.iterdir() if p.is_file()}
        with patch.object(server,'query',side_effect=source(self.raw)):
            server.financial_data('sh600000')
        self.assertEqual(before,engine.dashboard())
        self.assertEqual(replay,server.dispatch('/api/compare',dict(symbol='sh600000',days=60)))
        self.assertEqual(files,{p.name:p.read_bytes() for p in engine.DATA.iterdir() if p.is_file()})

    def test_financial_ui_loading_history_and_failure(self):
        if not shutil.which('node') or subprocess.run(['node','-e',"require.resolve('jsdom')"],capture_output=True).returncode:
            self.skipTest('Requires Node and jsdom')
        subprocess.run(['node','test_financials.cjs'],input=json.dumps(financial_view(self.bundle)),
                       text=True,check=True,cwd=server.ROOT)
