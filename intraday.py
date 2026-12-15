"""Configurable intraday range breakouts. Signals only, never simulated fills."""
from statistics import fmean
from datetime import datetime
import math

# Keep existing configurations on disk while the product is daily-only.
ENABLED=False
NAME='拉里波幅突破'
DEFAULT=dict(kind='range_breakout',indexDays=20,minDays=120,minAmount=3,window=10,
             squeeze=.8,rangeDays=1,factor=.6,start='10:00',end='14:30',volumePct=60,
             weight=15,gapPct=.5,trail=1.5,stopRange=.8,stopPct=3,maxDays=3,exitTime='14:55')
LIMITS=dict(indexDays=(2,200),minDays=(1,500),minAmount=(0,10000),window=(2,120),
            squeeze=(.01,5),rangeDays=(1,20),factor=(.01,10),volumePct=(1,1000),
            weight=(1,100),gapPct=(0,50),trail=(.01,20),stopRange=(.01,20),
            stopPct=(.01,50),maxDays=(1,120))


def validate(rule,number):
    if set(rule)!=set(DEFAULT) or rule.get('kind')!=DEFAULT['kind']:
        raise ValueError('波幅策略字段不完整或包含未知参数')
    out=dict(rule)
    for key,(lo,hi) in LIMITS.items():
        if isinstance(rule[key],bool) or not isinstance(rule[key],(float,int)):
            raise ValueError('波幅参数必须为数字')
        out[key]=number(rule[key],lo,hi,key in ('window','minDays','indexDays','rangeDays','maxDays'))
    for key in ('start','end','exitTime'):
        t=rule[key]
        if not isinstance(t,str) or datetime.strptime(t,'%H:%M').strftime('%H:%M')!=t or not trading(t) or t>='15:00':
            raise ValueError('请选择交易时段内的时间')
    if not out['start']<out['end']<out['exitTime']:
        raise ValueError('开仓起始、结束、到期退出时刻须依次递增')
    return out


def trading(t):
    return '09:30'<=t<='11:30' or '13:00'<=t<='15:00'


def width(rows,r):
    n=r['rangeDays']
    if len(rows)<n:raise ValueError('波幅历史不足')
    result=fmean(b['high']-b['low'] for b in rows[-n:])
    if not math.isfinite(result) or result<=0:raise ValueError('基准波幅无效')
    return result


def environment(index,r):
    n=r['indexDays']
    if len(index)<n:raise ValueError('沪深300历史不足')
    return index[-1]['close']>fmean(b['close'] for b in index[-n:])


def setup(rows,name,index,r,amount):
    """All inputs end on the last completed trading day. Fetch turnover only after cheap filters."""
    if not index or not rows or index[-1]['date']!=rows[-1]['date']:
        raise ValueError('前一交易日与沪深300日期不一致')
    if not environment(index,r):return None,f"沪深300未站上{r['indexDays']}日均线"
    if 'ST' in name.upper():return None,'已排除 ST'
    if len(rows)<max(r['minDays'],r['window'],r['rangeDays']):return None,'上市交易天数或历史不足'
    bars=rows[-r['window']:]
    ratios=[(b['high']-b['low'])/b['close'] for b in bars]
    mean=fmean(ratios)
    if mean<=0 or ratios[-1]>=mean*r['squeeze']:return None,'前一交易日振幅未充分收缩'
    if all(b['high']==b['low'] for b in rows[-r['rangeDays']:]):return None,'基准波幅为零'
    turnover=amount(rows[-1]['date'])
    if not math.isfinite(turnover) or turnover<=0:raise ValueError('前一交易日成交额无效')
    if turnover<=r['minAmount']*1e8:return None,'前一交易日成交额未超过门槛'
    if rows[-1]['volume']<=0:raise ValueError('前一交易日成交量缺失')
    return dict(base=rows[-1]['date'],width=round(width(rows,r),8),ratio=round(ratios[-1]/mean,4),
                amount=turnover,previousVolume=rows[-1]['volume'],previous=rows[-1]['close']),'通过盘前过滤'


def decision(action,reason,**details):
    return dict(action=action,reason=reason,**details)


