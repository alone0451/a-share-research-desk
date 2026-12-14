import argparse
import hashlib
import csv
import errno
import io
import json
import math
import os
import re
import sys
import threading
from concurrent.futures import ThreadPoolExecutor, as_completed
import time
from datetime import datetime
from http.server import SimpleHTTPRequestHandler, ThreadingHTTPServer
from urllib.request import Request, urlopen
from zoneinfo import ZoneInfo

from combinations import normalize, lookback
from strategy_ai import RESEARCH_SYSTEM, parse_draft, draft_messages, validate_rule, rule_evidence
import model_settings as models
import engine
from batch_backtest import BatchJobs
from feeds import breadth, latest_fund, market_snapshot
from fundamentals import SCHEMA as FINANCIAL_SCHEMA, financial_history, financial_view
from live_quotes import quote_stale, session, download_live, download_quotes, download_fallback
from market_insight import evidence as market_evidence, news_items, SYSTEM as MARKET_INSIGHT_SYSTEM
from engine import DATA, ROOT, bars, dashboard, read, replay, signal, order

lock = threading.RLock()
maintenance = threading.RLock()
financial_locks = {}
financial_failures = {}
live_cache = {}
live_lock = threading.Lock()
live_symbol_locks = {}
insight_lock = threading.Lock()
insight_cache = {}
quote_cache = {}
quote_lock = threading.Lock()
batch_jobs = BatchJobs()


def list_quotes(symbols, market=False):
    if not isinstance(symbols,list) or len(symbols)>100:
        raise ValueError('每次最多更新100只股票')
    symbols=list(dict.fromkeys(s if market and s in INDEX_CODES else stock_code(s) for s in symbols))
    allowed=INDEX_CODES if market else read('account.json')['stocks']
    if any(s not in allowed for s in symbols):
        raise ValueError('仅更新自选和持仓中的股票')
    with quote_lock:
        now=datetime.now().timestamp()
        missing=[s for s in symbols if s not in quote_cache or now-quote_cache[s][0]>=8]
        failed=False
        if missing:
            try:
                for item in download_quotes(missing):
                    previous=quote_cache.get(item['symbol'])
                    if not previous or item['at']>=previous[1]['at']:
                        quote_cache[item['symbol']]=(now,item)
            except (OSError,ValueError,TypeError):
                failed=True
        quotes=[dict(quote_cache[s][1],stale=now-quote_cache[s][0]>=8) for s in symbols if s in quote_cache]
    clock=datetime.now(ZoneInfo('Asia/Shanghai'))
    for q in quotes:
        stamp=datetime.fromisoformat(q['at'])
        q['stale']=q['stale'] or quote_stale(stamp,clock)
        q['confirmed']=not q['stale'] and stamp.hour>=15
        if q['stale']:q['fetch_message']='报价未更新或时间过早，暂用缓存。'
    if market:
        return dict(quotes=quotes,failed=failed or len(quotes)<len(symbols))
    account=read('account.json')
    def enrich(q):
        rule=account['rules'].get(account['stocks'].get(q['symbol'],{}).get('rule'))
        if not rule:
            return dict(q,current_action=dict(action='待绑定',n=None,temporary=False))
        try:
            live=live_quote(q['symbol'])
            return {k:live.get(k) for k in ('symbol','price','pct','at','stale','confirmed','current_action','fetch_message')}
        except (OSError,ValueError,TypeError,KeyError):
            return dict(q,current_action=None,action_failed=True,fetch_message='报价可用，策略行情获取失败。' if not q['stale'] else '报价过期，动作已暂停。')
    with ThreadPoolExecutor(max_workers=3) as pool:
        quotes=list(pool.map(enrich,quotes))
    return dict(quotes=quotes,failed=failed or len(quotes)<len(symbols))


def research_market_snapshot():
    cached=snapshot()
    try:
        at=datetime.fromisoformat(cached.get('at',''))
        if at.tzinfo is None:at=at.replace(tzinfo=ZoneInfo('Asia/Shanghai'))
        age=(datetime.now(ZoneInfo('Asia/Shanghai'))-at).total_seconds()
    except (ValueError,TypeError):age=1e9
    if -60<=age<=60:return cached,[]
    try:return snapshot(True),[]
    except (OSError,ValueError,TypeError,KeyError,IndexError):return cached,['市场快照刷新失败，沿用原采集时点数据。']


