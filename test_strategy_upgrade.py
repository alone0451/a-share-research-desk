import json
import shutil
import subprocess
import engine
import combinations as combo
import server
import strategy_ai
from fixture_data import FixtureCase
from live_quotes import quote_details


class UpgradeTests(FixtureCase):
    def test_all_conditions_match_with_or_without_future_data(self):
        rows=engine.bars('sh600000')
        idx={b['date']:b['close'] for b in engine.bars('sh000300')}
        series=combo.Series(rows,idx)
        self.assertEqual(len(combo.SCHEMA),46)
        for m,definition in combo.SCHEMA.items():
            with self.subTest(metric=m):
                c=dict(metric=m,**{k:v[2] for k,v in definition['fields'].items()})
                c['within']=3
                rule=combo.pullback_rule()
                rule['entry']['conditions']=[c]
                self.assertEqual(strategy_ai.validate_rule(rule,server.number),rule)
                n=combo.needed(c)
                size=420
                past=combo.Series(rows[size-n:size],idx)
                self.assertEqual(series.met(c,size-1),past.met(c,n-1))
                self.assertFalse(past.met(c,n-2))

    def test_indicators_agree_with_canvas(self):
        if not shutil.which('node'):self.skipTest('Requires Node')
        rows=engine.bars('sh600000')
        script="""
const document={addEventListener(){}};
const rows=JSON.parse(require('fs').readFileSync(0));
eval(require('fs').readFileSync('static/charts.js','utf8')+`
const result={};
for(const sub of Object.keys(chartHelp)){
 const s=indicators(rows,{...chartDefaults,main:'BOLL',sub});
 result[sub]=s.lines.map(a=>a[1]);
 result.boll=s.averages.map(a=>a[1])
}
result.ema=indicators(rows,{...chartDefaults,main:'EMA'}).averages.slice(0,1).map(a=>a[1]);
console.log(JSON.stringify(result))`)
"""
        result=json.loads(subprocess.check_output(['node','-e',script],input=json.dumps(rows),text=True))
        s=combo.Series(rows)
        for name,args in [('MACD',(12,26,9)),('KDJ',(9,)),('RSI',(14,)),('ATR',(14,)),('boll',(20,)),('ema',(5,))]:
            for actual,expected in zip(result[name],s.lines(name.lower(),*args)):
                for i in range(150,len(rows)):self.assertAlmostEqual(actual[i],expected[i],places=8)
        self.assertAlmostEqual(result['BIAS'][0][-1],100*(s.p[-1]/s.lines('ma',6)[0][-1]-1))

    def test_grouping_and_risk(self):
        rule=combo.pullback_rule()
        rule['reduce']['conditions']=[]
        rule['entry']['conditions']=[dict(metric='above',days=3),
            dict(mode='any',conditions=[dict(metric='quiet',days=10,value=.1),
                                       dict(metric='gain',days=2,value=5,within=3)])]
        rule.update(minHoldDays=5,trailStartPct=10,trailPct=3)
        self.assertEqual(strategy_ai.validate_rule(rule,server.number),rule)
        rows=[dict(close=10,volume=100)]*60+[dict(close=x,volume=100) for x in [11,11.2,11.3]]
        self.assertEqual(combo.evaluate(rows,rule)['stage'],'entry')
        self.assertTrue(engine.daily_decision(rows,rule,100,11,2,11.8,0,None)['blocked'])
        self.assertTrue(engine.daily_decision(rows,rule,100,10,2,11.8,0,None)['risk'])
        rule['entry']['conditions'][1]['conditions']=[dict(mode='all',conditions=[])]
        with self.assertRaises(ValueError):strategy_ai.validate_rule(rule,server.number)

    def test_relative_dates_and_full_templates(self):
        rules=engine.read('account.json')['rules']
        self.assertEqual(len(rules),14)
        r=rules['相对强势动量']
        rows=engine.bars('sh600000')
        index=engine.bars('sh000300')
        with self.assertRaisesRegex(ValueError,'同日'):
            server.formal_replay(rows,60,r,100000,100,index[:-1])
        self.assertEqual(engine.holding_signal(rows,r,dict(qty=0),[])['stage'],'unknown')
        for n,v in rules.items():
            a=server.formal_replay(rows,120,v,100000,100,index)
            b=server.scan_item('sh600000','样例',rows,120,v,100000,index)
            self.assertEqual((a['total'],a['holdout']),(b['total'],b['holdout']),n)

    def test_optional_quote_fields(self):
        fields=['']*50
        fields[37],fields[38],fields[43],fields[49]='6513','0.16','1.8','1.1'
        self.assertEqual(quote_details(fields),dict(amount=6513,turnover=.16,amplitude=1.8,ratio=1.1))
        self.assertEqual(quote_details([]),{})
        fields[49]='NaN'
        self.assertNotIn('ratio',quote_details(fields))
