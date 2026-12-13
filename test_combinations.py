import unittest
from engine import signal, order, replay
from combinations import normalize
from server import number


def sample_rule(volume=False):
    entry=[dict(metric='above',days=60),dict(metric='breakout',days=20)]
    if volume:entry.append(dict(metric='volume',days=20,value=1.3))
    return dict(kind='combo',weight=15,reduced=7,
                entry=dict(mode='all',conditions=entry),
                reduce=dict(mode='all',conditions=[dict(metric='below',days=10)]),
                exit=dict(mode='any',conditions=[dict(metric='below',days=60),dict(metric='drawdown',days=20,value=8)]))


class ComboTest(unittest.TestCase):
    def test_priority_and_guard(self):
        rows=[dict(close=i,volume=100) for i in range(1,61)]
        rule=sample_rule()
        self.assertIsNone(signal(rows[:-1],rule))
        self.assertEqual(signal(rows,rule)['stage'],'entry')
        rows[-1]['close']=10
        self.assertEqual(signal(rows,rule)['stage'],'exit')
        self.assertEqual(order(dict(stage='reduce',fraction=.07),10,0,10000,10000),0)
        self.assertEqual(order(dict(stage='hold',fraction=None),10,200,10000,10000),0)
    def test_filter_and_any(self):
        rows=[dict(close=i,volume=100) for i in range(1,61)]
        rule=normalize(sample_rule(True),number)
        self.assertEqual(signal(rows,rule)['stage'],'hold')
        rows[-1]['volume']=130
        self.assertEqual(signal(rows,rule)['stage'],'entry')
        rows[-1]['volume']=100
        rule['entry']['mode']='any'
        self.assertEqual(signal(rows,rule)['stage'],'entry')
    def test_empty_group(self):
        rule=sample_rule()
        rule['exit']['conditions']=[]
        with self.assertRaises(ValueError):normalize(rule,number)

class PullbackTest(unittest.TestCase):
    def test_reclaim_requires_yesterdays_pullback(self):
        from combinations import evaluate, pullback_rule
        rule = pullback_rule()
        rows = [dict(close=90+i*.2) for i in range(60)]
        rows += [dict(close=99),dict(close=103)]
        self.assertEqual(evaluate(rows,rule)['stage'],'entry')
        self.assertEqual(evaluate(rows+[dict(close=104)],rule)['stage'],'hold')
        self.assertIsNone(evaluate(rows[-60:],rule))
