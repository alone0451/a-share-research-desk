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
    'minHoldDays':(1,500,True),'trailStartPct':(.01,10000,False),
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
    if options.get('minHoldDays',1)>options.get('maxHoldDays',500):raise ValueError('最短持仓不能超过最长持仓')
    if 'trailStartPct' in options and 'trailPct' not in options:raise ValueError('请同时设置盈利后回撤比例')
    return options


# The schema also drives the editor and the AI draft validator.
EXTRA = {
 'ma_gt':'短均线高于长均线','ma_lt':'短均线低于长均线','ma_up':'均线金叉','ma_down':'均线死叉',
 'falling':'均线向下','lose':'收盘下穿均线','high_break':'收盘突破此前最高价','low_break':'收盘跌破此前最低价',
 'gain':'区间涨幅达到','loss':'区间跌幅达到','quiet':'成交量低于此前均量倍数',
 'bias_gt':'乖离率高于','bias_lt':'乖离率低于','box':'此前区间振幅低于',
 'strong':'区间涨幅强于沪深300','weak':'区间涨幅弱于沪深300',
 'ema_gt':'收盘高于EMA','ema_lt':'收盘低于EMA','ema_up':'收盘上穿EMA','ema_down':'收盘下穿EMA',
 'macd_up':'MACD金叉','macd_down':'MACD死叉','macd_gt':'DIF高于零轴','macd_lt':'DIF低于零轴',
 'kdj_up':'K上穿D','kdj_down':'K下穿D','kdj_gt':'K值高于','kdj_lt':'K值低于',
 'rsi_gt':'RSI高于','rsi_lt':'RSI低于','rsi_up':'RSI上穿','rsi_down':'RSI下穿',
 'boll_high':'收盘突破布林上轨','boll_low':'收盘跌破布林下轨','boll_mid':'收盘上穿布林中轨',
 'boll_narrow':'布林带宽低于','atr_gt':'ATR高于（元）','atr_lt':'ATR低于（元）'
}
METRICS.update(EXTRA)
VALUES={
 'volume':(0.01,100,1.3),'quiet':(.01,100,.8),'drawdown':(.01,100,8),'atr_drawdown':(.01,100,3),
 'bias_gt':(-100,10000,6),'bias_lt':(-100,10000,-6),'box':(.01,10000,10),
 'gain':(.01,10000,10),'loss':(.01,100,10),'boll_narrow':(.01,10000,10),
 'atr_gt':(.001,10000,1),'atr_lt':(.001,10000,1),
 **{m:(0,100,70 if m.endswith(('gt','down')) else 30) for m in EXTRA
    if m.startswith('rsi_') or m in ('kdj_gt','kdj_lt')}
}
def fields(m):
    mac=m.startswith('macd_')
    out={'days':(2,200,12 if mac else 9 if m.startswith('kdj_') else 14 if m.startswith(('rsi_','atr_')) else 5 if m.startswith('ma_') else 20)}
    if mac or m.startswith('ma_'):out['slow']=(3,200,26 if mac else 20)
    if mac:out['signal']=(2,60,9)
    if m.startswith('boll_'):out['width']=(.1,10,2)
    if m in VALUES:out['value']=VALUES[m]
    if m in ('above','below'):out['confirm']=(1,10,1)
    out['within']=(1,60,1)
    return out

SCHEMA={m:dict(title=t,fields=fields(m)) for m,t in METRICS.items()}

def new_rules():
    def c(metric,days=20,value=None,**args):
        return dict(metric=metric,days=days,**({} if value is None else dict(value=value)),**args)
    def rule(entry,exit,**extra):
        return dict(kind='combo',weight=15,reduced=7,entry=dict(mode='all',conditions=entry),
                    reduce=dict(mode='any',conditions=[]),exit=dict(mode='any',conditions=exit),**extra)
    trend=c('above',60)
    stop=c('below',60)
    return {
      '均线多头排列':rule([c('ma_gt',5,slow=10),c('ma_gt',10,slow=20),c('ma_gt',20,slow=60),c('above',5)],[c('ma_lt',10,slow=20),stop]),
      'MACD趋势共振':rule([trend,c('macd_up',12,slow=26,signal=9)],[stop,c('macd_down',12,slow=26,signal=9)]),
      '缩量回踩放量企稳':rule([trend,c('reclaim'),c('volume',20,1.2),c('quiet',20,.8,within=5)],[stop,c('drawdown',20,8)]),
      'RSI超跌反弹':rule([c('rsi_up',14,30)],[c('rsi_gt',14,70)],maxHoldDays=10,stopLossPct=5),
      '布林带回归':rule([c('boll_low',20,width=2)],[c('boll_mid',20,width=2)],stopLossPct=5,maxHoldDays=15),
      '低波动箱体突破':rule([c('box',20,10),c('high_break'),c('volume',20,1.3)],[c('below',10),c('drawdown',20,8)]),
      '相对强势动量':rule([trend,c('strong'),c('gain',20,5)],[c('weak'),c('below')]),
      '海龟日线简化版':rule([c('high_break')],[c('low_break',10),c('atr_drawdown',20,2)])
    }

