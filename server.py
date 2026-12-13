import argparse
import csv
import errno
import io
import json
import math
import os
import re
import sys
import threading
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime
from http.server import SimpleHTTPRequestHandler, ThreadingHTTPServer
from urllib.request import Request, urlopen
from zoneinfo import ZoneInfo

from combinations import normalize, lookback
import model_settings as models
from feeds import breadth, latest_fund, market_snapshot
from engine import DATA, ROOT, bars, dashboard, read, replay, signal, order

lock = threading.RLock()
maintenance = threading.RLock()


def save(path, content):
    temp = path.with_suffix('.tmp')
    temp.write_text(content, encoding='utf-8')
    temp.replace(path)


def store(name, value):
    save(DATA/name, json.dumps(value, ensure_ascii=False))


def number(value, lo, hi, integer=False):
    n = float(value)
    if not math.isfinite(n) or not lo <= n <= hi or (integer and not n.is_integer()):
        raise ValueError('数值超出允许范围')
    return int(n) if integer else n


def query(url, body=None, headers=None):
    req=Request(url, data=json.dumps(body).encode() if body is not None else None, headers={'User-Agent':'Mozilla/5.0',**(headers or {})})
    with urlopen(req, timeout=12) as r:return json.load(r)


def sina_adjusted(symbol,limit=640):
    daily = query('https://quotes.sina.cn/cn/api/json_v2.php/CN_MarketDataService.getKLineData?symbol='+symbol+'&scale=240&ma=no&datalen='+str(limit))
    req = Request('https://finance.sina.com.cn/realstock/company/'+symbol+'/qfq.js',headers={'User-Agent':'Mozilla/5.0'})
    with urlopen(req,timeout=12) as response:
        script = response.read().decode('gb18030')
    payload,_ = json.JSONDecoder().raw_decode(script.split('=',1)[1].lstrip())
    factors = sorted(((v['d'],float(v['f'])) for v in payload['data']),reverse=True)
    rows = []
    for r in daily:
        factor = next((f for date,f in factors if date<=r['day']),0)
        if factor<=0:
            raise ValueError('缺少前复权因子')
        prices = [round(float(r[k])/factor,4) for k in ('open','close','high','low')]
        rows.append([r['day'],*prices,r['volume']])
    return rows


def download_daily(symbol):
    if symbol.startswith('bj'):
        url = ('https://push2his.eastmoney.com/api/qt/stock/kline/get?secid=0.'+symbol[2:]+
               '&fields1=f1,f2,f3,f4,f5,f6&fields2=f51,f52,f53,f54,f55,f56&klt=101&fqt=1&end=20500101&lmt=640')
        try:
            raw = sina_adjusted(symbol)
            name = symbol
        except (OSError,ValueError,TypeError,IndexError,KeyError):
            data = query(url)['data']
            raw = [line.split(',') for line in data['klines']]
            name = data.get('name',symbol)
    else:
        try:
            block=query('https://web.ifzq.gtimg.cn/appstock/app/fqkline/get?param='+symbol+',day,,,640,qfq')['data'][symbol]
            raw=block.get('qfqday') or block['day']
        except (OSError,ValueError,TypeError,KeyError,IndexError):
            if symbol in INDEX_CODES:
                raise
            raw=sina_adjusted(symbol)
            block={}
        quote=block.get('qt',{}).get(symbol) or []
        name=quote[1] if len(quote)>1 else symbol
    now=datetime.now(ZoneInfo('Asia/Shanghai'))
    rows=[dict(zip(('date','open','close','high','low','volume'), r[:6])) for r in raw if r[0]<now.date().isoformat() or (r[0]==now.date().isoformat() and now.hour>=15)]
    if len(rows)<30 or any(min(float(r[k]) for k in ('open','close','high','low'))<=0 for r in rows):
        raise ValueError('未取得完整日线')
    for row in rows:
        for key in ('open','close','high','low','volume'):
            row[key]=float(row[key])
            if not math.isfinite(row[key]):
                raise ValueError('日线包含无效数字')
    return rows,name


def fetch_daily(symbol):
    rows,name=download_daily(symbol)
    path=DATA/(symbol+'.csv')
    if path.exists() and rows[-1]['date']<bars(symbol)[-1]['date']:raise ValueError('接口数据早于缓存')
    buf=io.StringIO();w=csv.DictWriter(buf,fieldnames=rows[0]);w.writeheader();w.writerows(rows)
    with lock:save(path,buf.getvalue())
    return name


