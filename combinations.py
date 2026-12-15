"""Declarative conditions on completed daily bars."""
from statistics import fmean

METRICS = {
    'rising': '均线高于前一日', 'reclaim': '收盘重新站上均线',
    'above': '收盘高于均线', 'below': '收盘低于均线',
    'breakout': '收盘突破前期最高收盘', 'volume': '成交量超过前期均量倍数',
    'drawdown': '距窗口最高收盘回撤达到百分比',
    'atr_drawdown': '距窗口最高收盘回撤达到ATR倍数',
}
GROUPS = ('exit', 'reduce', 'entry')


def pullback_rule():
    return dict(kind='combo', weight=15, reduced=7,
                entry=dict(mode='all', conditions=[dict(metric='above', days=60),
                                                   dict(metric='rising', days=60),
                                                   dict(metric='reclaim', days=20)]),
                reduce=dict(mode='all', conditions=[dict(metric='below', days=20)]),
                exit=dict(mode='any', conditions=[dict(metric='below', days=60),
                                                  dict(metric='drawdown', days=20, value=8)]))


def research_rules():
    confirmation=dict(kind='combo',weight=15,reduced=7,
        entry=dict(mode='all',conditions=[dict(metric='above',days=60,confirm=2),dict(metric='rising',days=60),dict(metric='above',days=20,confirm=2)]),
        reduce=dict(mode='all',conditions=[dict(metric='below',days=20,confirm=2)]),
        exit=dict(mode='any',conditions=[dict(metric='below',days=60,confirm=2),dict(metric='drawdown',days=20,value=8)]))
    import copy
    adaptive=copy.deepcopy(confirmation)
    adaptive['exit']['conditions'][-1]=dict(metric='atr_drawdown',days=20,value=3)
    return {'趋势确认（两日）':confirmation,'波动适应（ATR）':adaptive}


def atr(rows, days):
    return fmean(max(r['high']-r['low'],abs(r['high']-p['close']),abs(r['low']-p['close']))
                 for p,r in zip(rows[-days-1:-1],rows[-days:]))


DAILY_LIMITS={
    'maxHoldDays':(1,500,True),'stopLossPct':(.01,100,False),
    'takeProfitPct':(.01,10000,False),'trailPct':(.01,100,False),
    'marketDays':(2,200,True),'cooldownDays':(1,500,True)
}


def holding_limit(spec,number):
    options={}
    for key,bounds in DAILY_LIMITS.items():
        value=spec.get(key)
        if value is None or value=='':continue
        if isinstance(value,bool):raise ValueError('高级条件须为数字')
        options[key]=number(value,*bounds)
    return options


def normalize(spec, number):
    weight = number(spec['weight'], 1, 100)
    reduced = number(spec['reduced'], 0.1, weight)
    if reduced >= weight:
        raise ValueError('减仓后的目标仓位应小于入场仓位')
    rule = dict(kind='combo', weight=weight, reduced=reduced,**holding_limit(spec,number))
    for key in GROUPS:
        group = spec[key]
        if not isinstance(group, dict) or group.get('mode') not in ('all', 'any'):
            raise ValueError('请选择全部满足或任一满足')
        conditions = group.get('conditions')
        if not isinstance(conditions, list) or not 1 <= len(conditions) <= 8:
            raise ValueError('每组需要 1 至 8 个条件')
        result = []
        for item in conditions:
            metric = item['metric']
            if metric not in METRICS:
                raise ValueError('未知条件类型')
            cond = dict(metric=metric, days=number(item['days'], 2, 200, True))
            if 'confirm' in item:
                if metric not in ('above','below'):raise ValueError('连续确认仅支持高于或低于均线')
                cond['confirm']=number(item['confirm'],1,10,True)
            if metric in ('volume', 'drawdown', 'atr_drawdown'):
                cond['value'] = number(item['value'], 0.01, 100)
            result.append(cond)
        rule[key] = dict(mode=group['mode'], conditions=result)
    return rule


def lookback(rule):
    if rule.get('kind') != 'combo':
        return rule['slow']
    return max(c['days'] + (c['metric'] in ('breakout', 'volume', 'rising', 'reclaim','atr_drawdown')) + c.get('confirm',1)-1
               for key in GROUPS for c in rule[key]['conditions'])


def matches(rows, cond):
    metric, days = cond['metric'], cond['days']
    if cond.get('confirm',1)>1:
        single={k:v for k,v in cond.items() if k!='confirm'}
        return all(matches(rows[:len(rows)-i],single) for i in range(cond['confirm']))
    close = rows[-1]['close']
    window = rows[-days:]
    if metric == 'volume':
        avg = fmean(r['volume'] for r in rows[-days-1:-1])
        return avg > 0 and rows[-1]['volume'] >= avg * cond['value']
    if metric == 'breakout':
        return close > max(r['close'] for r in rows[-days-1:-1])
    closes = [r['close'] for r in window]
    if metric == 'rising':
        return close > rows[-days-1]['close']
    if metric == 'reclaim':
        yesterday = rows[-days-1:-1]
        return yesterday[-1]['close'] <= fmean(r['close'] for r in yesterday) and close > fmean(closes)
    if metric == 'atr_drawdown':
        width=atr(rows,days)
        return width>0 and max(closes)-close >= width*cond['value']
    if metric == 'drawdown':
        return close <= max(closes) * (1 - cond['value']/100)
    return close > fmean(closes) if metric == 'above' else close < fmean(closes)


def evaluate(rows, rule):
    if len(rows) < lookback(rule):
        return None
    for key in GROUPS:
        group = rule[key]
        check = all if group['mode'] == 'all' else any
        if check(matches(rows, c) for c in group['conditions']):
            weight = {'exit': 0, 'reduce': rule['reduced'], 'entry': rule['weight']}[key]
            return dict(stage=key, fraction=weight/100)
    return dict(stage='hold', fraction=None)