def market_insight(use_model=True):
    with insight_lock:
        m,refresh_warnings=research_market_snapshot()
        cfg=models.current()
        # Config hash invalidates cached interpretations after model changes;
        # neither credentials nor their hashes are returned to the client.
        import hashlib
        fingerprint=hashlib.sha256(json.dumps(cfg,sort_keys=True).encode()).hexdigest()
        key=(json.dumps(m,sort_keys=True),fingerprint,bool(use_model))
        cached=insight_cache.get('last')
        if cached and cached[0]==key and datetime.now().timestamp()-cached[1]<300:
            return dict(cached[2],cached=True)
        warnings=list(refresh_warnings)
        try:
            news=news_items(query)
        except (OSError,ValueError,TypeError,KeyError):
            news=[]
            warnings.append('近期消息获取失败，不能核实消息驱动因素。')
        reference=None
        try:
            block=query('https://web.ifzq.gtimg.cn/appstock/app/fqkline/get?param=sh000300,day,,,640,qfq')['data']['sh000300']
            reference=block.get('qt',{}).get('sh000300',[None]*31)[30]
        except (OSError,ValueError,TypeError,KeyError,IndexError):
            warnings.append('未取得基准报价时间，消息与交易时点关系未核实。')
        indices=[]
        saved=read('indices.json') if (DATA/'indices.json').exists() else {}
        for code in INDEX_CODES:
            rows=saved.get(code) or (bars(code) if code in ('sh000001','sh000300') else [])
            if len(rows)>1:
                indices.append(dict(symbol=code,date=rows[-1]['date'],day=round((rows[-1]['close']/rows[-2]['close']-1)*100,2)))
        live_indices=[]
        try:
            live_indices=download_quotes(list(INDEX_CODES))
            ref=next((q for q in live_indices if q['symbol']=='sh000300'),None)
            if ref:reference=datetime.fromisoformat(ref['at']).strftime('%Y%m%d%H%M%S')
        except (OSError,ValueError,TypeError,KeyError):warnings.append('指数实时报价未更新，以各自日期为准。')
        context,local=market_evidence(m,indices,news,reference)
        context['live_indices']=live_indices
        for i,item in enumerate(context['news'],1):item['id']=i
        result=dict(mode='本地证据梳理',snapshot_at=m.get('at'),reference_at=context['reference_at'],
                    generated_at=datetime.now(ZoneInfo('Asia/Shanghai')).isoformat(timespec='seconds'),
                    local=local,news=context['news'],warnings=warnings,time_note=context['time_note'],answer='',cached=False)
        if use_model and cfg['enabled']:
            try:
                result['answer']=models.chat(cfg,[dict(role='system',content=MARKET_INSIGHT_SYSTEM),dict(role='user',content=json.dumps(context,ensure_ascii=False))])
                result['mode']='大模型深入解读'
            except ValueError:
                result['warnings'].append('大模型调用失败，当前仅展示本地证据梳理，可稍后重试。')
        elif use_model:
            result['warnings'].append('尚未配置大模型，当前是本地证据梳理，不是LLM深入解读。')
        if result['answer'] or not use_model or not cfg['enabled']:
            insight_cache['last']=(key,datetime.now().timestamp(),result)
        return result


def ensure_account_cash():
    with lock:
        acct=read('account.json')
        if 'cash' not in acct:
            acct['cash']=acct['capital']-sum(engine.confirmed_bars(s)[-1]['close']*p['qty'] for s,p in acct['stocks'].items() if p['qty'])
            store('account.json',acct)


def quote_error(exc):
    from urllib.error import HTTPError, URLError
    if isinstance(exc,HTTPError):return '接口返回 HTTP '+str(exc.code)
    if isinstance(exc,URLError):return '网络连接失败或超时'
    if isinstance(exc,ValueError):return str(exc)[:220]
    return '行情响应格式异常'


def live_quote(symbol):
    symbol=symbol if symbol in INDEX_CODES else stock_code(symbol)
    with live_lock:
        mutex=live_symbol_locks.setdefault(symbol,threading.Lock())
    with mutex:
        now=datetime.now().timestamp()
        cached=live_cache.get(symbol)
        clock=datetime.now(ZoneInfo('Asia/Shanghai'))
        if cached and now-cached[0]<8 and session(datetime.fromtimestamp(cached[0],clock.tzinfo))==session(clock):
            result=dict(cached[1])
            if quote_stale(datetime.fromisoformat(result['at']),clock):
                result.update(stale=True,confirmed=False)
        else:
            try:
                try:
                    result=download_live(symbol,query)
                except (OSError,ValueError,TypeError,KeyError,IndexError) as primary:
                    try:
                        if symbol in INDEX_CODES:
                            raw=query('https://quotes.sina.cn/cn/api/json_v2.php/CN_MarketDataService.getKLineData?symbol='+symbol+'&scale=240&ma=no&datalen=640')
                            rows=[[r['day'],*[r[k] for k in ('open','close','high','low','volume')]] for r in raw]
                        else:
                            rows=sina_adjusted(symbol)
                        result=download_fallback(symbol,rows,query)
                    except (OSError,ValueError,TypeError,KeyError,IndexError) as fallback:
                        raise ValueError('主行情源：'+quote_error(primary)+'；备用行情源：'+quote_error(fallback)) from None
                if cached and result['at']<cached[1]['at']:
                    raise ValueError('行情时间回退')
                if len(live_cache)>=64:
                    live_cache.pop(next(iter(live_cache)))
                live_cache[symbol]=(now,result)
            except (OSError,ValueError,TypeError,KeyError,IndexError) as exc:
                reason=quote_error(exc)
                if not cached:
                    raise ValueError('动态行情暂不可用：'+reason) from None
                result=dict(cached[1],stale=True,confirmed=False,fetch_message='更新失败：'+reason+'；当前为上次成功获取的行情。')
    account=read('account.json')
    holding=account['stocks'].get(symbol)
    rule=account['rules'].get(holding['rule']) if holding else None
    result['marker']=None
    result['signal_message']='未绑定策略，暂无 B/S 条件提示。'
    closed=result['history'] if result['confirmed'] else result['history'][:-1]
    if holding and closed and not result['stale']:
        with lock:
            existing=engine.CLOSING_HISTORIES.get(symbol) or bars(symbol)
            if closed[-1]['date']>=existing[-1]['date']:
                engine.CLOSING_HISTORIES[symbol]=closed
    state=dashboard() if holding else None
    item=next((i for i in state['items'] if i['symbol']==symbol),None) if state else None
    result['closing']={k:item[k] for k in ('symbol','action','n','sig','date','rule','qty','price','pct')} if item else None
    result['trades']=[]  # Historical simulated fills belong to the replay view.
    if symbol in INDEX_CODES:
        result['current_action']=None
        result['signal_message']='指数动态行情'
        return result
    result['current_action']=dict(action='样本不足' if rule else '待绑定',n=None,date=result['date'],temporary=not result['confirmed'])
    if rule and not result['stale']:
        if not result['confirmed'] and (result['session'] not in ('trading','lunch') or not result['is_today']):
            result['current_action']=None
            result['signal_message']='尚未取得有效收盘行情，盘中临时提示已隐藏。'
            return result
        result['signal_message']='历史日线不足，暂不生成 B/S 条件提示。'
        sig=signal(result['history'],rule,explain=True)
        if sig:
            n=order(sig,result['price'],holding['qty'],state['cash'],account['capital'],200 if symbol.startswith('sh688') else 100)
            action=engine.action_label(n,holding['qty'])
            if result['confirmed'] and item:
                n,action,sig=item['n'],item['action'],item['sig']
            prefix='收盘动作' if result['confirmed'] else '盘中预估'
            result['current_action']=dict(action=action,n=n,sig=sig,date=result['date'],at=result['at'],temporary=not result['confirmed'])
            if n:
                side='B' if n>0 else 'S'
                result['marker']=dict(date=result['date'],time=result['at'][11:19],price=result['price'],
                                      side=side,label=action+('·收盘' if result['confirmed'] else '·盘中'),temporary=not result['confirmed'])
                result['signal_message']=prefix+' · '+action+' '+str(abs(n))+' 股；非实际成交。'
            else:
                result['signal_message']=prefix+' · '+action+'，当前无需调整持仓。'
    elif result['stale']:
        result['current_action']=None
        result.setdefault('fetch_message','报价时间过早，未取得有效收盘或近期报价。')
        result['signal_message']='行情过期或更新失败，暂停生成新的 B/S 条件提示。'
    return result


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
    try:
        with urlopen(req, timeout=12) as r:return json.load(r)
    except OSError:
        if not url.startswith('https://web.ifzq.gtimg.cn/'):
            raise
        alternate=Request(url.replace('https://web.ifzq.gtimg.cn/','https://ifzq.gtimg.cn/',1),headers={'User-Agent':'Mozilla/5.0',**(headers or {})})
        with urlopen(alternate,timeout=12) as r:return json.load(r)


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
    if quote_stale(datetime.strptime(stamp,'%Y%m%d%H%M%S').replace(tzinfo=now.tzinfo),now):
        return {'message':'行情时间过早，暂停预估'}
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
        view=financial_data(symbol,True)
        if view['stale']:
            return False
        latest=view['latest']
        fund=dict(report_date=latest['date'],revenue_growth=latest['yoy'].get('revenue'),
                  profit_growth=latest['yoy'].get('profit'))
        with lock:
            all_funds=read('funds.json');all_funds[symbol]=fund;store('funds.json',all_funds)
        return True
    except (OSError,ValueError,KeyError,TypeError,IndexError):return False