def preview(symbol):
    code = stock_code(symbol)
    account = read('account.json')
    holding = account['stocks'].get(code)
    rule = account['rules'].get(holding['rule']) if holding else None
    if not rule:
        return {'message': '绑定策略后可查看盘中预警'}
    now = datetime.now(ZoneInfo('Asia/Shanghai'))
    day = now.date().isoformat()
    if now.weekday() >= 5 or now.strftime('%H:%M') < '09:30':
        return {'message': '等待交易时段。操作计划按最近收盘计算。'}
    data = query('https://web.ifzq.gtimg.cn/appstock/app/fqkline/get?param='+code+',day,,,640,qfq')['data'][code]
    raw = data.get('qfqday') or data['day']
    quote = data.get('qt', {}).get(code) or []
    stamp = str(quote[30]) if len(quote) > 30 else ''
    if not re.fullmatch(r'\d{14}', stamp) or stamp[:8] != day.replace('-', '') or raw[-1][0] != day:
        return {'message': '数据源尚无当日有效行情'}
    rows = [dict(date=r[0], close=float(r[2]), volume=float(r[5])) for r in raw]
    price = rows[-1]['close']
    if not math.isfinite(price) or price <= 0 or abs(price-float(quote[3])) > 0.011:
        return {'message': '报价与日线尚未同步'}
    confirmed = stamp[8:] >= '150000' and now.hour >= 15
    sig = signal(rows, rule)
    if sig is None:
        return {'message': '历史不足，暂无法计算信号'}
    state = dashboard()
    n = order(sig,price,holding['qty'],state['cash'],account['capital'],200 if code.startswith('sh688') else 100)
    action = '买入或加仓' if n > 0 else '卖出或减仓' if n < 0 else '维持持仓'
    return {'message': ('收盘确认' if confirmed else '盘中预警（待收盘确认）')+' · '+action+' · 行情 '+day+' '+stamp[8:10]+':'+stamp[10:12], 'confirmed': confirmed}


def refresh_one(sym):
    try:fetch_daily(sym);return True
    except (OSError,ValueError,KeyError,TypeError,IndexError):return False


def refresh_fund(symbol):
    try:
        fund=latest_fund(symbol,query)
        with lock:
            all_funds=read('funds.json');all_funds[symbol]=fund;store('funds.json',all_funds)
        return True
    except (OSError,ValueError,KeyError,TypeError,IndexError):return False


def stock_code(value):
    code = str(value).strip().lower()
    if re.fullmatch(r'\d{6}', code):
        code = ('sh' if code.startswith('6') else 'bj' if code.startswith('92') else 'sz') + code
    if not re.fullmatch(r'(sh(60|68)|sz(00|30)|bj92)\d{4}', code):
        raise ValueError('请输入沪深北 A 股代码，例如 600036')
    return code


def ensure_symbol(code, catalog):
    if code not in catalog:
        name = fetch_daily(code)
        catalog[code] = dict(name=name, sector='未分类')
        store('catalog.json', catalog)


def initialize(b, account, catalog):
    choices = b.get('choices')
    if b.get('confirm') != '初始化' or not isinstance(choices, list) or not choices or set(choices) - {'stocks', 'cache'}:
        raise ValueError('请选择清理范围并输入“初始化”')
    if 'stocks' in choices:
        account['stocks'] = {}
    if 'cache' in choices and scan_state.get('status')=='扫描中':
        raise ValueError('请先停止市场扫描再清理缓存')
    store('account.json', account)
    if 'cache' in choices:
        keep = set(account['stocks']) | {s for s,v in catalog.items() if v['sector']=='指数'}
        store('catalog.json', {s:v for s,v in catalog.items() if s in keep})
        store('funds.json', {s:v for s,v in read('funds.json').items() if s in keep})
        for cache in (DATA/'daily-cache').glob('*.json'):
            cache.unlink(missing_ok=True)
        for path in DATA.glob('*.csv'):
            if path.stem not in keep and re.fullmatch(r'(sh|sz|bj)\d{6}', path.stem):
                path.unlink(missing_ok=True)
    return {'ok': True}