def leaves(group):
    for c in group['conditions']:
        if 'conditions' in c:yield from leaves(c)
        else:yield c

def conditions(rule):
    if rule and rule.get('kind')=='combo':
        for stage in GROUPS:yield from leaves(rule[stage])

def relative(rule):
    return any(c['metric'] in ('strong','weak') for c in conditions(rule))

def index_need(rule):
    return max(rule.get('marketDays',0),lookback(rule) if relative(rule) else 0)

def normalize(spec,number,strict=False):
    weight=number(spec['weight'],1,100)
    reduced=number(spec['reduced'],.1,weight)
    if reduced>=weight:raise ValueError('减仓后的目标仓位应小于入场仓位')
    rule=dict(kind='combo',weight=weight,reduced=reduced,**holding_limit(spec,number))
    def group(g,depth=1,optional=False):
        if not isinstance(g,dict) or set(g)!={'mode','conditions'} or g['mode'] not in ('all','any'):
            raise ValueError('请选择全部满足或任一满足')
        items=g['conditions']
        if not isinstance(items,list) or len(items)>8 or not (optional or items):raise ValueError('每组需要 1 至 8 个条件，减仓可留空')
        result=[]
        for item in items:
            if not isinstance(item,dict):raise ValueError('条件格式错误')
            if 'conditions' in item:
                if depth>=2:raise ValueError('最多两层条件组')
                result.append(group(item,2))
                continue
            m=item.get('metric')
            if not isinstance(m,str) or m not in METRICS:raise ValueError('未知条件类型')
            schema=fields(m)
            if set(item)-set(schema)-{'metric'} or set(schema)-set(item)-{'confirm','within'}:
                raise ValueError('条件参数不匹配')
            c=dict(metric=m)
            for k,(lo,hi,_) in schema.items():
                if k not in item:continue
                if isinstance(item[k],bool) or strict and type(item[k]) not in (int,float):raise ValueError('指标参数须为数字')
                c[k]=number(item[k],lo,hi,k not in ('value','width'))
            if c.get('slow',201)<=c['days']:raise ValueError('长周期必须大于短周期')
            result.append(c)
        return dict(mode=g['mode'],conditions=result)
    for key in GROUPS:
        rule[key]=group(spec[key],optional=key=='reduce')
        if len(list(leaves(rule[key])))>8:raise ValueError('每阶段最多 8 个条件')
    return rule

def needed(c):
    m=c['metric']
    n=c.get('slow',c['days'])
    if m.startswith('macd_'):n=4*(n+c['signal'])+1
    elif m.startswith('kdj_'):n+=31
    elif m.startswith(('ema_','rsi_')):n=4*n+2
    elif m not in ('above','below','drawdown','ma_lt','ma_gt','bias_gt','bias_lt','boll_narrow'):n+=1
    return n+c.get('confirm',1)+c.get('within',1)-2

def lookback(rule):
    if rule.get('kind')!='combo':return rule['slow']
    return max(needed(c) for c in conditions(rule))

def basic(rows, cond):
    metric, days = cond['metric'], cond['days']
    if cond.get('confirm',1)>1:
        single={k:v for k,v in cond.items() if k!='confirm'}
        return all(basic(rows[:len(rows)-i],single) for i in range(cond['confirm']))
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


# Fixed history exponential smoothing. Subtract the expiring observation so
# changing the visible interval cannot move past signals. No future bars.
def smooth(a,alpha,window,seed=None):
    out=[]
    q=1-alpha
    tail=q**window
    acc=0.
    for i,x in enumerate(a):
        acc=q*acc+alpha*x
        if i>=window:acc-=alpha*tail*a[i-window]
        out.append(acc+q**min(i+1,window)*(a[max(0,i-window+1)] if seed is None else seed))
    return out