def financial_data(symbol, refresh=False, cached_only=False):
    symbol=stock_code(symbol)
    with lock:
        mutex=financial_locks.setdefault(symbol,threading.Lock())
    with mutex:
        path=DATA/'financial-cache'/(symbol+'.json')
        cached=None
        try:
            saved=json.loads(path.read_bytes())
            if saved.get('schema')==FINANCIAL_SCHEMA and saved.get('symbol')==symbol and saved.get('reports'):
                financial_view(saved)
                cached=saved
                saved_at=path.stat().st_mtime
        except (OSError,ValueError,TypeError,AttributeError,KeyError,IndexError):
            cached=None
            pass
        failed=financial_failures.get(symbol)
        if cached_only:
            return dict(financial_view(cached),stale=bool(failed) or datetime.now().timestamp()-saved_at>86400,
                        fetch_message=failed or '') if cached else None
        if cached and not refresh and datetime.now().timestamp()-saved_at<86400:
            return dict(financial_view(cached),stale=bool(failed),fetch_message=failed or '')
        try:
            fresh=financial_history(symbol,query)
            if cached and fresh['reports'][-1]['date']<cached['reports'][-1]['date']:
                raise ValueError('接口报告期早于已有财报')
            with lock:
                path.parent.mkdir(exist_ok=True)
                save(path,json.dumps(fresh,ensure_ascii=False,allow_nan=False))
            financial_failures.pop(symbol,None)
            return dict(financial_view(fresh),stale=False)
        except (OSError,ValueError,TypeError,KeyError,IndexError):
            if cached:
                financial_failures[symbol]='财报更新失败，沿用上次成功获取的数据。请核对报告期和获取时间。'
                return dict(financial_view(cached),stale=True,
                            fetch_message=financial_failures[symbol])
            raise ValueError('暂未取得财报数据，请稍后点击“更新财报”重试。') from None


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
        account['cash'] = account['capital']
    if 'cache' in choices and scan_state.get('status')=='扫描中':
        raise ValueError('请先停止市场扫描再清理缓存')
    store('account.json', account)
    if 'cache' in choices:
        keep = set(account['stocks']) | {s for s,v in catalog.items() if v['sector']=='指数'}
        store('catalog.json', {s:v for s,v in catalog.items() if s in keep})
        store('funds.json', {s:v for s,v in read('funds.json').items() if s in keep})
        for cache in (DATA/'daily-cache').glob('*.json'):
            cache.unlink(missing_ok=True)
        for cache in (DATA/'financial-cache').glob('*.json'):
            if cache.stem not in keep:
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
        old_quantities={k:v['qty'] for k,v in acct['stocks'].items() if v['qty']}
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
        if capital!=acct['capital'] or 'cash' not in acct:
            acct['cash']=capital-sum(engine.confirmed_bars(k)[-1]['close']*v['qty'] for k,v in acct['stocks'].items() if v['qty'])
        elif s and qty!=old_quantities.get(s,0):
            acct['cash']-=(qty-old_quantities.get(s,0))*engine.confirmed_bars(s)[-1]['close']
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


def generate_strategy(b):
    source=str(b.get('source','')).strip()
    if not 10<=len(source)<=8000:raise ValueError('请提供10至8000字的策略描述或粘贴材料')
    cfg=models.current()
    if not cfg['enabled']:raise ValueError('请先在设置中配置大模型')
    return parse_draft(models.chat(cfg,draft_messages(source)),number)