def update(path, b):
    acct=read('account.json'); cat=read('catalog.json')
    if path=='/api/initialize':
        return initialize(b, acct, cat)
    if path=='/api/watch':
        symbol=stock_code(b['symbol'])
        if symbol not in acct['stocks']:
            if symbol not in cat:
                ensure_symbol(symbol,cat)
            acct['stocks'][symbol]=dict(qty=0,cost=0,rule='')
    elif path=='/api/account':
        capital=number(b['capital'],1,1e12)
        s=b.get('symbol','')
        if s:
            if not re.fullmatch(r'(sh(60|68)|sz(00|30)|bj92)\d{4}',s):raise ValueError('请输入沪深北 A 股代码，如 sh600036')
            qty=number(b['qty'],0,1e9,True); cost=number(b['cost'],0,1e7)
            rule=b.get('rule','')
            if rule and rule not in acct['rules']:raise ValueError('策略不存在')
            if s not in cat:
                ensure_symbol(s, cat)
            if b.get('remove'):
                if qty or acct['stocks'].get(s,{}).get('qty'):raise ValueError('请先将实际持仓更新为零')
                acct['stocks'].pop(s,None)
            else:acct['stocks'][s]=dict(qty=qty,cost=cost,rule=rule)
        acct['capital']=capital
    elif path=='/api/batch-rule':
        symbols=b.get('symbols')
        rule=b.get('rule')
        if not isinstance(symbols,list) or not symbols or any(not isinstance(s,str) or s not in acct['stocks'] for s in symbols):
            raise ValueError('股票列表已变动，请刷新后重试')
        if not isinstance(rule,str) or (rule and rule not in acct['rules']):
            raise ValueError('策略不存在')
        for s in symbols:
            acct['stocks'][s]['rule']=rule
    elif path=='/api/rule':
        name=str(b['name']).strip()
        if not name or len(name)>32:raise ValueError('策略名称限 1 至 32 字')
        if b.get('kind')=='combo':
            rule=normalize(b,number)
        else:
            rule=dict(fast=number(b['fast'],2,100,True),slow=number(b['slow'],3,200,True),weight=number(b['weight'],1,100),stop=number(b['stop'],1,80))
            if rule['fast']>=rule['slow']:raise ValueError('短均线必须短于长均线')
        if name in acct['rules'] and rule!=acct['rules'][name] and any(p['rule']==name for p in acct['stocks'].values()):raise ValueError('这套策略已绑定持仓，请另存为新名称')
        acct['rules'][name]=rule
    else:raise ValueError('未知操作')
    store('account.json',acct)
    return {'ok':True}


def analyze(b):
    if b.get('page') not in ('screen','settings'):
        d=dashboard(); sym=b.get('symbol'); item=next((x for x in d['items'] if x['symbol']==sym),None)
    page=b.get('page','stocks'); question=str(b['question'])[:1500].strip()
    if not question:raise ValueError('请输入问题')
    if page=='settings':
        summary='设置页可管理策略、配置模型和初始化数据。'
        context={
            '页面':'设置',
            '模型配置':'选择接口预设，填写基础地址、模型 ID 和密钥。本机接口支持 HTTP，也可免密钥。测试连接只发送测试文本，保存后启用新配置。',
            '策略管理':'可查看规则、新建组合策略或使用组合策略作为模板另存。回测和信号由本机规则计算。',
            '数据初始化':'可分别清空持仓、自选和绑定，或清理闲置行情、财报及全市场回测缓存。保留总资产、策略、模型配置和基准指数。',
            '提示':'无法查看用户配置或代替用户执行操作。不要索取密钥。'}
    elif page=='screen':
        mode='entries' if b.get('mode')=='entries' else 'leaders'
        title='最新收盘新增入场' if mode=='entries' else '历史收益'
        fields=('rule','days','minCount','maxDD','excludeST')
        filters={k:b.get('filters',{}).get(k) for k in fields}
        with scan_lock:
            snapshot=dict(scan_state)
        params={k:snapshot.get(k) for k in fields} if snapshot else filters
        context=dict(周期单位='y 为自然年，m 为自然月，数字为交易日',榜单=title,页面筛选=filters,策略规则=read('account.json')['rules'].get(params['rule']),
                     扫描={k:snapshot[k] for k in (*fields,'status','begin','end','effectiveDays','valid','total','done','failed','short') if k in snapshot},
                     榜单数据=snapshot.get(mode,[])[:10],
                     说明='收益、最大回撤和胜率单位为百分比。新增入场表示前一日未满足而本次收盘满足入场条件。未完成时仅有部分排名。页面筛选如有变化，以扫描参数为准。')
        summary=f"{title} · {params['rule']} · {params['days']} · {snapshot.get('status','尚未扫描')}，当前榜单 {len(context['榜单数据'])} 只。"
    elif page=='market':
        m=read('overview.json') if (DATA/'overview.json').exists() else {}
        context={k:v for k,v in m.items() if k not in ('stocks','boards')}
        boards=m.get('boards',[])
        context.update(leaders=boards[:5],laggards=boards[-5:])
        summary=f"采集于 {m['at']}，上涨 {m['up']} 家，下跌 {m['down']} 家。" if m else '暂无全市场数据。'
        context['hs300Week']=d['indices'][0]['week']
        summary+=(f" 沪深300截至 {d['indices'][0]['date']} 近五日涨跌 {context['hs300Week']}%。"
                  if context['hs300Week'] is not None else ' 请先更新指数行情。')
    elif page=='strategy':
        context={'rules':d['account']['rules'],'result':b.get('result')}
        summary='回测以收盘数据判断目标仓位，次日开盘模拟调整。胜率只统计已经完全平仓的交易周期。'
    elif item:
        context={k:v for k,v in item.items() if k!='history'}
        summary=f"{item['name']}截至 {item['date']} 收于 {item['price']} 元，持仓 {item['qty']} 股。"
        summary+=f"已绑定{item['rule']}，规则动作是{item['action']}，建议变动 {item['n']} 股。" if item['rule'] else '尚未绑定策略，可先在单股复盘页回测，再为这只股票设置规则。'
    else:context={};summary='请先添加股票。'
    cfg=models.current()
    if not cfg['enabled']:
        return dict(mode='本地数据摘要',answer=summary)
    answer=models.chat(cfg,[{'role':'system','content':'仅解释已有数据与规则，缺乏证据时说明。'},
                            {'role':'user','content':json.dumps(context,ensure_ascii=False)+'\n'+question}])
    return dict(mode='模型解读',answer=answer)



