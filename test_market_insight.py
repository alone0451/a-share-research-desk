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

    def test_market_snapshot_groups_exclude_missing_and_halted(self):
        from urllib.parse import parse_qs,urlsplit
        codes=[f'{ex}{i:06d}' for ex,count in [('sh',1000),('sz',1000),('bj',100)] for i in range(count)]
        rows=[dict(symbol=code,name=code,mktcap=3000-i,trade=10,volume=10,changepercent=0) for i,code in enumerate(codes)]
        rows[-1]['volume']=0
        rows[-2]['changepercent']=None
        def page(url):
            n=int(parse_qs(urlsplit(url).query)['page'][0])
            return rows[100*(n-1):100*n]
        with patch('urllib.request.urlopen',side_effect=OSError):
            result=server.market_snapshot(page)
        self.assertEqual(result['flat'],2098)
        self.assertEqual(len(result['stocks']),2100)
        self.assertEqual(len(result['moves']),2098)
        for i,size in [(299,'大盘'),(300,'中盘'),(799,'中盘'),(800,'小盘')]:
            self.assertEqual(result['moves'][codes[i]],[0,size])

    def test_holding_comparison_local_only(self):
        self.market['moves']={'sh600000':[1.4,'大盘'],'sh600036':[-1,'小盘']}
        account=server.read('account.json')
        account['stocks']['sz000001']['qty']=0
        server.store('account.json',account)
        with patch.object(server.models,'current',return_value=dict(enabled=True)):
            result=server.overview_data()
            self.assertNotIn('moves',result)
            rows=result['holdings']
            self.assertEqual([r['symbol'] for r in rows],['sh600000','sh600036'])
            self.assertEqual([r['gap'] for r in rows],[1.3,-1.5])
            self.market['boards'].append(dict(name='测试行业',day=2))
            self.assertEqual(server.overview_data()['holdings'][0]['gap'],-.6)
            account['stocks']={}
            server.store('account.json',account)
            self.assertEqual(server.overview_data()['holdings'],[])

    def test_public_styles_and_index_dates(self):
        self.market['moves']={'sh600000':[1.4,'大盘']}
        ticks=[dict(symbol='sh000300',at='2026-12-11T15:00:06+08:00'),dict(symbol='sh000001',at='2026-12-10T15:00:00+08:00')]
        reply='## 行情归因\n分化\n大盘观察：关注上涨家数\n## 仍缺什么\n冗余说明'
        with patch.object(server,'download_quotes',return_value=ticks),patch.object(server.models,'chat',return_value=reply) as chat:
            result=server.generate_insight(dict(enabled=True),True,self.market,[])
        raw=chat.call_args.args[1][1]['content']
        for word in ['sh600000','测试股票','moves','qty','cost','不同步','未接入']:
            self.assertNotIn(word,raw)
        self.assertEqual(json.loads(raw)['live_indices'],ticks[:1])
        self.assertEqual(json.loads(raw)['indices'],[])
        self.assertEqual(result['answer'],'行情归因\n分化')
        self.assertEqual(result['styles'],{'大盘':'关注上涨家数'})

    def test_personal_opt_in_and_restart(self):
        clock=self.enterContext(patch.object(server,'datetime',wraps=datetime))
        clock.now.return_value=datetime(2026,12,15,10,0,tzinfo=ZoneInfo('Asia/Shanghai'))
        self.market.update(at=clock.now.return_value.isoformat(),moves={'sh600000':[1.2,'大盘']})
        account=server.read('account.json')
        for code,p in account['stocks'].items():
            p['qty']=3456 if code=='sh600000' else 0
        server.store('account.json',account)
        cfg=dict(enabled=True,model='test',key='SECRET')
        self.enterContext(patch.object(server.models,'current',return_value=cfg))
        chat=self.enterContext(patch.object(server.models,'chat',return_value='行情归因\n市场分化'))
        quotes=self.enterContext(patch.object(server,'list_quotes',return_value={'quotes':[
            dict(symbol='sh600000',at=self.market['at'],price=11,current_action=dict(action='减仓',temporary=True,n=-3456,sig={'reason':'跌破均线'}))]}))
        self.enterContext(patch.object(server,'financial_data',return_value=dict(latest=dict(date='2026-09-30'),analysis=dict(summary='利润改善'),stale=False)))
        def request():return server.market_insight(manual=True)
        request()
        self.assertNotIn('portfolio',json.loads(chat.call_args.args[1][1]['content']))
        quotes.assert_not_called()
        cfg['holdingInsight']=True
        chat.return_value='行情归因\n市场分化\n组合观察：金融集中\n**sh600000**：关注均线\nsz000001：错误持仓'
        result=request()['data']
        self.assertEqual(chat.call_count,2)
        quotes.assert_called_once_with(['sh600000'])
        raw=chat.call_args.args[1][1]['content']
        for token in ['3456','sz000001','qty','cash','capital','SECRET','"n":']:
            self.assertNotIn(token,raw)
        pos=json.loads(raw)['portfolio']['positions'][0]
        self.assertEqual(pos['signal_type'],'盘中预估')
        self.assertEqual(pos['financial']['summary'],'利润改善')
        self.assertEqual(pos['profit_pct'],10)
        self.assertEqual(result['portfolio']['notes'],{'sh600000':'关注均线'})
        self.assertNotIn('组合观察',result['answer'])
        cache=server.DATA/server.INSIGHT_FILE
        self.assertNotIn('SECRET',cache.read_text())
        self.assertEqual(cache.stat().st_mode & 0o077,0)
        server.insight_cache.clear()
        self.assertEqual(server.current_insight(cfg,account)['answer'],result['answer'])
        self.assertEqual(chat.call_count,2)
        account['stocks']['sh600000']['cost']=9
        server.store('account.json',account)
        self.assertFalse(request()['cached'])
        account['stocks']['sh600000']['qty']=0
        server.store('account.json',account)
        chat.return_value='已空仓'
        self.assertNotIn('portfolio',request()['data'])
        self.assertNotIn('portfolio',json.loads(chat.call_args.args[1][1]['content']))
        server.clear_insight()
        self.assertFalse(cache.exists())

    def test_broad_sector_is_labelled(self):
        catalog=server.read('catalog.json')
        catalog['sh600000']['sector']='银行'
        server.store('catalog.json',catalog)
        self.market.update(boards=[dict(name='金融行业',day=.4)],moves={'sh600000':[1.2,'大盘']})
        row=server.holding_comparisons(self.market,['sh600000'])[0]
        self.assertTrue(row['proxy'])
        self.assertIn('参考',row['label'])
        self.assertEqual(row['gap'],.8)

    def test_manual_generation_and_history(self):
        clock=self.enterContext(patch.object(server,'datetime',wraps=datetime))
        cfg=dict(enabled=True,model='test')
        self.enterContext(patch.object(server.models,'current',return_value=cfg))
        chat=self.enterContext(patch.object(server.models,'chat',return_value='首次'))
        def at(hour,minute,retry=False):
            clock.now.return_value=datetime(2026,12,15,hour,minute,tzinfo=ZoneInfo('Asia/Shanghai'))
            self.market['at']=clock.now.return_value.isoformat()
            return server.dispatch('/api/market/insight',dict(manual=True,retry=retry))
        for params in ({},{'automatic':True},{'automatic':True,'retry':True}):
            self.assertFalse(server.dispatch('/api/market/insight',params)['enabled'])
        cfg['enabled']=False
        self.assertFalse(at(9,30)['enabled'])
        chat.assert_not_called()
        cfg.update(enabled=True,autoInsight=False)
        self.assertEqual(at(9,45)['data']['mode'],'盘中解读')
        self.assertFalse(at(9,46)['cached'])
        payload=json.loads(chat.call_args.args[1][1]['content'])
        self.assertEqual(payload['history']['previous']['up_delta_pp'],0)
        self.assertNotIn('previous_positions',payload['history'])
        self.assertNotIn('baseline',server.close_history()[0])
        self.assertEqual(at(11,30)['data']['mode'],'午间总结')
        self.assertEqual(at(13,0)['data']['mode'],'盘中解读')
        self.assertEqual(chat.call_count,4)
        chat.side_effect=ValueError('timeout')
        failed=at(13,30)
        self.assertTrue(failed['failed'])
        self.assertEqual(failed['data']['answer'],'首次')
        chat.side_effect=None
        with patch.object(server,'research_market_snapshot',return_value=({'at':'2026-12-15T14:59:59+08:00'},[])):
            self.assertTrue(at(15,0)['failed'])
            self.assertEqual(chat.call_count,5)
        self.assertEqual(at(15,0,True)['data']['mode'],'收盘总结')
        self.assertEqual([r['phase'] for r in server.close_history()],['收盘总结','盘中解读','午间总结'])
        server.insight_cache.clear()
        self.assertEqual(server.current_insight(cfg,{})['mode'],'收盘总结')
        self.assertEqual(chat.call_count,6)
        cfg['model']='another'
        self.assertIsNone(server.current_insight(cfg,{}))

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
