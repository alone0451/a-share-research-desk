"""Intraday replay over consecutive complete sessions. Times on provider bars are end times."""
import math
from datetime import datetime
from collections import Counter, defaultdict

import engine
import intraday


def clock(minutes):
    return f'{minutes//60:02}:{minutes%60:02}'


def fetch(symbol,step,query):
    url=f'https://quotes.sina.cn/cn/api/json_v2.php/CN_MarketDataService.getKLineData?symbol={symbol}&scale={step}&ma=no&datalen=1970'
    try:
        rows=query(url)
        if rows:
            return group(rows,step),'新浪'
    except (ValueError,TypeError,KeyError,IndexError,OSError):
        pass
    code=('1.' if symbol.startswith('sh') else '0.')+symbol[2:]
    url=('https://push2his.eastmoney.com/api/qt/stock/kline/get?secid='+code+
         '&fields1=f1,f2,f3,f4,f5,f6&fields2=f51,f52,f53,f54,f55,f56,f57,f58,f59,f60,f61&klt='+str(step)+'&fqt=0&end=20500101&lmt=15000')
    rows=[]
    for raw in query(url)['data']['klines']:
        stamp,o,c,h,l,v,a=raw.split(',')[:7]
        rows.append(dict(day=stamp,open=o,close=c,high=h,low=l,volume=float(v)*100,amount=a))
    return group(rows,step),'东方财富'


def group(rows,step):
    expected=[clock(t) for start in (570,780) for t in range(start+step,start+121,step)]
    grouped=defaultdict(list)
    for row in rows:
        day,t=row['day'].split()
        datetime.strptime(day,'%Y-%m-%d')
        bar={k:float(row[k]) for k in ('open','high','low','close','volume','amount')}
        grouped[day].append(dict(bar,time=t[:5]))
    result={}
    for day,bars in grouped.items():
        times=[b['time'] for b in bars]
        # Some feeds aggregate the closing auction in the 15:00 print.
        if times!=expected and not (step==1 and times==expected[:-3]+['15:00']):continue
        if not all(valid(b) for b in bars) or sum(b['volume'] for b in bars)<=0:continue
        result[day]=bars
    if not result:raise ValueError('没有完整的分钟交易日')
    return result


def valid(b):
    if not all(math.isfinite(b[k]) for k in ('open','high','low','close','volume','amount')):return False
    if not (0<b['low']<=min(b['open'],b['close'])<=max(b['open'],b['close'])<=b['high']):return False
    if not b['volume']:return b['amount']==0
    return b['volume']>0 and b['low']-.02<=b['amount']/b['volume']<=b['high']+.02


def align(raw,daily):
    # Minute data is unadjusted. Match prices and VWAP to the daily forward-adjusted basis.
    factor=daily['close']/raw[-1]['close']
    prices=dict(open=raw[0]['open'],high=max(b['high'] for b in raw),low=min(b['low'] for b in raw))
    if any(abs(value*factor-daily[k])>.025 for k,value in prices.items()):
        raise ValueError('分钟与日线高低开不一致')
    volume=amount=0
    bars=[]
    for b in raw:
        volume+=b['volume']
        amount+=b['amount']
        bars.append(dict({k:round(b[k]*factor,6) for k in ('open','high','low','close')},
                         time=b['time'],volume=b['volume'],cum=volume,vwap=amount*factor/volume if volume else None))
    return bars,volume,amount


def buy(bars,base,rule):
    line=round(bars[0]['open']+rule['factor']*base['width'],8)
    last=bars[0]['open']
    why='未在窗口上穿'
    for i,b in enumerate(bars[:-1]):
        if b['time']>rule['end']:break
        if b['volume'] and rule['start']<=b['time'] and last<line<=b['close']:
            pct=100*b['cum']/base['previousVolume']
            if pct>rule['volumePct']:
                return i+1,b['time'],f"上穿 {line:.3f}，累计量为昨量 {pct:.1f}%"
            why='上穿时量能不足'
        last=b['close']
    return None,None,why


def sell(bars,age,previous,cost,width,r):
    stop,target,trail=intraday.exit_levels(cost,width,r)
    opening=bars[0]['open']
    if opening>target:return 0,'09:30','开盘盈利退出',None
    if age==1 and opening<previous:return 0,'09:30','次日低开止损',None
    armed=above=False
    for i,b in enumerate(bars):
        if b['low']<=stop:
            return i,b['time'],f'触及止损线 {stop:.3f}',min(b['open'],stop)
        if armed and above and b['vwap'] and b['close']<b['vwap']:
            return i+1,b['time'],'冲高后跌破分时均价',None
        armed=armed or b['close']>trail
        above=b['vwap'] and b['close']>=b['vwap']
        if age>=r['maxDays'] and b['time']>=r['exitTime']:
            return i+1,b['time'],'持仓到期',None
    return None,None,'',None