scan_lock = threading.Lock()
scan_state = {}
stop_scan = threading.Event()


def snapshot(force=False):
    path = DATA/'overview.json'
    if force or not path.exists():
        overview = market_snapshot(query)
        with lock:
            store('overview.json',overview)
    else:
        overview = read('overview.json')
    return overview


PERIODS={'6m':6,'1y':12,'2y':24,'3y':36,'5y':60,'10y':120}

def period_value(value):
    if isinstance(value,str) and value in PERIODS:
        return value
    try:
        return number(value,60,640,True)
    except (ValueError,TypeError):
        raise ValueError('请选择支持的回测周期，最长为近10年') from None


def cutoff_date(end,period):
    from calendar import monthrange
    date=datetime.strptime(end,'%Y-%m-%d')
    year,month=divmod(date.year*12+date.month-1-PERIODS[period],12)
    return date.replace(year=year,month=month+1,day=min(date.day,monthrange(year,month+1)[1])).date().isoformat()


def join_history(page,history):
    # Reuse a rolling cache only if at least three consecutive overlapping
    # bars still use exactly the same price and volume basis.
    overlap=[r for r in page if r['date']>=history[0]['date']]
    if len(overlap)<3 or len(overlap)>len(history):
        return None
    for old,new in zip(overlap,history):
        if old['date']!=new['date'] or any(abs(old[k]-new[k])>0.0001 for k in ('open','close','high','low','volume')):
            return None
    return page[:-len(overlap)]+history


def prior_page(symbol,history):
    end=history[2]['date']
    if symbol.startswith('bj'):
        raw=[row for row in sina_adjusted(symbol,3000) if row[0]<=end]
    else:
        block=query('https://web.ifzq.gtimg.cn/appstock/app/fqkline/get?param='+symbol+',day,,'+end+',640,qfq')['data'][symbol]
        raw=block.get('qfqday') or block['day']
    page=[]
    for row in raw:
        date=row[0]
        datetime.fromisoformat(date)
        if page and date<=page[-1]['date']:
            raise ValueError('历史日线日期重复或逆序')
        values=list(map(float,row[1:6]))
        if len(values)!=5 or not all(map(math.isfinite,values)) or min(values[:4])<=0 or values[4]<0:
            # Cash-dividend adjustments can make early prices non-positive.
            # Only use the uninterrupted positive suffix. Never bridge the gap.
            page.clear()
            continue
        page.append(dict(date=date,**dict(zip(('open','close','high','low','volume'),values))))
    return page


