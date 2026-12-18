"""Close-based research calculations shared by the dashboard and replay."""
from combinations import evaluate, matches, lookback, pullback_rule, research_rules
import intraday
import industries
import csv
import json
import math
from pathlib import Path
from statistics import fmean
from defaults import initialize_data, default_account
from combinations import Series, SCHEMA, relative, leaves, EXTRA

ROOT = Path(__file__).resolve().parent
DATA = ROOT / 'data'
initialize_data(DATA)
CLOSING_HISTORIES = {}


def action_label(n, qty, bound=True):
    if n is None:
        return '样本不足' if bound else '待绑定'
    return ('加仓' if qty else '买入') if n>0 else ('清仓' if -n==qty else '减仓') if n<0 else ('持有' if qty else '观察')


def read(name, *, for_update=False):
    value = json.loads((DATA / name).read_text())
    if name == 'account.json':
        if not intraday.ENABLED and not for_update:
            hidden=value.pop('intraday',{})
            for holding in value['stocks'].values():
                if holding['rule'] in hidden or holding['rule']==intraday.NAME and intraday.NAME not in value['rules']:
                    holding['rule']=''
                    holding['bindingPaused']=True
        if intraday.ENABLED and intraday.NAME not in value['rules']:
            value.setdefault('intraday',{}).setdefault(intraday.NAME,dict(intraday.DEFAULT))
        value['rules'].setdefault('趋势回踩企稳', pullback_rule())
        for name,rule in default_account()['rules'].items():value['rules'].setdefault(name,rule)
    return value


def bars(symbol):
    if not (DATA/(symbol+'.csv')).exists() and symbol in ('sh000001','sh000300'):
        return read('indices.json').get(symbol,[]) if (DATA/'indices.json').exists() else []
    with (DATA / (symbol + '.csv')).open() as f:
        return [dict(date=r['date'], **{k: float(v) for k, v in r.items() if k != 'date'}) for r in csv.DictReader(f)]


def change(prices, days):
    return round(100 * (prices[-1] / prices[-days - 1] - 1), 2) if len(prices) > days else None


def condition_reason(c):
    days=c['days']
    metric=c['metric']
    if c.get('within',1)>1:
        return f"近{c['within']}日内曾"+condition_reason({k:v for k,v in c.items() if k!='within'})
    if metric in EXTRA:
        params=' / '.join(str(c[k]) for k in ('days','slow','signal','width') if k in c)
        return EXTRA[metric]+str(c.get('value',''))+'（'+params+'）'
    value=c.get('value')
    confirm=c.get('confirm',1)
    if metric in ('above','below'):
        duration=f'连续{confirm}日' if confirm>1 else ''
        direction='高于' if metric=='above' else '低于'
        return f'股价{duration}{direction}{days}日均线'
    return {
        'rising':f'{days}日均线高于前一交易日',
        'reclaim':f'股价重新站上{days}日均线',
        'breakout':f'股价突破此前{days}日最高收盘价',
        'volume':f'成交量达到此前{days}日均量的{value}倍或以上',
        'drawdown':f'股价较近{days}日最高收盘价回撤至少{value}%',
        'atr_drawdown':f'较近{days}日最高收盘价的回撤达到{value}倍平均真实波幅（ATR）'
    }[metric]


