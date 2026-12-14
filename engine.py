"""Close-based research calculations shared by the dashboard and replay."""
from combinations import evaluate, matches, lookback, pullback_rule, research_rules
import csv
import json
import math
from pathlib import Path
from statistics import fmean
from defaults import initialize_data

ROOT = Path(__file__).resolve().parent
DATA = ROOT / 'data'
initialize_data(DATA)
CLOSING_HISTORIES = {}


def action_label(n, qty, bound=True):
    if n is None:
        return '样本不足' if bound else '待绑定'
    return ('加仓' if qty else '买入') if n>0 else ('清仓' if -n==qty else '减仓') if n<0 else ('持有' if qty else '观察')


def read(name):
    value = json.loads((DATA / name).read_text())
    if name == 'account.json':
        value['rules'].setdefault('趋势回踩企稳', pullback_rule())
        for name,rule in research_rules().items():value['rules'].setdefault(name,rule)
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


def signal(rows, rule, *, explain=False):
    if rule.get('kind') == 'combo':
        sig=evaluate(rows, rule)
        if explain and sig and sig['stage']!='hold':
            conditions=rule[sig['stage']]['conditions']
            met=[condition_reason(c) for c in conditions if matches(rows,c)]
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


def order(sig, price, qty, cash, capital, lot=100):
    if sig.get('stage') == 'hold':
        return 0
    target = int(capital * sig['fraction'] / price / lot) * lot
    if sig.get('stage') == 'reduce':
        # Sell the smallest whole-lot amount that respects the cap.
        limit = capital * sig['fraction'] / price
        excess = qty - limit
        return -min(qty, max(0, math.ceil((excess-1e-9)/lot))*lot)
    if target == 0:
        return -qty
    if target < qty:
        return -((qty - target) // lot * lot)
    available = max(0, cash - 5) / (price * 1.001)
    return min((target - qty) // lot, int(available / lot)) * lot


def replay(rows, rule, capital, lot=100, *, warmup=None):
    cash, qty, basis, pending = capital, 0, 0, None
    trades, rounds, curve = [], [], []
    pnl = peak_drawdown = 0
    peak = capital
    window = lookback(rule)
    # A funded account starts on the first official open. Earlier closes
    # seed indicators and the pending order only, never equity or positions.
    prefix=[] if warmup is None else warmup[-window:]
    if warmup is not None:
        if len(prefix)<window or prefix[-1]['date']>=rows[0]['date']:
            raise ValueError('区间前预热日线不足或日期重叠')
        pending=signal(prefix,rule)
    history=prefix+rows
    for i, row in enumerate(rows):
        pos=len(prefix)+i
        if pending is not None:
            px = row['open']
            n = order(pending, px, qty, cash, cash + qty * px, lot)
            if n:
                fee = max(5, abs(n)*px*.0003) + abs(n)*px*(.00051 if n < 0 else .00001)
                cash -= n*px + fee
                if n > 0:
                    basis = (basis*qty + px*n + fee)/(qty+n)
                else:
                    pnl += -n*(px-basis)-fee
                qty += n
                if qty == 0:
                    rounds.append(pnl)
                    pnl = basis = 0
                trades.append(dict(date=row['date'], signal=history[pos-1]['date'], qty=n, price=px))
        equity = cash + qty*row['close']
        peak = max(peak, equity)
        peak_drawdown = max(peak_drawdown, 100*(1-equity/peak))
        curve.append(round(equity, 2))
        pending = signal(history[max(0,pos-window+1):pos+1],rule)
    return dict(count=len(rounds), win=round(100*sum(v>0 for v in rounds)/len(rounds),1) if rounds else None,
                total=round(100*(curve[-1]/capital-1),2), drawdown=round(peak_drawdown,2), trades=trades, curve=curve,
                begin=rows[0]['date'], end=rows[-1]['date'], days=len(rows), warmup=len(prefix), open_qty=qty)


def confirmed_bars(symbol):
    saved=bars(symbol)
    recent=CLOSING_HISTORIES.get(symbol)
    return recent if recent and (not saved or recent[-1]['date']>=saved[-1]['date']) else saved


def dashboard():
    acct,cat,funds = read('account.json'),read('catalog.json'),read('funds.json')
    history={s:confirmed_bars(s) if s in acct['stocks'] else bars(s) for s in cat}
    stocks=acct['stocks']
    mv=sum(history[s][-1]['close']*p['qty'] for s,p in stocks.items())
    cash=acct.get('cash',acct['capital']-mv)
    items=[]
    for s,p in stocks.items():
        rows=history[s]; prices=[r['close'] for r in rows]; price=prices[-1]; qty=p['qty']
        rule=acct['rules'].get(p['rule'])
        sig=signal(rows,rule,explain=True) if rule else None
        n=order(sig, price, qty, cash, acct['capital'], 200 if s.startswith('sh688') else 100) if sig else None
        action=action_label(n,qty,bool(rule))
        trades = replay(rows,rule,acct['capital'],200 if s.startswith('sh688') else 100)['trades'] if rule else []
        items.append(dict(trades=trades,symbol=s,**cat[s],**p,price=price,pct=change(prices,1),history=rows,date=rows[-1]['date'],sig=sig,n=n,action=action,fund=funds.get(s)))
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
    return dict(account=acct,catalog=cat,items=items,market=read('market.json'),cash=cash,mv=mv,indices=indices,sectors=sorted(sectors,key=lambda x:-x['rel']),sectorDate=end)