def replay(history,index,minutes,rule,name,capital,lot,step,limit=0,rates=None):
    dates={b['date']:i for i,b in enumerate(history)}
    warm=max(rule['window'],rule['minDays'],rule['rangeDays'])
    sessions=[]
    first=min(minutes) if minutes else ''
    warning=''
    for j in range(len(index)-1,-1,-1):
        day=index[j]['date']
        pos=dates.get(day)
        if day<first:break
        if pos is None or day not in minutes:
            warning=f'{day} 缺少完整日线或分钟数据'
            break
        if pos+1<warm or j+1<rule['indexDays']:
            warning='预热历史不足'
            break
        try:bars,volume,amount=align(minutes[day],history[pos])
        except ValueError as exc:
            warning=day+' '+str(exc)
            break
        sessions.append((pos,j,bars,volume,amount))
        if limit and len(sessions)==limit+1:break
    if len(sessions)<2:
        raise ValueError((warning or '样本不足')+'，至少需要连续两日，请更新行情或切换分钟周期')
    sessions.reverse()
    cash=peak=capital
    qty=cost=width=drawdown=invested=fees=0
    pending=None
    trades=[];curve=[];rounds=[];daily=[]
    reasons=Counter()
    for k,(pos,j,bars,volume,amount) in enumerate(sessions[1:],1):
        row=history[pos]
        day=row['date']
        daily.append(row)
        _,_,_,prev_vol,prev_amount=sessions[k-1]
        prev=history[pos-1]
        stop_fill=None
        if qty:
            if pending:
                i,signal,reason=0,*pending
            else:
                i,signal,reason,stop_fill=sell(bars,k-opened,prev['close'],cost,width,rule)
        else:
            base,reason=intraday.setup(history[:pos],name,index[:j],rule,lambda _:prev_amount)
            if base:
                base['previousVolume']=prev_vol
                i,signal,reason=buy(bars,base,rule)
            else:i=None
            if i is None:reasons[reason]+=1
        if i is not None:
            while i<len(bars) and not bars[i]['volume']:
                i+=1
                stop_fill=None
            if i>=len(bars) or (not qty and bars[i-1]['time']>rule['end']):
                if qty:pending=(signal,reason)
                else:reasons['无可成交分钟']+=1
            else:
                price=stop_fill if stop_fill is not None else bars[i]['open']
                minute=bars[i]['time'] if stop_fill is not None else ('09:30' if not i else '13:00' if bars[i-1]['time']=='11:30' else bars[i-1]['time'])
                n=-qty if qty else engine.order(dict(fraction=rule['weight']/100),price,0,cash,cash,lot,rates)
                if n:
                    price,parts=engine.execution(price,n,rates or engine.DEFAULT_FEES)
                    fee=parts['fee']
                    fees+=fee
                    cash-=price*n+fee
                    qty+=n
                    pnl=None
                    if n>0:
                        invested=n*price+fee
                        cost=price
                        width=base['width']
                        opened=k
                    else:
                        pnl=-price*n-fee-invested
                        rounds.append(pnl)
                        pending=None
                    trades.append(dict(date=day,time=minute,signal=signal,reason=reason,qty=n,price=round(price,4),
                                       fee=round(fee,2),pnl=round(pnl,2) if pnl is not None else None))
                else:reasons['资金不足一手']+=1
        equity=cash+qty*row['close']
        peak=max(peak,equity)
        drawdown=max(drawdown,100*(1-equity/peak))
        curve.append(round(equity,2))
    return dict(begin=daily[0]['date'],end=daily[-1]['date'],days=len(daily),step=step,capital=capital,
                total=round(100*(equity/capital-1),2),drawdown=round(drawdown,2),fees=round(fees,2),
                count=len(rounds),win=round(100*sum(p>0 for p in rounds)/len(rounds),1) if rounds else None,
                open_qty=qty,curve=curve,trades=trades,bars=daily,filters=dict(reasons),warning=warning,
                benchmark=round(100*(index[-1]['close']/index[sessions[1][1]]['open']-1),2))