def signal(rows, rule, *, explain=False,series=None,pos=None):
    if rule.get('kind') == 'combo':
        series=series or Series(rows)
        if pos is None:pos=len(rows)-1
        try:sig=evaluate(rows,rule,series,pos)
        except ValueError as e:
            if not explain:raise
            return dict(stage='unknown',fraction=None,reason=str(e))
        if explain and sig and sig['stage']!='hold':
            conditions=leaves(rule[sig['stage']])
            met=[]
            for c in conditions:
                try:
                    if series.met(c,pos):met.append(condition_reason(c))
                except ValueError:continue
            sig['reason']='，且'.join(met[:2]) if len(met)<=2 else f'{met[0]}等{len(met)}项条件已满足'
        return sig
    closes = [r['close'] for r in rows[-rule['slow']:]]
    if len(closes) < rule['slow']:
        return None
    fast = fmean(closes[-rule['fast']:])
    slow = fmean(closes)
    # Thresholds evaluated on completed closes only.
    stop = max(closes) * (1 - rule['stop'] / 100)
    active = closes[-1] >= max(fast, stop) and fast > slow
    fraction = rule['weight'] / 100 if active else (rule['weight'] / 200 if fast > slow and closes[-1] >= max(slow, stop) else 0)
    sig=dict(fast=round(fast, 3), slow=round(slow, 3), stop=round(stop, 3), fraction=fraction)
    if explain:
        short,long=rule['fast'],rule['slow']
        if closes[-1]<stop:
            reason=f'股价较近{long}日最高收盘价回撤超过{rule["stop"]}%'
        elif fast<=slow:
            reason=f'{short}日均线未高于{long}日均线'
        elif closes[-1]<slow:
            reason=f'股价低于{long}日均线'
        elif not active:
            reason=f'股价低于{short}日均线，但仍在{long}日均线或以上'
        else:
            reason=f'{short}日均线高于{long}日均线，股价不低于{short}日均线'
        sig['reason']=reason
    return sig


def timed_exit(rule,days):
    limit=rule.get('maxHoldDays')
    if limit and days>=limit:
        return dict(stage='exit',fraction=0,reason=f'已达到最长持仓 {limit} 个交易日',timed=True)


def market_flags(index,days):
    """Only the close and trailing average available on each signal date."""
    if not days:return {}
    flags={}
    closes=[r['close'] for r in index]
    for i in range(days-1,len(index)):
        flags[index[i]['date']]=closes[i]>fmean(closes[i-days+1:i+1])
    return flags


def daily_decision(rows,rule,qty,cost,held,high,cooldown,market,*,explain=False,series=None,pos=None):
    price=rows[-1]['close']
    def exit_signal(reason):
        return dict(stage='exit',fraction=0,reason=reason,risk=True)
    missing=''
    if qty:
        if cost and cost>0:
            loss=rule.get('stopLossPct')
            profit=rule.get('takeProfitPct')
            if loss and price<=cost*(1-loss/100)+1e-9:
                return exit_signal(f'较成本 {cost:.2f} 元亏损达到 {loss:g}%，触发固定止损')
            if profit and price>=cost*(1+profit/100)-1e-9:
                return exit_signal(f'较成本 {cost:.2f} 元盈利达到 {profit:g}%，触发固定止盈')
            trail=rule.get('trailPct')
            if trail and high and high>cost and high+1e-9>=cost*(1+rule.get('trailStartPct',0)/100) and price<=high*(1-trail/100)+1e-9:
                return exit_signal(f'从持仓最高收盘 {high:.2f} 元回落达到 {trail:g}%，触发盈利回撤退出')
        elif any(rule.get(k) for k in ('stopLossPct','takeProfitPct','trailPct')):
            missing='请核对持仓成本'
        timed=timed_exit(rule,held or 0)
        if timed:return timed
        if ((rule.get('maxHoldDays') or rule.get('minHoldDays')) and held is None) or (rule.get('trailPct') and high is None):
            missing='请补录或核对本轮首次买入日及对应日线'
    if qty and rule.get('minHoldDays') and (held or 0)<rule['minHoldDays']:
        if missing:return dict(stage='unknown',fraction=None,reason=missing)
        return dict(stage='hold',fraction=None,blocked=True,reason='最短持仓期内，保留风控退出')
    sig=signal(rows,rule,explain=explain,series=series,pos=pos)
    if sig and (sig.get('stage')=='reduce' or sig.get('fraction')==0):return sig
    if missing:return dict(stage='unknown',fraction=None,reason=missing)
    if not qty and cooldown:
        return dict(stage='hold',fraction=None,blocked=True,reason=f'清仓冷却期，暂缓买入，还需等待 {cooldown} 个交易日')
    period=rule.get('marketDays')
    if period and market is not True and sig and sig.get('fraction'):
        why=f'沪深300未高于 {period} 日均线' if market is False else '缺少同日沪深300行情或均线历史'
        if qty:
            # Preserve reductions to a target, while prohibiting any increase.
            return dict(sig,stage='reduce',blocked=True,reason=why+'，只允许减仓')
        return dict(stage='hold',fraction=None,blocked=True,reason=why+'，暂缓买入')
    return sig