def test_strategy_draft(b):
    rule=validate_rule(b.get('rule'),number)
    symbol=stock_code(b.get('symbol',''))
    account=read('account.json')
    if symbol not in account['stocks']:raise ValueError('请选择已添加的股票进行草稿回测')
    period=period_value(b.get('days','2y'))
    history,count,short=period_history(symbol,bars(symbol),period,lookback(rule))
    report=formal_replay(history,count,rule,account['capital'],200 if symbol.startswith('sh688') else 100)
    start=history[-count]['open'];end=history[-1]['close']
    _,warning=replay_calendar(history[-count:],period)
    return {**{k:report[k] for k in ('total','drawdown','count','win','begin','end','days','holdout')},
            'buy_hold':round((end/start-1)*100,2),'calendar_warning':warning,'benchmark_note':'本股区间首日开盘至末日收盘价格涨跌，未计交易费用','short':short}


def stock_research_context(state,item):
    rule=state['account']['rules'].get(item['rule'])
    context={k:v for k,v in item.items() if k not in ('history','trades')}
    context.update(generated_at=datetime.now(ZoneInfo('Asia/Shanghai')).isoformat(timespec='seconds'),
                   bound_rule=rule,position_rule_meaning='weight为入场后目标仓位；reduced为减仓后仓位上限，均非买卖比例。n为增减股数，qty+n为计划调整后股数；不会自动成交。',closing_action={k:item[k] for k in ('date','price','sig','action','n')},warnings=[])
    try:
        live=live_quote(item['symbol'])
        context['live']={k:live.get(k) for k in ('at','price','pct','source','stale','confirmed','session','current_action','fetch_message')}
        if live.get('current_action'):
            action=live['current_action']
            context['live_preview_plan']=dict(change_shares=action.get('n'),shares_after=item['qty']+action['n'] if action.get('n') is not None else None,
                                              target_weight_percent=action.get('sig',{}).get('fraction')*100 if action.get('sig',{}).get('fraction') is not None else None,
                                              note='百分比为调整后仓位，不是卖出比例；股数按整数手取整，此为未成交计划')
        if live['stale']:context['warnings'].append('最新请求未取得有效新行情，不能将缓存称为实时动作')
        elif rule and len(live['history'])>=lookback(rule):context['trigger_evidence']=rule_evidence(live['history'],rule)
    except (OSError,ValueError,TypeError,KeyError,IndexError) as exc:
        live=None
        context['warnings'].append('实时行情未取得：'+quote_error(exc)+'；沿用标有日期的收盘数据')
    held=[s for s in state['items'] if s['qty']>0]
    quotes={}
    try:
        now=datetime.now(ZoneInfo('Asia/Shanghai'))
        for q in download_quotes([s['symbol'] for s in held]):
            stamp=datetime.fromisoformat(q['at'])
            if not quote_stale(stamp,now):quotes[q['symbol']]=q
    except (OSError,ValueError,TypeError,KeyError):context['warnings'].append('部分持仓报价未更新，实时市值可能包含收盘价')
    if live and not live['stale']:quotes[item['symbol']]=live
    if any(s['symbol'] not in quotes for s in held):context['warnings'].append('部分持仓缺少新报价，估算市值使用对应收盘价；请留意实时报价覆盖数量')
    mv=sum(s['qty']*quotes.get(s['symbol'],s)['price'] for s in held)
    context['portfolio']=dict(estimated_cash=state['cash'],estimated_market_value=mv,estimated_live_total=state['cash']+mv,
                             strategy_capital_base=state['account']['capital'],live_priced=sum(s['symbol'] in quotes for s in held),positions=len(held),
                             note='现金由总资产校准值及收盘持仓市值确定；实时资产=现金+最新可用报价市值。策略当前以总资产校准值计算股数，历史回测独立模拟。')
    return context