def entry(q,base,r):
    if q['stale'] or q['date']<=base['base']:return decision('待更新','等待下一交易日有效报价')
    if abs(q['previous']-base['previous'])>.021:return decision('待核实','昨收与筛选数据不一致，请重新筛选')
    if 'ST' in q.get('name','').upper():return decision('排除','已排除 ST')
    bar=q['history'][-1]
    line=round(bar['open']+r['factor']*base['width'],8)
    clock=q['at'][11:16]
    volume=100*bar['volume']/base['previousVolume']
    details=dict(lines={'突破':line},volumePct=round(volume,1),width=base['width'],base=base['base'])
    def result(action,reason):return decision(action,reason,**details)
    if q['confirmed'] or clock>r['end']:return result('窗口已结束','本日不再开仓')
    if not trading(clock) or q['session']!='trading' or clock<r['start']:
        return result('等待窗口',f"开仓窗口 {r['start']} 至 {r['end']}，午休暂停")
    if q['price']<line:return result('等待突破','现价尚未达到突破线')
    if volume<=r['volumePct']:return result('量能不足','累计成交量未超过设定比例')
    points=q['points']
    if not points or points[0]['time']>'09:31':return result('待核实','缺少早盘分时，无法确认上穿时点')
    def minutes(t):return int(t[:2])*60+int(t[3:])
    if minutes(clock)-minutes(points[-1]['time'])>2:
        return result('待核实','分时落后于报价，无法确认上穿时点')
    last=bar['open']
    crossing=None
    for p in points+[dict(time=clock,price=q['price'],lots=bar['volume'])]:
        if p['time']>clock:break
        if last<line<=p['price']:crossing=p
        last=p['price']
    if not crossing or not r['start']<=crossing['time']<=r['end']:
        return result('等待再突破','最近上穿发生在窗口外或时点无法确认')
    if crossing.get('lots',0)*100<=base['previousVolume']*r['volumePct']:
        return result('等待再突破','上穿时量能不足，等待下一次有效上穿')
    details['trigger']=crossing['time']
    return result('已突破',crossing['time']+' 上穿突破线，量能达标')


def exit_levels(cost,base,r):
    stop=round(max(cost-r['stopRange']*base,cost*(1-r['stopPct']/100)),8)
    target=round(cost*(1+r['gapPct']/100),8)
    trail=round(cost+r['trail']*base,8)
    return stop,target,trail


def position(q,holding,r,calendar):
    date,cost=holding.get('buyDate'),holding.get('cost')
    if not date or not cost:return decision('待补录','请在持仓设置补录买入日期和成本价')
    if q['stale'] or date>q['date']:return decision('待更新','等待有效持仓行情')
    history=q['history']
    if date not in {b['date'] for b in history} or date not in calendar or q['date'] not in calendar:
        return decision('待核实','买入日或当前交易日缺少行情，请核对日期')
    base=width([b for b in history if b['date']<date],r)
    age=sum(date<day<=q['date'] for day in calendar)
    stop,target,trail=exit_levels(cost,base,r)
    info=dict(age=age,width=round(base,4),lines={'开盘止盈':target,'止损':stop,'回落观察':trail})
    if not age:return decision('持有','买入当天受 T+1 限制，次一交易日起检查退出条件',**info)
    bar=history[-1]
    reason=''
    if bar['open']>target:reason='开盘价超过盈利退出线'
    elif age==1 and bar['open']<q['previous']:reason='开盘价低于昨收，触发低开止损'
    elif bar['low']<=stop:reason='盘中触及止损线'
    else:
        armed=above=False
        for p in q['points']:
            if armed and above and p.get('vwap') and p['price']<p['vwap']:
                reason=p['time']+' 冲高后跌破分时均价'
                break
            armed=armed or p['price']>trail
            above=p.get('vwap') and p['price']>=p['vwap']
        if not reason and (age>r['maxDays'] or age==r['maxDays'] and q['at'][11:16]>=r['exitTime']):
            reason='已达到持仓期限'
    if reason:
        if q['confirmed'] or q['session']!='trading':
            return decision('退出已触发',reason+'，休市中，请核对实际持仓',**info)
        return decision('清仓',reason+'，按实际成交更新持仓',**info)
    missing=not q['points'] or any(not p.get('vwap') for p in q['points'])
    return decision('持有','分时均价缺失，动态止盈暂不可核实' if missing else '尚未触发退出条件',**info)
