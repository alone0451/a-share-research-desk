import copy
import json
from datetime import datetime
from unittest.mock import patch
from zoneinfo import ZoneInfo
from fixture_data import FixtureCase
from market_insight import news_items,evidence,SYSTEM
import server


class InsightTests(FixtureCase):
    def setUp(self):
        super().setUp()
        self.market=dict(at='2026-12-13T12:00:00+08:00',up=600,down=300,flat=100,median=.2,amount=10000,
                         stocks={'sh600000':'PUBLIC_UNIVERSE'},sizes=[dict(name='大盘',day=.1),dict(name='小盘',day=.5)],
                         boards=[dict(name='电子',day=2),dict(name='银行',day=-1)])
        self.enterContext(patch.object(server,'snapshot',return_value=self.market))
        self.enterContext(patch.object(server,'insight_cache',{}))
        self.enterContext(patch.object(server,'download_quotes',return_value=[]))
        self.enterContext(patch.object(server,'news_items',return_value=[dict(title='示例新闻',summary='公开摘要',source='测试媒体',url='https://finance.eastmoney.com/a/test.html',at='2026-12-13T10:00:00+08:00')]))
        self.enterContext(patch.object(server,'query',return_value={'data':{'sh000300':{'qt':{'sh000300':['']*30+['20261211150000']}}}}))

    def test_model_uses_only_market_evidence_and_manual_cache(self):
        cfg=dict(enabled=True,key='PRIVATE-KEY',base='https://private.example/v1',model='test')
        with patch.object(server.models,'current',return_value=cfg),patch.object(server.models,'chat',return_value='可能原因尚待核实 [1]') as model,patch.object(server,'dashboard',side_effect=AssertionError('No personal data')):
            one=server.market_insight()
            two=server.market_insight()
            self.assertFalse(one['cached']);self.assertTrue(two['cached']);model.assert_called_once()
            context=json.loads(model.call_args.args[1][1]['content'])
            raw=json.dumps(context,ensure_ascii=False)
            for private in ['PRIVATE-KEY','private.example','PUBLIC_UNIVERSE','stocks','account']:
                self.assertNotIn(private,raw)
            self.assertEqual(context['news'][0]['timing'],'盘后背景，不能解释此前涨跌')
            self.assertIn('不得声称主力净流入',model.call_args.args[1][0]['content'])
            self.market['at']='2026-12-13T13:00:00+08:00'
            server.market_insight();self.assertEqual(model.call_count,2)

    def test_no_model_and_failed_model_are_not_presented_as_ai(self):
        with patch.object(server.models,'current',return_value=dict(enabled=False)),patch.object(server.models,'chat',side_effect=AssertionError):
            result=server.market_insight()
            self.assertEqual(result['mode'],'本地证据梳理')
            self.assertTrue(any('尚未配置' in w for w in result['warnings']))
        with patch.object(server.models,'current',return_value=dict(enabled=True)),patch.object(server.models,'chat',side_effect=ValueError('timeout')):
            result=server.market_insight()
            self.assertEqual(result['answer'],'')
            self.assertTrue(any('调用失败' in w for w in result['warnings']))

    def test_evidence_without_news_has_no_verified_cause_or_fund_flow(self):
        context,local=evidence(self.market,[],[])
        self.assertIn('不能证实',local['reason'])
        self.assertIn('不是资金流入统计',local['style'])
        self.assertEqual(len(local['scenarios']),3)
        self.assertIsNone(context['reference_at'])
        with self.assertRaises(ValueError):evidence(dict(up=0,down=0,flat=0),[],[])

    def test_news_filters_future_bad_urls_and_dates(self):
        now=datetime(2026,12,13,12,tzinfo=ZoneInfo('Asia/Shanghai'))
        base=dict(title='新闻',showTime='2026-12-13 10:00:00',uniqueUrl='https://finance.eastmoney.com/a/1.html',summary='摘要',mediaName='测试媒体')
        raw=[base,dict(base,title='未来',showTime='2026-12-14 10:00:00'),dict(base,uniqueUrl='javascript:alert(1)'),dict(base,showTime='bad')]
        items=news_items(lambda _:dict(data=dict(list=raw)),now)
        self.assertEqual(len(items),1)
        self.assertEqual(items[0]['source'],'测试媒体')