def holding_signal(rows,rule,holding,index=None):
    if not rows:return None
    date=holding.get('buyDate')
    days=high=None
    if holding['qty'] and date:
        if any(r['date']==date for r in rows):
            closes=[r['close'] for r in rows if r['date']>=date]
            days=len(closes)
            high=max(closes)
        elif date<rows[0]['date'] and len(rows)>=rule.get('maxHoldDays',math.inf):
            return timed_exit(rule,len(rows))
    cooldown=0
    last=holding.get('lastExitDate')
    if not holding['qty'] and rule.get('cooldownDays') and last:
        cooldown=max(0,rule['cooldownDays']-sum(r['date']>last for r in rows))
    market=None
    if rule.get('marketDays'):
        day=rows[-1]['date']
        history=index if index is not None else confirmed_bars('sh000300')
        recent=[b for b in history if b['date']<=day][-rule['marketDays']:]
        market=market_flags(recent,rule['marketDays']).get(day)
    series=None
    if relative(rule):
        idx=index if index is not None else confirmed_bars('sh000300')
        series=Series(rows,{b['date']:b['close'] for b in idx})
    sig=daily_decision(rows,rule,holding['qty'],holding.get('cost'),days,high,cooldown,market,explain=True,series=series)
    if sig and days:sig['heldDays']=days
    return sig


# Monetary minimum in yuan, slippage in percent, remaining rates per 10,000.
DEFAULT_FEES=dict(commission=3,minimum=5,stamp=5,transfer=.1,slippage=0)


def normalize_fees(data):
    if not isinstance(data,dict) or data.keys()!=DEFAULT_FEES.keys():
        raise ValueError('请完整填写五项交易费率')
    for key,value in data.items():
        upper=10000 if key=='minimum' else 99 if key=='slippage' else 1000
        if type(value) not in (int,float) or not 0<=value<=upper:
            raise ValueError(f'费率设置超出范围，请输入 0 至 {upper} 之间的数字')
    return dict(data)


def execution(price,n,rates):
    fill=price*(1+(1 if n>0 else -1)*rates['slippage']/100)
    amount=abs(n)*fill
    commission=max(rates['minimum'],amount*rates['commission']/10000)
    stamp=amount*rates['stamp']/10000 if n<0 else 0
    transfer=amount*rates['transfer']/10000
    return fill,dict(commission=commission,stamp=stamp,transfer=transfer,
                     fee=commission+stamp+transfer,slippage=abs(n)*abs(fill-price))


def break_even_quote(total_cost,qty,rates):
    # Find the first cent quote whose net sale covers the recorded cost.
    if qty<=0 or total_cost<=0 or not math.isfinite(total_cost):return None
    def covers(cents):
        fill,fees=execution(cents/100,-qty,rates)
        return fill*qty-fees['fee']>=total_cost-1e-8
    low,high=0,max(1,math.ceil(total_cost*100/qty))
    while not covers(high):high*=2
    while high-low>1:
        mid=(high+low)//2
        if covers(mid):high=mid
        else:low=mid
    return high/100


def trade_estimate(price,n,rates,cost=None):
    if not n or not price or price<=0 or not math.isfinite(price):return None
    fill,fees=execution(price,n,rates)
    shares=abs(n)
    result=dict(side='买入' if n>0 else '卖出',shares=shares,quote=price,fill=round(fill,6),
                **{k:round(v,2) for k,v in fees.items()})
    if n>0:
        outlay=fill*shares+fees['fee']
        result.update(buy_total=round(outlay,2),break_even_quote=break_even_quote(outlay,shares,rates))
    else:
        net=fill*shares-fees['fee']
        result['sell_net']=round(net,2)
        if cost and cost>0 and math.isfinite(cost):
            result.update(net_profit=round(net-cost*shares,2),break_even_quote=break_even_quote(cost*shares,shares,rates))
    return result


