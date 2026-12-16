import copy
import json
from unittest.mock import patch
from fixture_data import FixtureCase
from combinations import research_rules, matches, lookback, atr, normalize
from strategy_ai import parse_draft, validate_rule
import server
import engine


class StrategyOptimizationTests(FixtureCase):
    def draft(self):
        return dict(name='确认测试',rule=research_rules()['趋势确认（两日）'],assumptions=[],missing=[],unsupported=[])

    def test_confirmation_requires_each_day_not_just_today(self):
        rows=[dict(close=10) for _ in range(4)]+[dict(close=9),dict(close=12)]
        c=dict(metric='above',days=3,confirm=2)
        self.assertFalse(matches(rows,c))
        self.assertTrue(matches(rows+[dict(close=13)],c))
        rule=research_rules()['趋势确认（两日）']
        self.assertEqual(lookback(rule),61)
        self.assertEqual(normalize(rule,server.number),rule)

    def test_atr_includes_overnight_gap_and_adapts_to_volatility(self):
        rows=[dict(close=10,high=11,low=9),dict(close=15,high=16,low=14),dict(close=14,high=15,low=13)]
        self.assertEqual(atr(rows,2),4)
        c=dict(metric='atr_drawdown',days=2,value=1)
        self.assertFalse(matches([dict(close=10,high=10,low=10)]*3,c))
        self.assertFalse(matches(rows,c))
        rows[-1].update(close=9,high=15,low=8)
        self.assertFalse(matches(rows,c))  # 6 drawdown < 7 ATR
        c['value']=.5
        self.assertTrue(matches(rows,c))
        rule=research_rules()['波动适应（ATR）']
        self.assertEqual(normalize(rule,server.number),rule)

    def test_new_defaults_do_not_replace_customized_rules(self):
        a=engine.read('account.json')
        a['rules']['趋势确认（两日）']['weight']=22
        server.store('account.json',a)
        self.assertEqual(engine.read('account.json')['rules']['趋势确认（两日）']['weight'],22)
        self.assertIn('波动适应（ATR）',a['rules'])

    def test_draft_validation_blocks_unsupported_and_arbitrary_fields(self):
        raw=self.draft()
        self.assertTrue(parse_draft(json.dumps(raw),server.number)['executable'])
        raw['unsupported']=['RSI当前不支持']
        self.assertFalse(parse_draft(json.dumps(raw),server.number)['executable'])
        raw['rule']['entry']['conditions'][0]['code']='print(1)'
        with self.assertRaises(ValueError):parse_draft(json.dumps(raw),server.number)
        with self.assertRaises(ValueError):parse_draft('不是JSON',server.number)
        raw=self.draft();raw['rule']['entry']['conditions'][0]['confirm']=2.5
        with self.assertRaises(ValueError):parse_draft(json.dumps(raw),server.number)
        raw=self.draft();raw['rule']['exit']['conditions'][0]['metric']='rsi'
        with self.assertRaises(ValueError):parse_draft(json.dumps(raw),server.number)

    def test_generation_and_draft_backtest_never_save_or_bind(self):
        original=(server.DATA/'account.json').read_bytes()
        with patch.object(server.models,'current',return_value=dict(enabled=True,key='SECRET')),patch.object(server.models,'chat',return_value=json.dumps(self.draft())) as chat:
            draft=server.generate_strategy(dict(source='连续两天高于60日均线，目标仓位15%，跌破20日减到7%，回撤8%清仓'))
            prompt=json.dumps(chat.call_args.args[1],ensure_ascii=False)
            self.assertNotIn('SECRET',prompt)
            self.assertNotIn('持仓成本',prompt)
        report=server.test_strategy_draft(dict(rule=draft['rule'],symbol='sh600000',days=60))
        self.assertEqual(report['days'],60)
        self.assertIn('buy_hold',report)
        self.assertEqual((server.DATA/'account.json').read_bytes(),original)
        with patch.object(server.models,'current',return_value=dict(enabled=False)):
            with self.assertRaisesRegex(ValueError,'配置'):server.generate_strategy(dict(source='测试自然语言策略生成需求描述'))

    def test_research_context_separates_live_close_and_funds(self):
        state=engine.dashboard();item=state['items'][0]
        live=dict(at='2026-12-14T10:30:00+08:00',price=99,pct=1,source='test',stale=False,confirmed=False,session='trading',
                  current_action=dict(action='加仓',n=100,temporary=True),history=item['history'])
        with patch.object(server,'live_quote',return_value=live),patch.object(server,'download_quotes',return_value=[]),patch.object(server,'financial_data',return_value=None),patch.object(server.models,'current',return_value=dict(enabled=True,key='SECRET')),patch.object(server.models,'chat',return_value='ok') as chat:
            response=server.analyze(dict(page='stocks',symbol=item['symbol'],question='为什么当前动作变化？'))
            ctx=json.loads(chat.call_args.args[1][1]['content'].split('\n')[0])
            self.assertEqual(ctx['live']['current_action']['action'],'加仓')
            self.assertEqual(ctx['closing_action']['price'],item['price'])
            self.assertEqual(ctx['feeRates'],engine.DEFAULT_FEES)
            self.assertEqual(ctx['estimates']['latest_plan']['quote'],99)
            self.assertIn('第一句直接给答案',chat.call_args.args[1][0]['content'])
            self.assertEqual(ctx['bound_rule'],state['account']['rules'][item['rule']])
            self.assertEqual(ctx['portfolio']['estimated_cash'],state['cash'])
            self.assertEqual(ctx['portfolio']['strategy_capital_base'],state['account']['capital'])
            self.assertIn('不能称为收盘确认',chat.call_args.args[1][0]['content'])
            self.assertNotIn('SECRET',json.dumps(chat.call_args.args[1]))
            self.assertEqual(response['answer'],'ok')
        with patch.object(server,'live_quote',side_effect=ValueError('接口失败')),patch.object(server,'download_quotes',return_value=[]):
            ctx=server.stock_research_context(state,item)
            self.assertIn('沿用',ctx['warnings'][0])