def with_prior_bars(symbol,history,required,cutoff=None,cancel=None,_refresh=True):
    """Fetch older pages only. With a cutoff, required counts pre-period bars."""
    def sufficient(rows):
        if cutoff is None:
            return len(rows)>=required
        return len(rows)>=max(1,required) and rows[max(1,required)-1]['date']<=cutoff
    if sufficient(history) or len(history)<3:
        return history
    cache=DATA/'daily-cache'/(symbol+'-prior.json')
    original=history
    if cache.exists():
        try:
            history=join_history(json.loads(cache.read_bytes()),history) or history
        except (OSError,ValueError,TypeError,KeyError,IndexError):
            pass
    cached_length=len(history)
    for _ in range(6):
        if sufficient(history) or (cancel and cancel.is_set()):
            break
        try:
            try:
                page=prior_page(symbol,history)
            except OSError:
                if cancel and cancel.is_set():
                    break
                page=prior_page(symbol,history)
            joined=join_history(page,history)
            if joined is None and _refresh and not (cancel and cancel.is_set()):
                # Imported bars may use unadjusted prices or shares rather than
                # the provider's volume units. Replace the research series as a
                # whole; never splice different bases or overwrite saved CSVs.
                recent,_=download_daily(symbol)
                recent=[r for r in recent if r['date']<=original[-1]['date']]
                if (len(recent)>=3 and recent[-1]['date']==original[-1]['date']
                        and recent[0]['date']<=original[0]['date']):
                    return with_prior_bars(symbol,recent,required,cutoff,cancel,_refresh=False)
            if not joined or len(joined)<=len(history):
                break
            history=joined
            if len(page)<640 or symbol.startswith('bj'):
                break
        except (OSError,ValueError,KeyError,IndexError,TypeError):
            break
    if len(history)>cached_length:
        with lock:
            cache.parent.mkdir(exist_ok=True)
            # Retain overlap for incremental updates as the recent window rolls.
            save(cache,json.dumps(history[:len(history)-len(original)+min(260,len(original))],separators=(',',':')))
    return history


def period_history(symbol,rows,period,warmup=0,partial=False):
    if not rows:
        raise ValueError('暂无历史行情，请先更新数据')
    if isinstance(period,int):
        return with_prior_bars(symbol,rows,period+warmup),period,False
    cutoff=cutoff_date(rows[-1]['date'],period)
    history=with_prior_bars(symbol,rows,warmup,cutoff)
    count=sum(r['date']>cutoff for r in history)
    short=count==len(history)
    if short and not partial:
        raise ValueError(f'历史日线不足或补取失败，当前仅覆盖 {history[0]["date"]} 至 {history[-1]["date"]}，请缩短周期或重试')
    return history,count,short


def chart_history(b):
    symbol=b['symbol']
    period=period_value(b['days'])
    if symbol in INDEX_CODES:
        rows=read('indices.json').get(symbol) if (DATA/'indices.json').exists() else None
        if symbol in ('sh000300','sh000001'):
            local=bars(symbol)
            if local and (not rows or local[-1]['date']>=rows[-1]['date']):
                rows=local
        if not rows:
            rows=download_daily(symbol)[0]
        rule=None
    else:
        symbol=stock_code(symbol)
        account=read('account.json')
        if symbol not in account['stocks']:
            raise ValueError('请先添加股票')
        rule=account['rules'].get(account['stocks'][symbol]['rule'])
        rows=bars(symbol)
    history,count,short=period_history(symbol,rows,period,max(60,lookback(rule) if rule else 0),True)
    count=min(count,len(history))
    trades=[]
    if rule:
        lot=200 if symbol.startswith('sh688') else 100
        trades=replay(history,rule,account['capital'],lot)['trades']
    return dict(history=history,days=count,short=short,trades=trades,begin=history[-count]['date'],end=history[-1]['date'])


def formal_replay(history,days,rule,capital,lot):
    needed=lookback(rule)
    if len(history)<days+needed:
        raise ValueError(f'需 {days} 日正式区间及 {needed} 日预热，现有 {len(history)} 日')
    rows=history[-days:]
    report=replay(rows,rule,capital,lot,warmup=history[:-days])
    cut=days*7//10
    tail=replay(rows[cut:],rule,capital,lot,warmup=history[:cut-days])
    report.update(holdout=tail['total'],holdoutDays=tail['days'],holdoutBegin=tail['begin'])
    return report


def scan_item(symbol, name, history, days, rule, capital):
    item=dict(symbol=symbol,name=name,days=days,date=history[-1]['date'],begin=history[-days]['date'] if len(history)>=days else None)
    lot = 200 if symbol.startswith('sh688') else 100
    try:
        full=formal_replay(history,days,rule,capital,lot)
    except ValueError as exc:
        return dict(item,days=0,reason=str(exc))
    sig = signal(history,rule)
    if 'stage' in sig:
        label = {'entry':'触发入场条件','reduce':'触发减仓条件','exit':'触发清仓条件','hold':'维持股数'}[sig['stage']]
    else:
        label = f"目标仓位 {sig['fraction']*100:g}%"
    previous=signal(history[:-1],rule) if len(history)>lookback(rule) else None
    def entering(value):
        return value['stage']=='entry' if 'stage' in value else value['fraction']>0
    return dict(item,newEntry=bool(previous and entering(sig) and not entering(previous)),signalLabel=label,total=full['total'],drawdown=full['drawdown'],count=full['count'],
                holdout=full['holdout'],warmup=full['warmup'],end=full['end'],win=full['win'],trades=len(full['trades']),
                entry=sig['stage']=='entry' if 'stage' in sig else sig['fraction']>0)