class Series:
    def __init__(self,rows,index=None):
        self.rows=rows
        self.index=index or {}
        self.p=[r['close'] for r in rows]
        self.cache={}

    def lines(self,kind,n,slow=0,signal=0,width=2):
        key=(kind,n,slow,signal,width)
        if key in self.cache:return self.cache[key]
        p=self.p
        rows=self.rows
        def roll(fn):
            return [fn(i) if i>=n-1 else 0 for i in range(len(p))]
        if kind=='ema':
            result=[smooth(p,2/(1+n),4*n)]
        elif kind=='macd':
            diff=[a-b for a,b in zip(self.lines('ema',n)[0],self.lines('ema',slow)[0])]
            result=[diff,smooth(diff,2/(1+signal),4*signal)]
        elif kind=='kdj':
            def rsv(i):
                group=rows[i-n+1:i+1]
                lo=min(r['low'] for r in group)
                hi=max(r['high'] for r in group)
                return 100*(p[i]-lo)/(hi-lo) if hi>lo else 50
            k=smooth(roll(rsv),1/3,15,50)
            result=[k,smooth(k,1/3,15,50)]
        elif kind=='rsi':
            change=[0]+[b-a for a,b in zip(p,p[1:])]
            up=smooth([max(x,0) for x in change],1/n,4*n,0)
            total=smooth(list(map(abs,change)),1/n,4*n,0)
            result=[[100*x/y if y>1e-10 else 50 for x,y in zip(up,total)]]
        elif kind=='atr':
            result=[[0 if i<n else atr(rows[i-n:i+1],n) for i in range(len(p))]]
        elif kind=='ma':
            result=[roll(lambda i:fmean(p[i-n+1:i+1]))]
        elif kind=='boll':
            mid=self.lines('ma',n)[0]
            dev=roll(lambda i:width*(sum((v-mid[i])**2 for v in p[i-n+1:i+1])/n)**.5)
            result=[mid,[x+y for x,y in zip(mid,dev)],[x-y for x,y in zip(mid,dev)]]
        else:raise ValueError('未知指标')
        self.cache[key]=result
        return result

    def test(self,c,i):
        m=c['metric']
        n=c['days']
        v=c.get('value')
        p=self.p
        z=p[i]
        if m not in EXTRA:return basic(self.rows[i-needed(c)+1:i+1],c)
        if m in ('strong','weak'):
            a=self.index.get(self.rows[i-n]['date'])
            b=self.index.get(self.rows[i]['date'])
            if not a or not b:raise ValueError('相对强弱缺少同日沪深300数据')
            return z/p[i-n]>b/a if m=='strong' else z/p[i-n]<b/a
        if m=='falling':return z<p[i-n]
        if m=='lose':return p[i-1]>=fmean(p[i-n:i]) and z<fmean(p[i-n+1:i+1])
        if m=='gain':return z>=p[i-n]*(1+v/100)-1e-10
        if m=='loss':return z<=p[i-n]*(1-v/100)+1e-10
        if m=='quiet':return self.rows[i]['volume']<v*fmean(r['volume'] for r in self.rows[i-n:i])
        if m in ('high_break','low_break','box'):
            w=self.rows[i-n:i]
            hi=max(r['high'] for r in w)
            lo=min(r['low'] for r in w)
            if m=='box':return hi<lo*(1+v/100)
            return z>hi if m=='high_break' else z<lo
        kind,op=m.split('_')
        if kind=='bias':x=100*(z/self.lines('ma',n)[0][i]-1)
        elif kind=='ma':
            a=self.lines('ma',n)[0]
            b=self.lines('ma',c['slow'])[0]
        elif kind=='ema':a,b=p,self.lines('ema',n)[0]
        elif kind=='boll':
            mid,upper,lower=self.lines(kind,n,width=c['width'])
            if op=='narrow':return (upper[i]-lower[i])*100/mid[i]<v
            a,b=p,dict(high=upper,low=lower,mid=mid)[op]
            op='down' if op=='low' else 'up'
        elif kind in ('kdj','macd'):
            a,b=self.lines(kind,n,c.get('slow',0),c.get('signal',0))
            if op in ('gt','lt'):
                x=a[i]
                if kind=='macd':v=0
        else:
            a=self.lines(kind,n)[0]
            x=a[i]
        if op in ('gt','lt'):
            if kind in ('ma','ema'):x,v=a[i],b[i]
            return x>v if op=='gt' else x<v
        last,now=(v,v) if kind=='rsi' else (b[i-1],b[i])
        return (a[i-1]<=last and a[i]>now) if op=='up' else (a[i-1]>=last and a[i]<now)

    def met(self,c,i):
        if 'conditions' in c:
            return bool(c['conditions']) and (all if c['mode']=='all' else any)(self.met(t,i) for t in c['conditions'])
        if i+1<needed(c):return False
        single={k:v for k,v in c.items() if k!='within'} if 'within' in c else c
        return any(self.test(single,i-j) for j in range(c.get('within',1)))

def matches(rows,cond):
    return Series(rows).met(cond,len(rows)-1)

def evaluate(rows,rule,series=None,pos=None):
    if len(rows)<lookback(rule):return None
    series=series or Series(rows)
    if pos is None:pos=len(rows)-1
    for key in GROUPS:
        if series.met(rule[key],pos):
            weight={'exit':0,'reduce':rule['reduced'],'entry':rule['weight']}[key]
            return dict(stage=key,fraction=weight/100)
    return dict(stage='hold',fraction=None)