def analyze(b):
    if b.get('page') not in ('screen','settings'):
        d=dashboard(); sym=b.get('symbol'); item=next((x for x in d['items'] if x['symbol']==sym),None)
    cfg=models.current()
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
        refresh_warnings=[]
        if cfg['enabled']:
            try:m,refresh_warnings=research_market_snapshot()
            except (OSError,ValueError,TypeError,KeyError):refresh_warnings=['市场快照未更新，使用缓存。']
        context={k:v for k,v in m.items() if k not in ('stocks','boards')}
        boards=m.get('boards',[])
        context.update(leaders=boards[:5],laggards=boards[-5:],warnings=refresh_warnings)
        if cfg['enabled']:
            try:context['live_indices']=download_quotes(list(INDEX_CODES))
            except (OSError,ValueError,TypeError):context['warnings'].append('指数实时报价未取得')
        summary=f"采集于 {m['at']}，上涨 {m['up']} 家，下跌 {m['down']} 家。" if m else '暂无全市场数据。'
        context['hs300Week']=d['indices'][0]['week']
        summary+=(f" 沪深300截至 {d['indices'][0]['date']} 近五日涨跌 {context['hs300Week']}%。"
                  if context['hs300Week'] is not None else ' 请先更新指数行情。')
    elif page=='strategy':
        context={'rules':d['account']['rules'],'result':b.get('result')}
        summary='回测以收盘数据判断目标仓位，次日开盘模拟调整。胜率只统计已经完全平仓的交易周期。'
    elif item:
        context=stock_research_context(d,item) if cfg['enabled'] else {k:v for k,v in item.items() if k not in ('history','trades')}
        summary=f"{item['name']}截至 {item['date']} 收于 {item['price']} 元，持仓 {item['qty']} 股。"
        summary+=f"已绑定{item['rule']}，规则动作是{item['action']}，建议变动 {item['n']} 股。" if item['rule'] else '尚未绑定策略，可先在单股复盘页回测，再为这只股票设置规则。'
        financial=financial_data(item['symbol'],cached_only=True)
        if financial:
            context['financialAnalysis']={k:financial[k] for k in ('latest','analysis','warnings','fetched_at','sources','scope','stale')}
            summary+=' 财报截至 '+financial['latest']['date']+'：'+financial['analysis']['summary']
    else:context={};summary='请先添加股票。'
    cfg=models.current()
    if not cfg['enabled']:
        return dict(mode='本地数据摘要',answer=summary)
    answer=models.chat(cfg,[{'role':'system','content':RESEARCH_SYSTEM},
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


def recent_digest(rows):
    return hashlib.sha256(json.dumps(rows,sort_keys=True,separators=(',',':')).encode()).hexdigest()


def research_history_fallback(symbol,original,sufficient,cancel=None):
    """Replace the complete research series; never splice adjustment providers."""
    end=original[-1]['date'];cache=DATA/'daily-cache'/(symbol+'-research.json')
    def valid(rows):
        return bool(rows and rows[-1]['date']==end and abs(rows[-1]['close']-original[-1]['close'])<=.021)
    try:
        saved=json.loads(cache.read_bytes())
        if saved.get('end')==end and saved.get('recent')==recent_digest(original) and valid(saved['history']) and sufficient(saved['history']):return saved['history']
    except (OSError,ValueError,TypeError,KeyError,IndexError):pass
    best=None;source=None
    for provider in ('sina','eastmoney'):
        if cancel and cancel.is_set():break
        try:
            if provider=='sina':
                # Sina rejects datalen above its supported limit; 1970 covers ~8 years.
                raw=sina_adjusted(symbol,1970)
            else:
                secid=('1.' if symbol.startswith('sh') else '0.')+symbol[2:]
                data=query('https://push2his.eastmoney.com/api/qt/stock/kline/get?secid='+secid+'&fields1=f1,f2,f3,f4,f5,f6&fields2=f51,f52,f53,f54,f55,f56&klt=101&fqt=1&end='+end.replace('-','')+'&lmt=4000')['data']
                raw=[line.split(',') for line in data['klines']]
            rows=[];last=''
            for r in raw:
                date=r[0];datetime.fromisoformat(date)
                if date> end:continue
                if date<=last:raise ValueError('备用历史日期重复或逆序')
                last=date
                vals=list(map(float,r[1:6]))
                if len(vals)!=5 or not all(map(math.isfinite,vals)) or vals[4]<0:raise ValueError('备用历史含无效数字')
                if min(vals[:4])<=0:
                    rows=[]  # Preserve only the positive contiguous suffix.
                    continue
                if vals[2]<max(vals[0],vals[1]) or vals[3]>min(vals[0],vals[1]):raise ValueError('备用历史高低价异常')
                if provider=='eastmoney':vals[4]*=100
                rows.append(dict(date=date,**dict(zip(('open','close','high','low','volume'),vals))))
            if not valid(rows):continue
            if best is None or len(rows)>len(best):best,source=rows,provider
            if sufficient(rows):break
        except (OSError,ValueError,TypeError,KeyError,IndexError):continue
    if best:
        with lock:
            cache.parent.mkdir(exist_ok=True)
            save(cache,json.dumps(dict(source=source,basis='整段前复权，未跨源拼接',end=end,recent=recent_digest(original),history=best),separators=(',',':')))
    return best


def with_prior_bars(symbol,history,required,cutoff=None,cancel=None,_refresh=True,strict=False):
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
    if sufficient(history):return history
    research_cache=DATA/'daily-cache'/(symbol+'-research.json')
    try:
        saved=json.loads(research_cache.read_bytes())
        candidate=saved['history']
        # Compare the entire overlap (including volume) before rolling forward.
        if candidate and candidate[-1]['date']<=original[-1]['date']:
            joined=join_history(candidate,original)
            if joined and sufficient(joined):
                if candidate[-1]['date']<original[-1]['date']:
                    with lock:
                        save(research_cache,json.dumps(dict(saved,end=joined[-1]['date'],recent=recent_digest(original),history=joined),separators=(',',':')))
                return joined
            if saved.get('end')==original[-1]['date'] and saved.get('recent')==recent_digest(original) and sufficient(candidate):
                return candidate
    except (OSError,ValueError,TypeError,KeyError,IndexError):pass
    cached_length=len(history)
    fetch_failed=False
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
            if strict and not page:break
            joined=join_history(page,history)
            if joined is None and _refresh and not (cancel and cancel.is_set()):
                # Imported bars may use unadjusted prices or shares rather than
                # the provider's volume units. Replace the research series as a
                # whole; never splice different bases or overwrite saved CSVs.
                recent,_=download_daily(symbol)
                recent=[r for r in recent if r['date']<=original[-1]['date']]
                if (len(recent)>=3 and recent[-1]['date']==original[-1]['date']
                        and recent[0]['date']<=original[0]['date']):
                    return with_prior_bars(symbol,recent,required,cutoff,cancel,_refresh=False,strict=strict)
            if not joined or len(joined)<=len(history):
                fetch_failed=joined is None
                break
            history=joined
            if len(page)<640 or symbol.startswith('bj'):
                break
        except (OSError,ValueError,KeyError,IndexError,TypeError):
            fetch_failed=True
            break
    if fetch_failed and not sufficient(history) and not (cancel and cancel.is_set()):
        fallback=research_history_fallback(symbol,original,sufficient,cancel)
        if fallback and sufficient(fallback):return fallback
        if strict and not (cancel and cancel.is_set()):
            raise ValueError('历史补取失败或复权数据无法衔接')
        if fallback and len(fallback)>len(history):return fallback
    if len(history)>cached_length:
        with lock:
            cache.parent.mkdir(exist_ok=True)
            # Retain overlap for incremental updates as the recent window rolls.
            save(cache,json.dumps(history[:len(history)-len(original)+min(260,len(original))],separators=(',',':')))
    return history


def period_history(symbol,rows,period,warmup=0,partial=False,cancel=None):
    if not rows:
        raise ValueError('暂无历史行情，请先更新数据')
    if isinstance(period,int):
        return with_prior_bars(symbol,rows,period+warmup,cancel=cancel),period,False
    cutoff=cutoff_date(rows[-1]['date'],period)
    history=with_prior_bars(symbol,rows,warmup,cutoff,cancel=cancel)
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


def calendar_gap(rows,calendar):
    dates=[r['date'] for r in rows]
    if dates==calendar:return ''
    available=set(dates)
    missing=[day for day in calendar if day not in available]
    return '交易日不齐'+('：缺少'+str(len(missing))+'个基准交易日，首个 '+missing[0] if missing else '：区间或日期顺序与基准不一致')


def replay_calendar(rows,period):
    # Single-stock research can still use actual trading bars across suspensions.
    try:
        index,count,_=period_history('sh000300',bars('sh000300'),period)
        idx={r['date']:r for r in index}
        warning=calendar_gap(rows,[r['date'] for r in index[-count:]]) if len(index)>=count else '基准历史不足'
    except (OSError,ValueError,KeyError,IndexError,TypeError):
        idx,warning={},'无法校验基准交易日'
    return idx,(warning+'。本次按个股有效日线计算，不可与严格对齐的批量结果直接比较。' if warning else '')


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
    try:
        rows=json.loads(path.read_bytes())
        if rows and rows[-1]['date']>=end:
            subset=[r for r in rows if r['date']<=end]
            if subset and subset[-1]['date']==end:return subset
    except (OSError,ValueError,KeyError,IndexError,TypeError):
        pass
    rows,_ = download_daily(symbol)
    subset=[r for r in rows if r['date']<=end]
    if not subset or subset[-1]['date']!=end:
        raise ValueError('缺少基准截止日行情')
    path.parent.mkdir(exist_ok=True)
    with lock:
        save(path,json.dumps(rows))
    return subset


def save_scan():
    # Called under scan_lock. Keep the previous complete checkpoint on write failure.
    if '_rule' not in scan_state:return
    stamp=datetime.now().strftime('%m-%d %H:%M:%S')
    saved=dict(scan_state,savedAt=stamp,savedDone=scan_state['done'],saveError='')
    try:
        save(DATA/'screen-progress.json',json.dumps(saved,ensure_ascii=False,separators=(',',':')))
        scan_state.update(savedAt=stamp,savedDone=saved['done'],saveError='')
    except OSError:
        scan_state['saveError']='断点保存失败，请检查磁盘空间和写入权限'


def restore_scan():
    path=DATA/'screen-progress.json'
    if not path.exists():return
    try:
        saved=json.loads(path.read_bytes())
        if not isinstance(saved,dict) or not all(k in saved for k in ('_rule','_capital','days','_errors','status')):
            raise ValueError()
        if saved['status']=='扫描中':
            saved.update(status='已中断',phase='服务重启，已恢复最近断点')
        scan_state.clear()
        scan_state.update(saved)
    except (ValueError,OSError):
        scan_state['saveError']='断点无法读取，请重新开始'


def scan_view():
    s=scan_state
    view={k:v for k,v in s.items() if not k.startswith('_')}
    if '_rule' not in s:return view
    busy=s['status']=='扫描中'
    view.update(canResume=not busy and s['status']!='已完成',
                canRetry=not busy and bool(s['_errors']) and not s.get('_pending'),
                stopping=busy and stop_scan.is_set(),
                issues=list(s['_errors'].values())[-10:]+s['_short'][-5:])
    if busy:
        view['active']=list(s.get('_active',{}).values())
        view['retrying']=bool(s.get('_retry'))
    if busy and s.get('_tick'):
        view['elapsed']=int(time.monotonic()-s['_tick'])
    return view


def scan_one(symbol,name,calendar,rule,capital,warmup):
    if stop_scan.is_set():return None
    with scan_lock:scan_state['_active'][symbol]=name
    try:
        return evaluate_scan_stock(symbol,name,calendar,rule,capital,warmup)
    finally:
        with scan_lock:scan_state['_active'].pop(symbol,None)


def evaluate_scan_stock(symbol,name,calendar,rule,capital,warmup):
    days=len(calendar)
    for attempt in range(2):
        if stop_scan.is_set():return None
        try:
            history=market_history(symbol,calendar[-1])
            history=with_prior_bars(symbol,history,days+warmup,cancel=stop_scan,strict=True)
            if stop_scan.is_set():return None
            if len(history)<days+warmup:
                return 'short',f'日线及预热需 {days+warmup} 天，仅有 {len(history)} 天'
            gap=calendar_gap(history[-days:],calendar)
            if gap:return 'short',gap
            item=scan_item(symbol,name,history,days,rule,capital)
            return ('short',item['reason']) if 'reason' in item else ('valid',item)
        except OSError as exc:
            if not attempt and not stop_scan.wait(.5):
                with scan_lock:scan_state['autoRetries']=scan_state.get('autoRetries',0)+1
                continue
            return 'failed','请求超时' if isinstance(exc,TimeoutError) else '网络或缓存读写失败'
        except (ValueError,IndexError,TypeError,KeyError,ArithmeticError) as exc:
            return 'failed',str(exc)[:100] if isinstance(exc,ValueError) else '行情字段或计算异常'


def record_scan(symbol,name,kind,value):
    s=scan_state
    del s['_pending'][symbol]
    if s['_errors'].pop(symbol,None) is None:s['done']+=1
    else:s['failed']-=1
    s[kind]=s.get(kind,0)+1
    s['roundDone']+=1
    s['latest']=name+' · '+symbol
    if kind!='valid':
        issue=dict(symbol=symbol,name=name,reason=value,kind=kind)
        if kind=='failed':s['_errors'][symbol]=issue
        else:s['_short']=(s['_short']+[issue])[-5:]
        return
    if (s.get('excludeST') and 'ST' in name.upper() or value['count']<s.get('minCount',0)
            or value['drawdown']>s.get('maxDD',100)):return
    for group,include in [('entries',value.get('newEntry')),('leaders',value['trades'])]:
        if include:
            s[group]=sorted(s[group]+[value],key=lambda x:(-x['total'],x['drawdown'],x.get('symbol','')))[:10]


def market_worker(rule,capital,days):
    s=scan_state
    started=time.monotonic()
    try:
        if '_calendar' not in s:
            path=DATA/'overview.json'
            universe=snapshot(not path.exists() or datetime.now().timestamp()-path.stat().st_mtime>86400)['stocks']
            if not universe:raise ValueError('市场名单为空')
            with scan_lock:s.update(phase='补取沪深300基准日线',total=len(universe))
            if stop_scan.is_set():return
            try:index,_=download_daily('sh000300')
            except (OSError,ValueError,TypeError,KeyError,IndexError):
                index=bars('sh000300')
                with scan_lock:s['cachedIndex']=True
            index,count,_=period_history('sh000300',index,days,cancel=stop_scan)
            calendar=[r['date'] for r in index[-count:]]
            if not count or len(calendar)<count:raise ValueError('基准日线不足')
            with scan_lock:
                s.update(_pending=dict(universe),_calendar=calendar,_errors={},_short=[],
                         end=calendar[-1],begin=calendar[0],warmup=lookback(rule),effectiveDays=count)
                save_scan()
        with scan_lock:
            tasks=list(s['_pending'].items())
            s.update(_active={},roundDone=0,roundTotal=len(tasks),phase='重试失败股票' if s.get('_retry') else '读取缓存、补取日线并回测')
        last=time.monotonic()
        with ThreadPoolExecutor(max_workers=5) as pool:
            futures={pool.submit(scan_one,symbol,name,s['_calendar'],rule,capital,s['warmup']):(symbol,name)
                     for symbol,name in tasks if not stop_scan.is_set()}
            for future in as_completed(futures):
                result=future.result()
                if result is None:continue
                with scan_lock:
                    record_scan(*futures[future],*result)
                    if s['roundDone']%25==0 or time.monotonic()-last>=5:
                        save_scan()
                        last=time.monotonic()
    except Exception as exc:
        with scan_lock:
            s['error']=str(exc)[:120] if isinstance(exc,ValueError) else '市场名单、基准行情或回测处理异常，请继续重试'
    finally:
        with scan_lock:
            paused=stop_scan.is_set() and ('_calendar' not in s or bool(s['_pending']))
            status='已停止' if paused else '已中断' if s.get('error') else '已完成'
            s.update(status=status,phase='',elapsed=int(time.monotonic()-started))
            save_scan()


def market_scan(path,b):
    action=path.rsplit('/',1)[-1]
    with scan_lock:
        s=scan_state
        if action=='stop':
            if s.get('status')=='扫描中':stop_scan.set()
        elif action in ('start','resume','retry'):
            if s.get('status')=='扫描中':raise ValueError('已有扫描正在运行')
            if action=='start':
                account=read('account.json')
                rule=account['rules'][b['rule']]
                new=dict(rule=b['rule'],days=period_value(b['days']),done=0,total=0,valid=0,failed=0,
                         short=0,leaders=[],entries=[],minCount=number(b.get('minCount',0),0,3000,True),
                         maxDD=number(b.get('maxDD',100),0,100),excludeST=bool(b.get('excludeST')),
                         _rule=rule,_capital=account['capital'],_errors={},_short=[])
                s.clear()
                s.update(new)
            elif action=='retry':
                if not scan_view().get('canRetry'):raise ValueError('请先完成剩余扫描或检查失败记录')
                s.update(_pending={k:v['name'] for k,v in s['_errors'].items()},_retry=True)
            elif not scan_view().get('canResume'):raise ValueError('没有可继续的任务')
            stop_scan.clear()
            s.update(status='扫描中',phase='恢复断点' if '_calendar' in s else '读取市场名单',
                     error='',latest='',_active={},_tick=time.monotonic(),roundDone=0,roundTotal=len(s.get('_pending',{})))
            save_scan()
            threading.Thread(target=market_worker,args=(s['_rule'],s['_capital'],s['days']),daemon=True).start()
        return scan_view()


def daily_cache_info(clear=None):
    if clear not in (None,'recent','history'):raise ValueError('未知清理范围')
    keep=set(read('account.json')['stocks'])|set(INDEX_CODES)
    groups={k:dict(files=0,bytes=0,removable=0) for k in ('recent','history')}
    removed=0
    for path in (DATA/'daily-cache').glob('*.json'):
        match=re.fullmatch(r'((?:sh|sz|bj)\d{6})(-prior|-research)?',path.stem)
        if not match:continue
        group='history' if match[2] else 'recent'
        size=path.stat().st_size
        if match[1] not in keep:
            if clear==group:
                path.unlink()
                removed+=size
                continue
            groups[group]['removable']+=size
        groups[group]['files']+=1
        groups[group]['bytes']+=size
    return dict(groups=groups,removed=removed)


def batch_snapshot(b):
    with lock:
        account=read('account.json');catalog=read('catalog.json')
        symbols=b.get('symbols')
        if not isinstance(symbols,list) or not 1<=len(symbols)<=1000 or any(not isinstance(s,str) or s not in account['stocks'] for s in symbols):
            raise ValueError('请选择有效的股票名单，最多1000只')
        return dict(symbols=list(dict.fromkeys(symbols)),account=account,catalog=catalog)


def batch_worker(snapshot,period,symbols,cancel,phase,emit):
    account=snapshot['account'];catalog=snapshot['catalog'];stocks=account['stocks']
    bound=[]
    for symbol in symbols:
        rule=stocks[symbol]['rule']
        if not account['rules'].get(rule):emit(dict(symbol=symbol,name=catalog[symbol]['name'],rule=rule,skipped=True,reason='未绑定策略，已跳过'))
        else:bound.append(symbol)
    if not bound or cancel.is_set():return
    calendar=None;days=None;index_error=None
    if cancel.is_set():return
    try:
        phase('读取或补取沪深300基准历史')
        index,days,_=period_history('sh000300',bars('sh000300'),period,cancel=cancel)
        calendar=[r['date'] for r in index[-days:]]
        if len(calendar)!=days:raise ValueError('基准区间不足')
    except (OSError,ValueError,TypeError,KeyError,IndexError) as exc:index_error=str(exc)[:220]
    for symbol in bound:
        if cancel.is_set():break
        name=catalog[symbol]['name'];binding=stocks[symbol]['rule'];rule=account['rules'][binding]
        item=dict(symbol=symbol,name=name,rule=binding)
        try:
            if index_error:raise ValueError('基准历史不可用：'+index_error)
            phase('读取或补取个股历史（含预热）',name)
            recent=bars(symbol)
            if recent and recent[-1]['date']>calendar[-1]:
                raise ValueError('个股已更新至'+recent[-1]['date']+'，本轮基准截止'+calendar[-1]+'，请更新基准后重新开始')
            history=with_prior_bars(symbol,recent,days+lookback(rule),cancel=cancel)
            if cancel.is_set():break
            if len(history)<days+lookback(rule):
                raise ValueError('历史或指标预热不足：需'+str(days)+'日回测＋'+str(lookback(rule))+'日预热，现有'+str(len(history))+'日'+('；可用起点 '+history[0]['date'] if history else '')+'。请缩短周期或重试补取；上市较晚或非正复权价格区间无法补齐')
            gap=calendar_gap(history[-days:],calendar)
            if gap:raise ValueError(gap+'；请更新行情后重试，停牌缺失不自动填充')
            phase('计算收益与末段回测',name)
            row=dict(scan_item(symbol,name,history,days,rule,account['capital']),rule=binding)
        except (OSError,ValueError,TypeError,KeyError,IndexError,ArithmeticError) as exc:row=dict(item,reason=str(exc)[:240] or '历史行情获取失败')
        emit(row)



def batch_request(action,b):
    if action in ('start','retry'):
        with batch_jobs.lock:
            if action=='retry':return batch_jobs.retry(b.get('id'),batch_worker)
            return batch_jobs.start(batch_snapshot(b),period_value(b.get('days','2y')),batch_worker)
    if action=='status':return batch_jobs.status(b.get('id'))
    if action=='stop':return batch_jobs.stop(b.get('id'))
    raise ValueError('未知批量任务操作')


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
    if path=='/api/cache/status':
        with lock:return daily_cache_info()
    if path in ('/api/initialize','/api/cache/clear'):
        with maintenance,batch_jobs.lock,scan_lock:
            if path=='/api/cache/clear':
                if scan_state.get('status')=='扫描中' or batch_jobs.status().get('status') in ('计算中','停止中'):
                    raise ValueError('请先停止全市场和批量回测')
                with lock:return daily_cache_info(b['group'])
            if batch_jobs.status().get('status') in ('计算中','停止中'):
                raise ValueError('请先停止批量回测再清理数据')
            result=dispatch_request(path,b)
            batch_jobs.jobs.clear()
            batch_jobs.latest=None
            return result
    if path in ('/api/refresh','/api/test','/api/compare','/api/account','/api/watch','/api/strategy/draft/test'):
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
    if path.startswith('/api/batch/'):
        return batch_request(path.rsplit('/',1)[-1],b)
    if path=='/api/strategy/draft':return generate_strategy(b)
    if path=='/api/strategy/draft/test':return test_strategy_draft(b)
    if path=='/api/market/quotes':return list_quotes(list(INDEX_CODES),market=True)
    if path=='/api/quotes':return list_quotes(b.get('symbols',[]))
    if path=='/api/market/insight':return market_insight(b.get('use_model',True))
    if path=='/api/live':return live_quote(b['symbol'])
    if path=='/api/fundamentals':return financial_data(b['symbol'],b.get('refresh',False))
    if path=='/api/history':return chart_history(b)
    if path=='/api/indices':return index_histories(b.get('refresh',False))
    if path=='/api/overview':
        data=dict(snapshot(b.get('refresh',False)))
        data['coverage']=len(data.pop('stocks'))
        return data
    if path in ('/api/screen/start','/api/screen/status','/api/screen/stop','/api/screen/resume','/api/screen/retry'):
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
        idx,warning=replay_calendar(rows,period)
        lot=200 if s.startswith('sh688') else 100
        def evaluate_rule(rule):
            report=formal_replay(history,days,rule,a['capital'],lot)
            report['calendar_warning']=warning
            report['buy_hold']=round((rows[-1]['close']/rows[0]['open']-1)*100,2)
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
            result=dict(bars=rows,calendar_warning=warning,reports=reports,indicatorSeed=history[:-days][-210:])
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
            with lock:
                ensure_account_cash()
                self.reply(dashboard())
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
    restore_scan()
    start(args.port, args.open)