def market_history(symbol, end):
    path = DATA/'daily-cache'/(symbol+'.json')
    if path.exists():
        rows = json.loads(path.read_bytes())
        if rows and rows[-1]['date']==end:
            return rows
    rows,_ = download_daily(symbol)
    if rows[-1]['date']!=end:
        raise ValueError('行情日期不一致')
    path.parent.mkdir(exist_ok=True)
    with lock:
        save(path,json.dumps(rows))
    return rows


def market_worker(rule,capital,days):
    try:
        path=DATA/'overview.json'
        stale=not path.exists() or datetime.now().timestamp()-path.stat().st_mtime>86400
        universe = snapshot(stale)['stocks']
        try:
            index,_ = download_daily('sh000300')
        except (OSError,ValueError,TypeError,KeyError,IndexError):
            index=bars('sh000300')
            with scan_lock:
                scan_state['cachedIndex']=True
        end = index[-1]['date']
        index,days,_=period_history('sh000300',index,days)
        calendar=[r['date'] for r in index[-days:]]
        if len(calendar)<days:
            raise ValueError('基准日线不足')
        start=calendar[0]
        warmup=lookback(rule)
        with scan_lock:
            scan_state.update(total=len(universe),end=end,begin=start,warmup=warmup,effectiveDays=days)
        def evaluate_stock(pair):
            symbol,name=pair
            if stop_scan.is_set():
                return
            try:
                history = market_history(symbol,end)
                history=with_prior_bars(symbol,history,days+warmup,cancel=stop_scan)
                if stop_scan.is_set():
                    return None
                if [r['date'] for r in history[-days:]]!=calendar:
                    return 'short'
                item = scan_item(symbol,name,history,days,rule,capital)
                return 'short' if 'reason' in item else item
            except (OSError, ValueError, IndexError, TypeError, KeyError, ArithmeticError):
                return 'failed'
        with ThreadPoolExecutor(max_workers=5) as pool:
            for item in pool.map(evaluate_stock,universe.items()):
                if item is None:
                    continue
                with scan_lock:
                    scan_state['done']+=1
                    if isinstance(item,str):
                        scan_state[item]+=1
                    else:
                        scan_state['valid']+=1
                        if (scan_state.get('excludeST') and 'ST' in item['name'].upper()
                            or item['count']<scan_state.get('minCount',0)
                            or item['drawdown']>scan_state.get('maxDD',100)):
                            continue
                        if item.get('newEntry'):
                            scan_state['entries']=sorted(scan_state.get('entries',[])+[item],key=lambda x:(-x['total'],x['drawdown']))[:10]
                        if item['trades']:
                            leaders=scan_state['leaders']+[item]
                            scan_state['leaders']=sorted(leaders,key=lambda x:(-x['total'],x['drawdown']))[:10]
        with scan_lock:
            scan_state['status']='已停止' if stop_scan.is_set() else '已完成'
    except Exception:
        with scan_lock:
            scan_state['status']='市场名单或基准日线获取失败，请更新大盘后重试'


def market_scan(path,b):
    with scan_lock:
        if path=='/api/screen/start':
            if scan_state.get('status')=='扫描中':
                raise ValueError('已有扫描正在运行')
            account=read('account.json')
            rule=account['rules'][b['rule']]
            days=period_value(b['days'])
            minimum=number(b.get('minCount',0),0,3000,True)
            maximum=number(b.get('maxDD',100),0,100)
            stop_scan.clear()
            scan_state.clear()
            scan_state.update(status='扫描中',rule=b['rule'],days=days,done=0,total=0,valid=0,
                              failed=0,short=0,leaders=[],entries=[],minCount=minimum,maxDD=maximum,excludeST=bool(b.get("excludeST")))
            threading.Thread(target=market_worker,args=(rule,account['capital'],days),daemon=True).start()
        elif path=='/api/screen/stop':
            stop_scan.set()
        return dict(scan_state)