def order(sig, price, qty, cash, capital, lot=100, rates=None):
    if sig.get('stage')=='unknown':return None
    if sig.get('stage') == 'hold':
        return 0
    target = int(capital * sig['fraction'] / price / lot) * lot
    if sig.get('stage') == 'reduce' and not sig.get('blocked'):
        # Sell the smallest whole-lot amount that respects the cap.
        limit = capital * sig['fraction'] / price
        excess = qty - limit
        return -min(qty, max(0, math.ceil((excess-1e-9)/lot))*lot)
    if target == 0:
        return -qty
    if target < qty:
        return -((qty - target) // lot * lot)
    if sig.get('blocked'):return 0
    rates=rates or DEFAULT_FEES
    # Both the percentage and the minimum commission must fit in cash.
    fill=price*(1+rates['slippage']/100)
    factor=1+rates['transfer']/10000
    available=max(0,min((cash-rates['minimum'])/factor,cash/(factor+rates['commission']/10000)))/fill
    return min((target - qty) // lot, int((available+1e-9) / lot)) * lot


def replay(rows, rule, capital, lot=100, *, warmup=None, market=None, rates=None, series=None):
    rates=rates or DEFAULT_FEES
    costs=dict(commission=0.,stamp=0.,transfer=0.,fee=0.,slippage=0.)
    cash, qty, basis, pending = capital, 0, 0, None
    trades, rounds, curve = [], [], []
    pnl = peak_drawdown = 0
    peak = capital
    window = lookback(rule)
    held=high=cooldown=0
    previous=None
    market=market or {}
    # A funded account starts on the first official open. Earlier closes
    # seed indicators and the pending order only, never equity or positions.
    prefix=[] if warmup is None else warmup[-window:]
    history=prefix+rows
    if series is None:
        idx=confirmed_bars('sh000300') if relative(rule) else []
        series=Series(history,{b['date']:b['close'] for b in idx})
    offset=len(series.rows)-len(history)
    if warmup is not None:
        if len(prefix)<window or prefix[-1]['date']>=rows[0]['date']:
            raise ValueError('区间前预热日线不足或日期重叠')
        pending=daily_decision(prefix,rule,0,0,0,0,0,market.get(prefix[-1]['date']),series=series,pos=offset+len(prefix)-1)
    for i, row in enumerate(rows):
        pos=len(prefix)+i
        if pending is not None:
            px = row['open']
            n = order(pending, px, qty, cash, cash + qty * px, lot,rates)
            if n:
                px,parts=execution(px,n,rates)
                fee=parts['fee']
                for key in costs:costs[key]+=parts[key]
                cash -= n*px + fee
                if n > 0:
                    basis = (basis*qty + px*n + fee)/(qty+n)
                else:
                    pnl += -n*(px-basis)-fee
                qty += n
                if qty == 0:
                    rounds.append(pnl)
                    pnl = basis = high = 0
                    cooldown=rule.get('cooldownDays',0)
                trade=dict(date=row['date'],signal=history[pos-1]['date'],qty=n,price=px,**{key:round(value,2) for key,value in parts.items()})
                if pending.get('timed') or pending.get('risk'):trade['reason']=pending['reason']
                trades.append(trade)
        equity = cash + qty*row['close']
        peak = max(peak, equity)
        peak_drawdown = max(peak_drawdown, 100*(1-equity/peak))
        curve.append(round(equity, 2))
        held=held+1 if qty else 0
        previous=pending
        if qty:high=max(high,row['close'])
        pending=daily_decision(history[max(0,pos-window+1):pos+1],rule,qty,basis,held,high,cooldown,market.get(row['date']),series=series,pos=offset+pos)
        if cooldown:cooldown-=1
    gross=100*((equity+costs['fee']+costs['slippage'])/capital-1)
    return dict(gross=round(gross,2),fees=round(costs['fee'],2),slippage=round(costs['slippage'],2),
                costs={key:round(value,2) for key,value in costs.items()},feeRates=rates,
                lastDecision=pending,priorDecision=previous,count=len(rounds), win=round(100*sum(v>0 for v in rounds)/len(rounds),1) if rounds else None,
                total=round(100*(curve[-1]/capital-1),2), drawdown=round(peak_drawdown,2), trades=trades, curve=curve,
                begin=rows[0]['date'], end=rows[-1]['date'], days=len(rows), warmup=len(prefix), open_qty=qty)


def confirmed_bars(symbol):
    saved=bars(symbol)
    recent=CLOSING_HISTORIES.get(symbol)
    return recent if recent and (not saved or recent[-1]['date']>=saved[-1]['date']) else saved


def position_summary(s,p,rows,acct,cash):
    prices=[r['close'] for r in rows]; price=prices[-1]; qty=p['qty']
    rule=acct['rules'].get(p['rule'])
    sig=holding_signal(rows,rule,p) if rule else None
    n=order(sig, price, qty, cash, acct['capital'], 200 if s.startswith('sh688') else 100,acct.get('feeRates')) if sig else None
    action='待监测' if p['rule'] in acct.get('intraday',{}) else action_label(n,qty,bool(rule))
    if sig and sig.get('stage')=='unknown':action='待核实'
    return dict(symbol=s,action=action,n=n,sig=sig,date=rows[-1]['date'],rule=p['rule'],
                qty=qty,price=price,pct=change(prices,1))


def dashboard():
    acct,cat,funds = read('account.json'),read('catalog.json'),read('funds.json')
    industries.cover_catalog(DATA,cat)
    history={s:confirmed_bars(s) if s in acct['stocks'] else bars(s) for s in cat}
    stocks=acct['stocks']
    mv=sum(history[s][-1]['close']*p['qty'] for s,p in stocks.items())
    cash=acct.get('cash',acct['capital']-mv)
    items=[]
    for s,p in stocks.items():
        rows=history[s]
        rule=acct['rules'].get(p['rule'])
        summary=position_summary(s,p,rows,acct,cash)
        market=market_flags(history.get('sh000300',[]),rule.get('marketDays')) if rule else {}
        try:trades = replay(rows,rule,acct['capital'],200 if s.startswith('sh688') else 100,market=market,rates=acct.get('feeRates'))['trades'] if rule else []
        except ValueError:
            if not relative(rule):raise
            trades=[]
        items.append(dict({**cat[s],**p,**summary},trades=trades,history=rows,fund=funds.get(s)))
    idx=history.get('sh000300',[]); end=min((rows[-1]['date'] for rows in history.values() if rows),default='暂无行情')
    idxp=[r['close'] for r in idx if r['date']<=end]; groups={}
    refdates=[r['date'] for r in idx if r['date']<=end][-21:]
    for s,rows in history.items():
        sector=cat[s]['sector']
        if sector in ('指数','未分类'):continue
        if len(refdates)<21:continue
        bydate={r['date']:r['close'] for r in rows}
        if not all(d in bydate for d in refdates):continue
        prices=[bydate[d] for d in refdates]
        groups.setdefault(sector,[]).append([change(prices,n) for n in (1,5,20)])
    sectors=[dict(name=k,count=len(v),day=round(fmean(x[0] for x in v),2),week=round(fmean(x[1] for x in v),2),rel=round(fmean(x[1] for x in v)-change(idxp,5),2),month=round(fmean(x[2] for x in v),2),up=sum(x[1]>0 for x in v)) for k,v in groups.items()]
    indices=[]
    for s in ['sh000300','sh000001']:
        rows=history[s];prices=[r['close'] for r in rows]
        indices.append(dict(symbol=s,history=rows,name=cat[s]['name'],price=prices[-1] if prices else None,day=change(prices,1),week=change(prices,5),date=rows[-1]['date'] if rows else '暂无行情',series=prices[-60:]))
    return dict(metricSchema=SCHEMA,builtins=[n for n,r in default_account()['rules'].items() if acct['rules'].get(n)==r],feeDefaults=DEFAULT_FEES,account=acct,catalog=cat,items=items,market=read('market.json'),cash=cash,mv=mv,indices=indices,sectors=sorted(sectors,key=lambda x:-x['rel']),sectorDate=end)