def scan_strategy(b):
    with lock:
        account = read('account.json')
        stocks = account['stocks']
        catalog = read('catalog.json')
        period=period_value(b.get('days','2y'))
        source = b.get('source','全部')
        if source not in ('全部','持仓','自选'):
            raise ValueError('未知名单')
        symbols = b.get('symbols')
        if symbols is None:
            symbols = [s for s,p in stocks.items() if source=='全部' or (p['qty']>0)==(source=='持仓')]
        if not isinstance(symbols,list) or any(not isinstance(s,str) or s not in stocks for s in symbols):
            raise ValueError('股票列表已变化，请刷新后再试')
    index,days,_=period_history('sh000300',bars('sh000300'),period)
    calendar=[r['date'] for r in index[-days:]]
    def evaluate(symbol):
        name=catalog[symbol]['name']
        binding=b.get('rule',stocks[symbol]['rule'])
        rule=account['rules'].get(binding)
        item=dict(symbol=symbol,name=name,rule=binding)
        if not rule:
            return dict(item,reason='未绑定策略，已跳过')
        history=with_prior_bars(symbol,bars(symbol),days+lookback(rule))
        if len(calendar)<days or [r['date'] for r in history[-days:]]!=calendar:
            return dict(item,reason='区间数据不足或交易日不齐，可用起点 '+history[0]['date'])
        return dict(scan_item(symbol,name,history,days,rule,account['capital']),rule=binding)
    with ThreadPoolExecutor(max_workers=4) as pool:
        return sorted(pool.map(evaluate,dict.fromkeys(symbols)),key=lambda item:-item.get('total',-math.inf))


def dispatch(path, b):
    if path in ('/api/refresh','/api/initialize','/api/test','/api/compare','/api/account','/api/watch'):
        with maintenance:return dispatch_request(path,b)
    return dispatch_request(path,b)


INDEX_CODES=('sh000001','sz399001','sz399006','sh000300','sh000905','sh000852')

def index_histories(refresh):
    path=DATA/'indices.json'
    cache=read(path.name) if path.exists() else {}
    for symbol in ('sh000001','sh000300'):
        local=bars(symbol)
        if local and (not cache.get(symbol) or local[-1]['date']>=cache[symbol][-1]['date']):
            cache[symbol]=local
    def fetch(symbol):
        try:
            return symbol, download_daily(symbol)[0]
        except (OSError,ValueError,TypeError,KeyError,IndexError):
            return symbol,None
    stale=not path.exists() or datetime.now().timestamp()-path.stat().st_mtime>3600
    pending=[s for s in INDEX_CODES if refresh or stale or s not in cache]
    if pending:
        with ThreadPoolExecutor(max_workers=4) as pool:
            for symbol,rows in pool.map(fetch,pending):
                if rows and (symbol not in cache or rows[-1]['date']>=cache[symbol][-1]['date']):
                    cache[symbol]=rows
        with lock:store(path.name,cache)
    return cache


def dispatch_request(path, b):
    if path=='/api/history':return chart_history(b)
    if path=='/api/indices':return index_histories(b.get('refresh',False))
    if path=='/api/overview':
        data=dict(snapshot(b.get('refresh',False)))
        data['coverage']=len(data.pop('stocks'))
        return data
    if path in ('/api/screen/start','/api/screen/status','/api/screen/stop'):
        return market_scan(path,b)
    if path=='/api/scan':return scan_strategy(b)
    if path=='/api/preview':return preview(b['symbol'])
    if path=='/api/settings':
        return models.public(models.current())
    if path=='/api/settings/clear':
        with lock:return models.persist(dict(enabled=False,base='https://api.openai.com/v1',model='gpt-4o-mini',key=''))
    if path=='/api/settings/save':
        with lock:return models.persist(models.candidate(b))
    if path=='/api/settings/check':
        models.chat(models.candidate(b),[{'role':'user','content':'请回复 OK。'}])
        return {'message':'连接成功，模型已返回文本。'}
    if path=='/api/refresh':
        symbols=list(read('catalog.json'))
        with ThreadPoolExecutor(max_workers=8) as pool:ok=sum(pool.map(refresh_one,symbols))
        with ThreadPoolExecutor(max_workers=6) as pool:financial=sum(pool.map(refresh_fund,read('account.json')['stocks']))
        try:
            market=breadth(query)
            with lock:store('market.json',market)
            coverage='已更新'
        except (OSError,ValueError,KeyError,TypeError):coverage='沿用快照'
        result={'message':f'日线更新 {ok}/{len(symbols)} 只，财报更新 {financial} 只，市场宽度{coverage}。'}
    elif path=='/api/ask':result=analyze(b)
    elif path in ('/api/test','/api/compare'):
        s=stock_code(b['symbol'])
        with lock:
            a=read('account.json');cat=read('catalog.json')
            cached=DATA/'daily-cache'/(s+'.json')
            use_scan=b.get('screen') and cached.exists()
            if s not in cat and not use_scan:
                ensure_symbol(s,cat)
        rows=json.loads(cached.read_bytes()) if use_scan else bars(s)
        period=period_value(b['days'])
        rules=a['rules'] if path=='/api/compare' else {b['rule']:a['rules'][b['rule']]}
        history,days,_=period_history(s,rows,period,max(map(lookback,rules.values())))
        if len(history)<days:
            raise ValueError(f'需要 {days} 个正式交易日，当前仅有 {len(rows)} 日，请缩短区间或更新行情')
        rows=history[-days:]
        benchmark=with_prior_bars('sh000300',bars('sh000300'),1,rows[0]['date'])
        idx={r['date']:r for r in benchmark}
        lot=200 if s.startswith('sh688') else 100
        def evaluate_rule(rule):
            report=formal_replay(history,days,rule,a['capital'],lot)
            report['benchmark']=round((idx[report['end']]['close']/idx[report['begin']]['open']-1)*100,2) if all(k in idx for k in (report['begin'],report['end'])) else None
            return report
        if path=='/api/test':
            result=dict(evaluate_rule(a['rules'][b['rule']]),bars=rows)
        else:
            reports=[]
            for name,rule in a['rules'].items():
                try:
                    reports.append(dict(rule=name,**evaluate_rule(rule)))
                except ValueError as exc:
                    reports.append(dict(rule=name,reason=str(exc)))
            reports.sort(key=lambda r:(not r.get('trades'),-r.get('total',-math.inf),r.get('drawdown',0)))
            result=dict(bars=rows,reports=reports,indicatorSeed=history[:-days][-210:])
    else:
        with lock:result=update(path,b)
    return result


class Handler(SimpleHTTPRequestHandler):
    def __init__(self,*args,**kwargs):super().__init__(*args,directory=str(ROOT/'static'),**kwargs)
    def reply(self,obj,status=200):
        raw=json.dumps(obj,ensure_ascii=False,allow_nan=False).encode()
        self.send_response(status);self.send_header('Content-Type','application/json; charset=utf-8');self.send_header('Content-Length',str(len(raw)));self.end_headers();self.wfile.write(raw)
    def end_headers(self):
        self.send_header('Cache-Control','no-store')
        super().end_headers()
    def do_GET(self):
        if self.path=='/api/version':
            return self.reply({'service':'stock-lab','revision':os.getenv('STOCKLAB_REVISION','development')})
        if self.path=='/api/dashboard':
            with lock:self.reply(dashboard())
        else:super().do_GET()
    def do_POST(self):
        host=self.headers.get('Host','')
        if host.split(':')[0] not in ('localhost','127.0.0.1') or self.headers.get('Origin','http://'+host)!='http://'+host or self.headers.get_content_type()!='application/json':
            return self.reply({'error':'只接受本机页面请求'},403)
        try:
            length=int(self.headers['Content-Length'])
            if not 0<length<65536:raise ValueError('请求长度超限')
            b=json.loads(self.rfile.read(length))
            result=dispatch(self.path,b)
            self.reply(result)
        except Exception as exc:
            self.reply({'error':str(exc) if isinstance(exc,(ValueError,KeyError)) else '操作未完成，请检查数据源或连接后重试。'},400)


def start(port, open_browser=False):
    ports = range(port, min(port + 14, 65536)) if open_browser else [port]
    for candidate in ports:
        try:
            service = ThreadingHTTPServer(('127.0.0.1', candidate), Handler)
            break
        except OSError as exc:
            if exc.errno == errno.EADDRINUSE and open_browser:
                continue
            if exc.errno in (errno.EACCES, errno.EPERM):
                if open_browser and sys.platform == 'darwin':
                    print('系统拒绝监听本地端口，正在启动免端口桌面窗口。', flush=True)
                    os.execl(str(ROOT/'desktop-window'), 'desktop-window', sys.executable, str(ROOT))
                raise SystemExit(f'无法监听本机端口 {candidate}，当前运行环境拒绝了端口权限。') from None
            raise
    else:
        raise SystemExit(f'本机端口 {ports[0]} 至 {ports[-1]} 均已占用。')
    with service:
        url = f'http://127.0.0.1:{service.server_port}'
        print(f'砚台研究台已启动：{url}，关闭终端或按 Ctrl+C 停止。', flush=True)
        if open_browser:
            import webbrowser
            threading.Thread(target=webbrowser.open, args=(url,), daemon=True).start()
        try:
            service.serve_forever()
        except KeyboardInterrupt:
            pass


if __name__ == '__main__':
    parser = argparse.ArgumentParser()
    parser.add_argument('--port', type=int, default=8769)
    parser.add_argument('--open', action='store_true')
    args = parser.parse_args()
    if 'STOCKLAB_SCAN' in os.environ:
        scan_state.update(json.loads(os.environ.pop('STOCKLAB_SCAN')))
    start(args.port, args.open)
