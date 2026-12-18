import ths_history
import history_evidence
import market_trends
import research_dialog
import industries
from trading_calendar import HOLIDAYS, is_open_day, update_calendar
import wave_replay
import intraday
import argparse
import tempfile
import zlib
import base64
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
from concurrent.futures import Future, ThreadPoolExecutor, as_completed
import time
from datetime import datetime
from http.server import SimpleHTTPRequestHandler, ThreadingHTTPServer
from urllib.request import Request, urlopen
from zoneinfo import ZoneInfo

from combinations import Series, relative, index_need, conditions, normalize, lookback, holding_limit
from strategy_ai import RESEARCH_SYSTEM, STOCK_SYSTEM, parse_draft, draft_messages, validate_rule, rule_evidence
import model_settings as models
import engine
from batch_backtest import BatchJobs
from feeds import latest_fund, market_snapshot
from fundamentals import SCHEMA as FINANCIAL_SCHEMA, financial_history, financial_view
from live_quotes import previous_weekday, quote_stale, session, download_live, download_quotes, download_fallback
from market_insight import HOLDING_SYSTEM, parse_portfolio, split_insight, evidence as market_evidence, news_items, SYSTEM as MARKET_INSIGHT_SYSTEM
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


def dashboard_view():
    state=dashboard()
    clock=datetime.now(ZoneInfo('Asia/Shanghai'))
    state['session']=session(clock)
    state['holidays']=sorted(HOLIDAYS)
    state['closeUpdate']=close_status()
    state['industryProgress']=industry_progress(state['account'])
    state['prices']=[]
    # Only seed from recent ticks. Never block a page load on a network fetch.
    if state['session'] in ('trading','lunch'):
        for item in state['items']:
            symbol=item['symbol']
            candidates=[]
            for cache in (quote_cache,live_cache):
                entry=cache.get(symbol)
                if not entry:continue
                fetched,q=entry
                if q.get('stale') or quote_stale(datetime.fromisoformat(q['at']),clock):continue
                if state['session']=='trading' and clock.timestamp()-fetched>15:continue
                candidates.append(q)
            if candidates:
                tick=max(candidates,key=lambda q:q['at'])
                state['prices'].append({k:tick[k] for k in ('symbol','at','price','pct')})
    return state


def batch_action(q,account,rule,clock):
    # Use the same daily signal as the chart only when the prior session and
    # unadjusted quote agree. Never persist the partial candle.
    if not rule or q['stale'] or not q.get('bar') or 'cash' not in account:return None
    if session(clock) not in ('trading','lunch'):return None
    symbol=q['symbol']
    # Different daily providers report volume in lots or shares.
    if any(c['metric'] in ('volume','quiet') for c in conditions(rule)):return None
    rows=engine.confirmed_bars(symbol)
    if len(rows)<639 or abs(rows[-1]['close']-q['previous'])>.005:return None
    if rows[-1]['date']!=previous_weekday(clock.date()).isoformat():return None
    holding=account['stocks'][symbol]
    result=dict(q,history=rows[-640:]+[q['bar']],date=q['bar']['date'],is_today=True,session=session(clock))
    return daily_action(result,account,holding,rule,account['cash'],None)


def list_quotes(symbols, market=False, prices_only=False):
    if not isinstance(symbols,list) or len(symbols)>100:
        raise ValueError('每次最多更新100只股票')
    symbols=list(dict.fromkeys(s if market and s in INDEX_CODES else stock_code(s) for s in symbols))
    allowed=INDEX_CODES if market else read('account.json')['stocks']
    if any(s not in allowed for s in symbols):
        raise ValueError('仅更新自选和持仓中的股票')
    clock=datetime.now(ZoneInfo('Asia/Shanghai'))
    # During the auction the quote feed can omit the stock or return a partial bar.
    direct=set()
    if not market and session(clock)=='preopen':
        direct={s for s in symbols if allowed[s].get('rule') or local_close(s,clock)}
    with quote_lock:
        now=datetime.now().timestamp()
        missing=[s for s in symbols if s not in direct and (s not in quote_cache or now-quote_cache[s][0]>=8)]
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
    if market or prices_only:
        return dict(quotes=quotes,failed=failed or len(quotes)<len(symbols))
    account=read('account.json')
    by_symbol={q['symbol']:q for q in quotes if q['symbol'] not in direct}
    quotes=[by_symbol.get(s,dict(symbol=s,stale=True,at='')) for s in symbols]
    def enrich(q):
        rule=account['rules'].get(account['stocks'].get(q['symbol'],{}).get('rule'))
        if q['symbol'] not in direct and not rule and account['stocks'][q['symbol']]['rule'] not in account.get('intraday',{}):
            return dict(q,current_action=dict(action='待绑定',n=None,temporary=False)) if q['at'] else None
        try:
            live=batch_action(q,account,rule,clock) or live_quote(q['symbol'])
            return {k:live.get(k) for k in ('symbol','price','pct','at','stale','confirmed','current_action','fetch_message','signal_message','session','details')}
        except (OSError,ValueError,TypeError,KeyError) as exc:
            return dict(q,current_action=None,action_failed=True,fetch_message=quote_error(exc))
    with ThreadPoolExecutor(max_workers=3) as pool:
        quotes=[q for q in pool.map(enrich,quotes) if q]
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


def insight_period(clock):
    state=session(clock)
    day=clock.date()
    if state=='preopen' or not is_open_day(day):
        day=previous_weekday(day)
        state='closed'
    label={'trading':'盘中解读','lunch':'午间总结','closed':'收盘总结'}[state]
    half=clock.hour>=13 if state=='trading' else None
    return (day,label,half)


INSIGHT_FILE='market-insight.local.json'


def insight_key(cfg,account):
    held={s:p for s,p in account.get('stocks',{}).items() if p['qty']>0}
    personal={}
    if held:
        personal=dict(held=held,rules={p['rule']:account['rules'].get(p['rule']) for p in held.values()},
                      capital=account['capital'],cash=account.get('cash'),fees=account.get('feeRates'))
    return hashlib.sha256(json.dumps([3,cfg,personal],sort_keys=True).encode()).hexdigest()


ARCHIVE='closing-insights.local.json'


def archive_close(record):
    period=record.get('period',[])
    data=record.get('response',{}).get('data')
    if len(period)!=3 or period[1] not in ('盘中解读','午间总结','收盘总结') or not data or not data.get('answer'):return
    day=period[0]
    if not re.fullmatch(r'\d{4}-\d\d-\d\d',day) or not is_open_day(datetime.fromisoformat(day).date()):return
    archive=industries.read_cache(DATA/ARCHIVE)
    entry={k:data.get(k) for k in ('generated_at','answer','portfolio','snapshot_at')}
    if record.get('baseline'):
        entry.update(baseline=record['baseline'],scope=record['scope'],basis=data.get('basis',[]))
    phase=period[1]
    key=day if phase=='收盘总结' else day+' '+phase
    if archive.get(key)==entry:return
    archive[key]=entry
    days=set(sorted({k[:10] for k in archive},reverse=True)[:30])
    with tempfile.NamedTemporaryFile(mode='w',dir=DATA,delete=False) as f:
        json.dump({k:v for k,v in archive.items() if k[:10] in days},f,ensure_ascii=False)
    os.replace(f.name,DATA/ARCHIVE)


def close_history():
    with lock:
        personal=models.current().get('holdingInsight') is True
        archive=industries.read_cache(DATA/ARCHIVE)
        rows=[dict({field:v for field,v in entry.items() if field not in ('baseline','scope')},date=k[:10],phase=k[11:] or '收盘总结',
                   portfolio=entry.get('portfolio') if personal else None) for k,entry in archive.items()]
        return sorted(rows,key=lambda r:(r['date'],r.get('generated_at') or ''),reverse=True)


def saved_insight():
    try:
        record=json.loads((DATA/INSIGHT_FILE).read_bytes())
        response=record['response']
        if (isinstance(record['started'],(float,int)) and isinstance(response,dict)
                and 'failed' in response and isinstance(response.get('data'),dict)
                and response['data'].get('answer')):return record
    except (OSError,ValueError,KeyError,TypeError):pass
    return {}


def remember_insight(record):
    try:
        with tempfile.NamedTemporaryFile(mode='w',dir=DATA,delete=False) as f:
            json.dump(record,f,ensure_ascii=False)
        os.replace(f.name,DATA/INSIGHT_FILE)
        archive_close(record)
    except OSError:
        # Keep the completed answer in memory even with a read-only cache.
        if 'f' in locals():
            try:os.unlink(f.name)
            except OSError:pass


def clear_insight(purge=False):
    if purge:
        with research_dialog.gate:research_dialog.sessions.clear()
    if purge:(DATA/ARCHIVE).unlink(missing_ok=True)
    insight_cache.clear()
    (DATA/INSIGHT_FILE).unlink(missing_ok=True)


def portfolio_evidence(account,market,stamp):
    symbols=[s for s,p in account['stocks'].items() if p['qty']>0]
    if not symbols:return None
    quotes={}
    for start in range(0,len(symbols),100):
        try:
            for q in list_quotes(symbols[start:start+100])['quotes']:
                if q.get('at') and not q.get('stale') and not quote_stale(datetime.fromisoformat(q['at']),stamp):
                    quotes[q['symbol']]=q
        except (OSError,ValueError,KeyError,TypeError,IndexError):pass
    catalog=industries.cover_catalog(DATA,read('catalog.json'))
    rows=holding_comparisons(market,symbols)
    sectors={}
    values={}
    for row in rows:
        symbol=row['symbol']
        p=account['stocks'][symbol]
        sector=catalog.get(symbol,{}).get('sector','未分类')
        row.update(sector=row.get('industry') or sector,cost=p.get('cost'),strategy=p.get('rule'))
        q=quotes.get(symbol,{})
        try:history=engine.confirmed_bars(symbol)
        except (OSError,KeyError,ValueError):history=[]
        if q.get('price'):
            row.update(quote_at=q['at'],price=q['price'])
            action=q.get('current_action')
            if action:
                row.update(action=action['action'],signal_type='盘中预估' if action.get('temporary') else '收盘动作',
                           reason=(action.get('sig') or {}).get('reason'))
            prices=[r['close'] for r in history if r['date']<q['at'][:10]]
            prices.append(q['price'])
            if history and history[-1]['date']<previous_weekday(datetime.fromisoformat(q['at']).date()).isoformat():
                prices=prices[-1:]
        elif history:
            prices=[r['close'] for r in history]
            row.update(last_close_date=history[-1]['date'],last_close=prices[-1])
            if p.get('rule') in account['rules'] and 'cash' in account:
                closing=engine.position_summary(symbol,p,history,account,account['cash'])
                row.update(action=closing['action'],signal_type='历史收盘动作',reason=(closing['sig'] or {}).get('reason'))
        else:prices=[]
        if prices:
            for n in (20,60):
                if len(prices)>=n:row['ma'+str(n)]=round(sum(prices[-n:])/n,3)
            if len(prices)>5:row['change_5d_pct']=round((prices[-1]/prices[-6]-1)*100,2)
            if p.get('cost',0)>0:row['profit_pct']=round((prices[-1]/p['cost']-1)*100,2)
            values[symbol]=prices[-1]*p['qty']
        financial=financial_data(symbol,cached_only=True)
        if financial:
            row['financial']=dict(period=financial['latest']['date'],summary=financial['analysis']['summary'],
                                  stale=financial['stale'])
    total=account.get('cash',0)+sum(values.values())
    complete='cash' in account and total>0 and len(values)==len(rows)
    if complete:
        for row in rows:
            weight=values[row['symbol']]*100/total
            row['weight_pct']=round(weight,2)
            key=row['sector']
            sectors[key]=sectors.get(key,0)+weight
    return dict(positions=rows,sector_pct={k:round(v,2) for k,v in sectors.items()},
                exposure_pct=round(sum(sectors.values()),2) if complete else None,
                basis='实际仓位按现金加持仓市值估算，缺报价且没有历史收盘时不计算。无报价时均线、盈亏及仓位截至标注的收盘日。day为快照涨跌幅，gap为相对label的百分点差。')


def current_insight(cfg,account):
    record=saved_insight()
    if cfg.get('enabled') and record.get('config')==insight_key(cfg,account if cfg.get('holdingInsight') else {}):
        return record['response']['data']


def observe_market(m):
    # Public aggregates only. No model or personal account reads.
    with lock:
        book=industries.read_cache(DATA/market_trends.FILE)
        try:
            if market_trends.observe(book,m):store(market_trends.FILE,book)
            return book
        except industries.ERRORS:return {}


def add_comparison(cfg,account,m,portfolio,context,result):
    book=observe_market(m)
    point=market_trends.snapshot(m,portfolio)
    result['_baseline']=point
    record=saved_insight()
    previous={}
    archive=industries.read_cache(DATA/ARCHIVE) if portfolio else {}
    scope=insight_key(cfg,{})
    personal=account if cfg.get('holdingInsight') else {}
    if record.get('config')==insight_key(cfg,personal):
        previous=dict(record['response']['data'],baseline=record.get('baseline'))
    elif portfolio:
        # An account edit invalidates the narrative. Only compare overlapping positions.
        scoped=[e for e in archive.values() if isinstance(e,dict) and e.get('scope')==scope and e.get('baseline')]
        if scoped:
            last=max(scoped,key=lambda e:e['baseline']['at'])
            previous=dict(baseline=last['baseline'])
    history,labels=market_trends.compare(book,m,point,previous,portfolio)
    if archive:
        gaps=market_trends.relative_history(archive,scope,point)
        if gaps:history['relative_closes']=gaps
    if history:context['history']=history
    if labels:result['basis']=labels


def market_insight(use_model=True, *, manual=False):
    with insight_lock:
        cfg=models.current()
        personal=manual and cfg.get('holdingInsight') is True
        account=read('account.json') if personal else {}
        fingerprint=insight_key(cfg,account)
        clock=datetime.now(ZoneInfo('Asia/Shanghai'))
        if manual:
            if not cfg.get('enabled'):return dict(enabled=False)
            day,label,half=insight_period(clock)
            try:
                market,warnings=research_market_snapshot()
                at=datetime.fromisoformat(market['at'])
                if at.tzinfo is None:at=at.replace(tzinfo=clock.tzinfo)
                if warnings or insight_period(at.astimezone(clock.tzinfo))!=(day,label,half):
                    raise ValueError('当前时段的市场数据尚未就绪')
                data=generate_insight(cfg,True,market,warnings,phase=label,account=account)
            except (ValueError,OSError,TypeError,KeyError,IndexError):
                data=None
            failed=not data or not data['answer']
            with lock:
                if models.current()!=cfg or (personal and insight_key(cfg,read('account.json'))!=fingerprint):return dict(enabled=False)
                if failed:data=current_insight(cfg,account)
                baseline=data.pop('_baseline',None) if data else None
                response=dict(enabled=True,data=data,failed=failed,cached=failed and bool(data))
                if not failed:
                    remember_insight(dict(config=fingerprint,scope=insight_key(cfg,{}),baseline=baseline,period=[day.isoformat(),label,half],
                                          started=clock.timestamp(),response=response))
            return response
        m,warnings=research_market_snapshot()
        key=(json.dumps(m,sort_keys=True),fingerprint,bool(use_model))
        cached=insight_cache.get('last')
        if cached and cached[0]==key and clock.timestamp()-cached[1]<300:
            return dict(cached[2],cached=True)
        result=generate_insight(cfg,use_model,m,warnings)
        if result['answer'] or not use_model or not cfg['enabled']:
            insight_cache['last']=(key,clock.timestamp(),result)
        return result


def generate_insight(cfg,use_model,m,refresh_warnings,phase=None,account=None):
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
    stamp=datetime.fromisoformat(m['at'])
    if stamp.tzinfo is None:stamp=stamp.replace(tzinfo=ZoneInfo('Asia/Shanghai'))
    trade_day=insight_period(stamp)[0].isoformat()
    live_indices=[q for q in live_indices if q.get('at','')[:10]==trade_day]
    covered={q['symbol'] for q in live_indices}
    indices=[q for q in indices if q['symbol'] not in covered and q['date']==trade_day and session(stamp) not in ('trading','lunch')]
    if reference and reference[:8]!=trade_day.replace('-',''):reference=None
    m=attach_industry(m,datetime.now(ZoneInfo('Asia/Shanghai')),[])
    context,local=market_evidence(m,indices,news,reference)
    ext=m.get('industry')
    if ext and len(ext['rows'])==ext['count']:
        ranked=sorted(ext['rows'].values(),key=lambda r:-r['flow'])
        context['industry_flows']=dict(source='同花顺行业统计，净流入单位亿元',at=ext['at'],
            inflow=[r for r in ranked if r['flow']>0][:5],outflow=[r for r in ranked[::-1] if r['flow']<0][:5])
    context['live_indices']=live_indices
    time_note=context.pop('time_note')
    for i,item in enumerate(context['news'],1):item['id']=i
    result=dict(mode='本地证据梳理',snapshot_at=m.get('at'),reference_at=context['reference_at'],
                generated_at=datetime.now(ZoneInfo('Asia/Shanghai')).isoformat(timespec='seconds'),
                local=local,news=context['news'],warnings=warnings,time_note=time_note,answer='',cached=False)
    portfolio=None
    if phase:
        if account and cfg.get('holdingInsight') is True:
            portfolio=portfolio_evidence(account,m,stamp)
            if portfolio:context['portfolio']=portfolio
            if insight_key(cfg,account)!=insight_key(cfg,read('account.json')):raise ValueError('持仓已变更')
        context['analysis_period']=phase
        try:add_comparison(cfg,account,m,portfolio,context,result)
        except industries.ERRORS:pass  # Bad historical data must not block current analysis.
        if models.current()!=cfg:raise ValueError('模型配置已变更')
    if use_model and cfg['enabled']:
        try:
            result['answer']=models.chat(cfg,[dict(role='system',content=MARKET_INSIGHT_SYSTEM+(HOLDING_SYSTEM if portfolio else '')),dict(role='user',content=json.dumps(context,ensure_ascii=False))])
            if portfolio:
                symbols={r['symbol'] for r in portfolio['positions']}
                result['answer'],result['portfolio']=parse_portfolio(result['answer'],symbols)
                result['portfolio']['names']={r['symbol']:r['name'] for r in portfolio['positions']}
            result['answer'],result['styles']=split_insight(result['answer'])
            result['mode']=phase or '大模型深入解读'
        except ValueError:
            result['answer']=''
            result['warnings'].append('大模型调用失败，当前仅展示本地证据梳理，可稍后重试。')
    elif use_model:
        result['warnings'].append('尚未配置大模型，当前是本地证据梳理，不是LLM深入解读。')
    return result


def ensure_account_cash():
    with lock:
        acct=read('account.json',for_update=True)
        if 'cash' not in acct:
            acct['cash']=acct['capital']-sum(engine.confirmed_bars(s)[-1]['close']*p['qty'] for s,p in acct['stocks'].items() if p['qty'])
            store('account.json',acct)


def quote_error(exc):
    from urllib.error import HTTPError, URLError
    if isinstance(exc,HTTPError):return '接口返回 HTTP '+str(exc.code)
    if isinstance(exc,URLError):return '网络连接失败或超时'
    if isinstance(exc,ValueError):return str(exc)[:220]
    return '行情响应格式异常'


# Amount is in yuan. Tencent's day endpoint includes post-market records after 15:00.
turnovers={}
index_guard=threading.Lock()
index_snapshot={}


def session_amount(symbol,date):
    key=(symbol,date)
    if key in turnovers:return turnovers[key]
    days=query('https://web.ifzq.gtimg.cn/appstock/app/day/query?code='+symbol)['data'][symbol]['data']
    for day in days:
        if day['date']!=date.replace('-',''):continue
        for raw in day['data']:
            fields=raw.split()
            if len(fields)>=4 and fields[0]=='1500':
                amount=float(fields[3])
                if math.isfinite(amount) and amount>0:
                    if len(turnovers)>15000:turnovers.clear()
                    turnovers[key]=amount
                    return amount
    raise ValueError('缺少对应交易日的15:00成交额')


def fresh_quote(symbol):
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
    return result


def wave_daily_index():
    try:
        return download_daily('sh000300')[0]
    except (OSError,ValueError,TypeError,KeyError,IndexError):
        q=fresh_quote('sh000300')
        if q['stale']:raise ValueError('沪深300备用行情已过期')
        return q['history'] if q['confirmed'] else q['history'][:-1]


def wave_index():
    clock=datetime.now(ZoneInfo('Asia/Shanghai'))
    key=(clock.date(),session(clock))
    with index_guard:
        if index_snapshot.get('key')==key and time.monotonic()-index_snapshot['at']<60:
            return index_snapshot['rows']
        rows=wave_daily_index()
        index_snapshot.update(key=key,at=time.monotonic(),rows=rows)
        return rows


def wave_action(q,holding,rule,account):
    try:
        index=wave_index()
        if holding['qty']:
            calendar={b['date'] for b in index if b['date']<=q['date']}
            calendar.add(q['date'])
            info=intraday.position(q,holding,rule,calendar)
        else:
            closed=q['confirmed']
            hist=q['history'] if closed else q['history'][:-1]
            ref=[b for b in index if b['date']<=q['date'] and (closed or b['date']<q['date'])]
            if not closed and (not hist or abs(hist[-1]['close']-q['previous'])>.021):
                raise ValueError('昨日收盘与复权行情未对齐')
            base,why=intraday.setup(hist,q['name'],ref,rule,lambda day:session_amount(q['symbol'],day))
            if not base:info=intraday.decision('观察',why)
            elif closed:info=intraday.decision('入选候选','已通过过滤，下一交易日开盘后计算突破线',**base)
            else:info=intraday.entry(q,base,rule)
    except (ValueError,TypeError,KeyError,IndexError,OSError,ArithmeticError) as exc:
        info=intraday.decision('待核实',str(exc)[:90] if isinstance(exc,ValueError) else '指数、成交额或分时数据暂不可用')
    n=0
    if info['action']=='已突破':
        n=order({'fraction':rule['weight']/100},q['price'],0,account['cash'],account['capital'],
                200 if q['symbol'].startswith('sh688') else 100,account.get('feeRates'))
        if n:info['action']='买入'
        else:info['reason']+='，资金或目标仓位不足一个交易单位'
    elif info['action']=='清仓':n=-holding['qty']
    elif info['action'] in ('待核实','待补录','待更新'):n=None
    action=dict(action=info['action'],n=n,wave=info,date=q['date'],at=q['at'],temporary=not q['confirmed'])
    q.update(current_action=action,signal_message=info['reason'],levels=info.get('lines',{}))
    if n:
        q['marker']=dict(date=q['date'],time=q['at'][11:19],price=q['price'],side='B' if n>0 else 'S',
                         label=action['action']+'·盘中',temporary=True)
    return q


def monitor_candidates(b):
    with scan_lock:
        if not scan_state.get('wave'):raise ValueError('请先进行波幅筛选')
        rule=scan_state['_rule']
        base=scan_state.get('end')
        candidates=list(scan_state.get('_candidates',{}).values())
    if not b.get('symbols'):return dict(rows=candidates,base=base)
    requested=b['symbols']
    if not isinstance(requested,list) or len(requested)>12:raise ValueError('每组最多监测12只')
    group=[c for c in candidates if c['symbol'] in requested]
    index=wave_index()
    if not index or index[-1]['date']!=base:raise ValueError('候选基准已过期，请重新筛选')
    def check(c):
        try:
            q=fresh_quote(c['symbol'])
            if q['stale'] or q['confirmed'] or q['history'][-2]['date']!=base:
                raise ValueError('等待下一交易日有效行情')
            prior=q['history'][-2]
            if prior['volume']<=0:raise ValueError('昨日成交量缺失')
            info=intraday.entry(q,dict(c,previousVolume=prior['volume']),rule)
            return {**c,**info,'price':q['price'],'at':q['at']}
        except (ValueError,KeyError,IndexError,TypeError,OSError,ArithmeticError):
            return dict(c,action='待核实',reason='行情未更新或日期不齐')
    with ThreadPoolExecutor(max_workers=4) as pool:
        return dict(rows=list(pool.map(check,group)),base=base)


def daily_live_signal(rows,rule,holding,confirmed):
    index=None
    if index_need(rule):
        index=engine.confirmed_bars('sh000300') if confirmed else []
        if not index or index[-1]['date']<rows[-1]['date']:
            try:
                quote=live_quote('sh000300')
                if not quote['stale'] and (not confirmed or quote['confirmed']):
                    index=quote['history']
            except (ValueError,OSError,TypeError,KeyError,IndexError):
                pass
    return engine.holding_signal(rows,rule,holding,index)


def local_close(symbol,clock):
    if symbol in INDEX_CODES or symbol not in read('account.json')['stocks']:
        return None
    rows=engine.confirmed_bars(symbol)
    if not rows:return None
    date=rows[-1]['date']
    stamp=datetime.fromisoformat(date+'T15:00:00+08:00')
    if quote_stale(stamp,clock):return None
    prices=[r['close'] for r in rows]
    return dict(symbol=symbol,name=read('catalog.json')[symbol]['name'],at=stamp.isoformat(),date=date,price=prices[-1],
                previous=prices[-2] if len(rows)>1 else None,pct=engine.change(prices,1),
                history=rows,points=[],session=session(clock),stale=False,confirmed=True,
                is_today=date==clock.date().isoformat(),source='本地收盘日线',
                minute_message='本地收盘日线不含分时数据。',fetched_at=clock.isoformat(timespec='seconds'))


def live_quote(symbol,force=False):
    symbol=symbol if symbol in INDEX_CODES else stock_code(symbol)
    with live_lock:
        mutex=live_symbol_locks.setdefault(symbol,threading.Lock())
    with mutex:
        now=datetime.now().timestamp()
        cached=live_cache.get(symbol)
        clock=datetime.now(ZoneInfo('Asia/Shanghai'))
        phase=session(clock)
        snapshot=local_close(symbol,clock) if phase=='preopen' else None
        if snapshot:
            result=snapshot
        elif (not force and phase=='lunch' and cached and not cached[1]['stale']
              and not quote_stale(datetime.fromisoformat(cached[1]['at']),clock)):
            result=dict(cached[1],session='lunch')
        elif not force and cached and now-cached[0]<8 and session(datetime.fromtimestamp(cached[0],clock.tzinfo))==session(clock):
            result=dict(cached[1])
            if quote_stale(datetime.fromisoformat(result['at']),clock):
                result.update(stale=True,confirmed=False)
        else:
            try:
                result=fresh_quote(symbol)
                if cached and result['at']<cached[1]['at']:
                    raise ValueError('行情时间回退')
                if len(live_cache)>=64:
                    live_cache.pop(next(iter(live_cache)))
                live_cache[symbol]=(now,result)
            except (OSError,ValueError,TypeError,KeyError,IndexError) as exc:
                reason=quote_error(exc)
                result=local_close(symbol,clock) if phase=='closed' else None
                if not result:
                    if not cached:
                        raise ValueError('动态行情暂不可用：'+reason) from None
                    result=dict(cached[1],stale=True,confirmed=False,fetch_message='更新失败：'+reason+'；当前为上次成功获取的行情。')
        if result['stale'] and phase=='closed':
            result=local_close(symbol,clock) or result
        if result['stale']:
            result['session']=phase
            result.setdefault('fetch_message','最近报价为 '+result['at'][:19].replace('T',' ')+
                    ('，尚未取得有效收盘价。' if phase in ('closed','preopen') else '，与当前交易时段不符或已延迟超过 3 分钟。'))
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
    wave=account.get('intraday',{}).get(holding['rule']) if holding else None
    if wave:
        result.update(closing=None,trades=[],current_action=None)
        if result['stale']:
            result['signal_message']='行情过期，波幅监测暂停'
            return result
        if 'cash' not in account:account['cash']=dashboard()['cash']
        return wave_action(dict(result),holding,wave,account)
    # A tick only needs this position. Replaying all holdings here delays the entire list.
    item=None
    if holding:
        cash=account.get('cash')
        if cash is None:
            cash=account['capital']-sum(engine.confirmed_bars(s)[-1]['close']*p['qty']
                                       for s,p in account['stocks'].items() if p['qty'])
        item=engine.position_summary(symbol,holding,engine.confirmed_bars(symbol),account,cash)
    result['closing']=item
    result['trades']=[]  # Historical simulated fills belong to the replay view.
    if symbol in INDEX_CODES:
        result['current_action']=None
        result['signal_message']='指数动态行情'
        return result
    return daily_action(result,account,holding,rule,cash if holding else None,item)


def daily_action(result,account,holding,rule,cash,item):
    symbol=result['symbol']
    result['current_action']=dict(action='样本不足' if rule else '待绑定',n=None,date=result['date'],temporary=not result['confirmed'])
    if rule and not result['stale']:
        if not result['confirmed'] and (result['session'] not in ('trading','lunch') or not result['is_today']):
            result['current_action']=None
            result['signal_message']='尚未取得有效收盘行情，盘中临时提示已隐藏。'
            return result
        result['signal_message']='历史日线不足，暂不生成 B/S 条件提示。'
        sig=daily_live_signal(result['history'],rule,holding,result['confirmed'])
        if sig:
            n=order(sig,result['price'],holding['qty'],cash,account['capital'],200 if symbol.startswith('sh688') else 100,account.get('feeRates'))
            action='待核实' if n is None else engine.action_label(n,holding['qty'])
            if result['confirmed'] and item and not index_need(rule):
                n,action,sig=item['n'],item['action'],item['sig']
            prefix='收盘动作' if result['confirmed'] else '盘中预估'
            result['current_action']=dict(action=action,n=n,sig=sig,date=result['date'],at=result['at'],temporary=not result['confirmed'])
            if n is None:result['signal_message']=sig['reason']
            elif n:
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


class DailyGap(ValueError):
    def __init__(self,missing,rows):
        super().__init__('日线缺少已存交易日 · '+missing[0]['date'])
        self.missing=missing
        self.rows=rows


def check_daily(rows,previous=None):
    """Reject corrupt bars and truncated replacements before changing storage."""
    if len(rows)<30:raise ValueError('未取得完整日线')
    last=''
    for row in rows:
        day=row['date']
        if len(day)!=10 or datetime.fromisoformat(day).date().isoformat()!=day or day<=last:
            raise ValueError('日线日期无效、重复或逆序')
        last=day
        op,close,high,low,volume=(row[k] for k in ('open','close','high','low','volume'))
        if not all(map(math.isfinite,(op,close,high,low,volume))) or volume<0:
            raise ValueError(f'{day} 日线数值或成交量异常')
        if not (0<low<=min(op,close)<=max(op,close)<=high):
            raise ValueError(f'{day} 日线高低价异常')
    if not previous:return
    if last<previous[-1]['date']:raise ValueError('接口数据早于缓存')
    # Full refreshes roll a 640-bar window. Never drop a date inside the overlap.
    if len(rows)<min(len(previous),640):
        raise ValueError(f'日线数量异常减少（{len(previous)} → {len(rows)}）')
    available={r['date'] for r in rows}
    missing=[r for r in previous if r['date']>=rows[0]['date'] and r['date'] not in available]
    if missing:raise DailyGap(missing,rows)


def resolve_scan_gaps(symbol,rows,calendar,warmup,missing):
    # Never overwrite the protected cache or splice prices across adjustment bases.
    before=[r for r in rows if r['date']<calendar[0]]
    start=calendar[0] if not warmup else before[-warmup]['date'] if len(before)>=warmup else rows[0]['date']
    affected={r['date']:r for r in missing if start<=r['date']<=calendar[-1]}
    if not affected:return rows,None
    days=sorted(affected)
    clean=[r for r in rows if r['date'] not in affected]
    halted,continuous=history_evidence.halt_days(DATA,symbol,days,clean,online)
    closed=set(halted+continuous)
    blocked=sorted(closed.intersection(calendar))
    if blocked:return clean,('short','停牌记录覆盖 '+str(len(blocked))+' 日，首日 '+blocked[0])
    pending=sorted(set(days)-closed)
    if not pending:return clean,None
    traded=history_evidence.verified_dates(DATA,symbol,pending,online)
    if online and not symbol.startswith('bj'):
        try:
            for day,op,close,high,low,volume,*_ in sina_adjusted(symbol):
                if day in pending and float(volume)>0:traded.add(day)
        except industries.ERRORS:pass
    positive=[day for day in pending if day in traded or affected[day]['volume']>0]
    if positive:
        return clean,('failed','数据源缺失 · 有成交记录但日线不一致，首日 '+positive[0])
    return clean,('short','零成交量 · 缺口待核实，首日 '+pending[0]+'，未认定为停牌')


def download_daily(symbol,limit=640):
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
            block=query('https://web.ifzq.gtimg.cn/appstock/app/fqkline/get?param='+symbol+',day,,,'+str(limit)+',qfq')['data'][symbol]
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
    for row in rows:
        for key in ('open','close','high','low','volume'):
            row[key]=float(row[key])
    check_daily(rows)
    return rows,name


def fetch_daily(symbol):
    rows,name=download_daily(symbol)
    write_daily(symbol,rows)
    return name


def write_daily(symbol,rows):
    path=DATA/(symbol+'.csv')
    with lock:
        previous=bars(symbol) if path.exists() or symbol in INDEX_CODES else []
        check_daily(rows,previous)
        confirmed=engine.CLOSING_HISTORIES.get(symbol)
        if confirmed and rows[-1]['date']<confirmed[-1]['date']:
            raise ValueError('接口数据早于已确认收盘日')
        buf=io.StringIO();w=csv.DictWriter(buf,fieldnames=rows[0]);w.writeheader();w.writerows(rows)
        save(path,buf.getvalue())
        engine.CLOSING_HISTORIES.pop(symbol,None)


def preview(symbol):
    code = stock_code(symbol)
    account = read('account.json')
    holding = account['stocks'].get(code)
    rule = account['rules'].get(holding['rule']) if holding else None
    if not rule:
        return {'message': '绑定策略后可查看盘中预警'}
    now = datetime.now(ZoneInfo('Asia/Shanghai'))
    day = now.date().isoformat()
    if not is_open_day(now.date()) or now.strftime('%H:%M') < '09:30':
        return {'message': '等待交易时段。操作计划按最近收盘计算。'}
    data = query('https://web.ifzq.gtimg.cn/appstock/app/fqkline/get?param='+code+',day,,,640,qfq')['data'][code]
    raw = data.get('qfqday') or data['day']
    quote = data.get('qt', {}).get(code) or []
    stamp = str(quote[30]) if len(quote) > 30 else ''
    if not re.fullmatch(r'\d{14}', stamp) or stamp[:8] != day.replace('-', '') or raw[-1][0] != day:
        return {'message': '数据源尚无当日有效行情'}
    rows = [dict(date=r[0],close=float(r[2]),high=float(r[3]),low=float(r[4]),volume=float(r[5])) for r in raw]
    price = rows[-1]['close']
    if not math.isfinite(price) or price <= 0 or abs(price-float(quote[3])) > 0.011:
        return {'message': '报价与日线尚未同步'}
    if quote_stale(datetime.strptime(stamp,'%Y%m%d%H%M%S').replace(tzinfo=now.tzinfo),now):
        return {'message':'行情时间过早，暂停预估'}
    confirmed = stamp[8:] >= '150000' and now.hour >= 15
    sig = daily_live_signal(rows,rule,holding,confirmed)
    if sig and sig.get('stage')=='unknown':return {'message':sig['reason']}
    if sig is None:
        return {'message': '历史不足，暂无法计算信号'}
    state = dashboard()
    n = order(sig,price,holding['qty'],state['cash'],account['capital'],200 if code.startswith('sh688') else 100,account.get('feeRates'))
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
        account.pop('stockOrder',None)
        account['cash'] = account['capital']
    if 'cache' in choices and scan_state.get('status')=='扫描中':
        raise ValueError('请先停止市场扫描再清理缓存')
    store('account.json', account)
    clear_insight(purge=True)
    if 'stocks' in choices:
        for name in (CLOSE_FILE,'industry-map.json','industry-quotes.json'):
            (DATA/name).unlink(missing_ok=True)
    if 'cache' in choices:
        keep = set(account['stocks']) | set(INDEX_CODES) | {s for s,v in catalog.items() if v['sector']=='指数'}
        store('catalog.json', {s:v for s,v in catalog.items() if s in keep})
        store('funds.json', {s:v for s,v in read('funds.json').items() if s in keep})
        (DATA/market_trends.FILE).unlink(missing_ok=True)
        for folder in ('daily-cache','events-trades'):
            for cache in (DATA/folder).glob('*.json'):
                code=cache.stem.split('-',1)[0]
                if re.fullmatch(r'(sh|sz|bj)\d{6}',code) and code not in keep:
                    cache.unlink(missing_ok=True)
        (DATA/'screen-progress.json').unlink(missing_ok=True)
        scan_state.clear()
        for cache in (DATA/'financial-cache').glob('*.json'):
            if cache.stem not in keep:
                cache.unlink(missing_ok=True)
        for path in DATA.glob('*.csv'):
            if path.stem not in keep and re.fullmatch(r'(sh|sz|bj)\d{6}', path.stem):
                path.unlink(missing_ok=True)
    return {'ok': True}


def cash_price(symbol):
    clock=datetime.now(ZoneInfo('Asia/Shanghai'))
    candidates=[]
    for cache in (quote_cache,live_cache):
        entry=cache.get(symbol)
        if not entry:continue
        _,q=entry
        if q.get('stale') or not q.get('at') or not q.get('price'):continue
        stamp=datetime.fromisoformat(q['at'])
        if 0<q['price'] and math.isfinite(q['price']) and stamp<=clock and not quote_stale(stamp,clock):
            candidates.append((stamp,q['price']))
    return max(candidates)[1] if candidates else engine.confirmed_bars(symbol)[-1]['close']


def update(path, b):
    acct=read('account.json',for_update=True); cat=read('catalog.json')
    if path=='/api/initialize':
        return initialize(b, acct, cat)
    if path=='/api/stock-order':
        order=b['symbols']
        if order is None:
            acct.pop('stockOrder',None)
        elif (not isinstance(order,list) or len(order)!=len(acct['stocks'])
              or not all(isinstance(s,str) for s in order) or set(order)!=set(acct['stocks'])):
            raise ValueError('股票列表已变动，请刷新后重新排序')
        else:
            acct['stockOrder']=order
    elif path=='/api/watch':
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
            if rule and rule not in acct['rules'] and not (intraday.ENABLED and rule in acct.get('intraday',{})):raise ValueError('策略不存在')
            if s not in cat:
                ensure_symbol(s, cat)
            if b.get('remove'):
                if qty or acct['stocks'].get(s,{}).get('qty'):raise ValueError('请先将实际持仓更新为零')
                acct['stocks'].pop(s,None)
            else:
                old=acct['stocks'].get(s,{}).get('rule')
                if not rule and not intraday.ENABLED and old in acct.get('intraday',{}) and b.get('keepPaused'):
                    rule=old
                position=dict(qty=qty,cost=cost,rule=rule)
                date=b.get('buyDate',acct['stocks'].get(s,{}).get('buyDate'))
                if qty and date:
                    if datetime.strptime(date,'%Y-%m-%d').date().isoformat()!=date or date>datetime.now(ZoneInfo('Asia/Shanghai')).date().isoformat():
                        raise ValueError('买入日期无效或晚于今天')
                    position['buyDate']=date
                if not qty:
                    prior=acct['stocks'].get(s,{})
                    exited=b.get('lastExitDate',prior.get('lastExitDate'))
                    if prior.get('qty') and not exited:
                        exited=datetime.now(ZoneInfo('Asia/Shanghai')).date().isoformat()
                    if exited:
                        if datetime.strptime(exited,'%Y-%m-%d').date().isoformat()!=exited or exited>datetime.now(ZoneInfo('Asia/Shanghai')).date().isoformat():
                            raise ValueError('清仓日期无效或晚于今天')
                        if prior.get('buyDate') and exited<prior['buyDate']:raise ValueError('清仓日期早于本轮买入日')
                        position['lastExitDate']=exited
                acct['stocks'][s]=position
        if capital!=acct['capital'] or 'cash' not in acct:
            acct['cash']=capital-sum(cash_price(k)*v['qty'] for k,v in acct['stocks'].items() if v['qty'])
        elif s and qty!=old_quantities.get(s,0):
            acct['cash']-=(qty-old_quantities.get(s,0))*cash_price(s)
        acct['capital']=capital
    elif path=='/api/batch-rule':
        symbols=b.get('symbols')
        rule=b.get('rule')
        if not isinstance(symbols,list) or not symbols or any(not isinstance(s,str) or s not in acct['stocks'] for s in symbols):
            raise ValueError('股票列表已变动，请刷新后重试')
        if not isinstance(rule,str) or (rule and rule not in acct['rules'] and not (intraday.ENABLED and rule in acct.get('intraday',{}))):
            raise ValueError('策略不存在')
        for s in symbols:
            acct['stocks'][s]['rule']=rule
    elif path=='/api/rule':
        name=str(b['name']).strip()
        if not name or len(name)>32:raise ValueError('策略名称限 1 至 32 字')
        if name in acct['rules'] and (b.get('saveAs') or name in engine.default_account()['rules']):raise ValueError('请另存为新的策略名称')
        if b.get('kind')==intraday.DEFAULT['kind']:
            if not intraday.ENABLED:raise ValueError('当前仅支持日线策略')
            if name in acct['rules'] or name in acct.get('intraday',{}):raise ValueError('请另存为新的策略名称')
            acct.setdefault('intraday',{})[name]=intraday.validate({k:v for k,v in b.items() if k!='name'},number)
            store('account.json',acct)
            return {'ok':True}
        if name in acct.get('intraday',{}):raise ValueError('策略名称已使用')
        if b.get('kind')=='combo':
            rule=normalize(b,number)
        else:
            rule=dict(fast=number(b['fast'],2,100,True),slow=number(b['slow'],3,200,True),weight=number(b['weight'],1,100),stop=number(b['stop'],1,80))
            rule.update(holding_limit(b,number))
            if rule['fast']>=rule['slow']:raise ValueError('短均线必须短于长均线')
        if name in acct['rules'] and rule!=acct['rules'][name] and any(p['rule']==name for p in acct['stocks'].values()):raise ValueError('这套策略已绑定持仓，请另存为新名称')
        acct['rules'][name]=rule
    else:raise ValueError('未知操作')
    if 'stockOrder' in acct and path in ('/api/account','/api/watch'):
        stocks=acct['stocks']
        order=[s for s in acct['stockOrder'] if s in stocks]
        known=set(order)
        acct['stockOrder']=order+[s for s in stocks if s not in known]
    cfg=models.current()
    if cfg.get('holdingInsight') is True and insight_key(cfg,read('account.json'))!=insight_key(cfg,acct):
        clear_insight()
    store('account.json',acct)
    return {'ok':True}


def generate_strategy(b):
    source=str(b.get('source','')).strip()
    if not 10<=len(source)<=8000:raise ValueError('请提供10至8000字的策略描述或粘贴材料')
    cfg=models.current()
    if not cfg['enabled']:raise ValueError('请先在设置中配置大模型')
    if research_dialog.blocked(source):raise ValueError('请只提供股票交易策略的规则或说明。')
    return parse_draft(models.chat(cfg,draft_messages(source)),number)


def test_strategy_draft(b):
    rule=validate_rule(b.get('rule'),number)
    if rule['kind']==intraday.DEFAULT['kind']:raise ValueError('盘中策略需要历史分钟数据，暂不支持日线回测')
    symbol=stock_code(b.get('symbol',''))
    account=read('account.json')
    if symbol not in account['stocks']:raise ValueError('请选择已添加的股票进行草稿回测')
    period=period_value(b.get('days','2y'))
    history,count,short=period_history(symbol,bars(symbol),period,lookback(rule))
    idx,warning=replay_calendar(history[-count:],period,index_need(rule),symbol)
    report=formal_replay(history,count,rule,account['capital'],200 if symbol.startswith('sh688') else 100,list(idx.values()),account.get('feeRates'))
    start=history[-count]['open'];end=history[-1]['close']
    return {**{k:report[k] for k in ('total','gross','fees','slippage','drawdown','count','win','begin','end','days','holdout','holdoutDays','holdoutBegin','holdoutTrades')},
            'buy_hold':round((end/start-1)*100,2),'calendar_warning':warning,'benchmark_note':'本股区间首日开盘至末日收盘价格涨跌，未计交易费用','short':short}


def stock_cost_context(account,item,live):
    rates=engine.normalize_fees(account.get('feeRates') or engine.DEFAULT_FEES)
    fresh=live and not live.get('stale') and live.get('price') and live.get('at')
    cost=item.get('cost')
    plans={}
    closing=engine.trade_estimate(item['price'],item['n'],rates,cost)
    if closing:plans['closing_plan']=closing
    if fresh:
        action=live.get('current_action') or {}
        latest=engine.trade_estimate(live['price'],action.get('n'),rates,cost)
        if latest:plans['latest_plan']=dict(latest,at=live['at'],temporary=action.get('temporary'))
    if item['qty']>0:
        price,at=(live['price'],live['at']) if fresh else (item['price'],item['date'])
        sale=engine.trade_estimate(price,-item['qty'],rates,cost)
        if sale:plans['hypothetical_full_sale']=dict(sale,at=at)
    return dict(feeRates=rates,feeSource='账户设置' if account.get('feeRates') else '系统默认',
                feeUnits='commission 双向佣金、transfer 双向过户费、stamp 卖出印花税均为万分之。minimum 每笔最低佣金（元），slippage 单边滑点（%）。',
                estimates=plans,estimateBasis='各方案独立，金额为元。fee 为税费合计，fill 为含滑点成交价，slippage 为滑点金额。closing_plan 对应历史收盘，latest_plan 对应有效新报价。hypothetical_full_sale 仅假设一次卖完。卖出按录入的每股成本计盈亏，不重复加买入费用。break_even_quote 为该笔股数扣费后保本所需的最低卖出报价（向上取到分），买入方案仅计算新增股数。')


def stock_research_context(state,item):
    rule=state['account']['rules'].get(item['rule'])
    context={k:v for k,v in item.items() if k not in ('history','trades')}
    context.update(generated_at=datetime.now(ZoneInfo('Asia/Shanghai')).isoformat(timespec='seconds'),
                   bound_rule=rule or state['account'].get('intraday',{}).get(item['rule']),position_rule_meaning='weight为入场后目标仓位；reduced为减仓后仓位上限，均非买卖比例。n为增减股数，qty+n为计划调整后股数；不会自动成交。',closing_action={k:item[k] for k in ('date','price','sig','action','n')},warnings=[])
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
    context.update(stock_cost_context(state['account'],item,live))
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


def research_stock(symbol,names,question):
    # A public comparison never adds a watchlist entry or includes the user's position.
    result=dict(symbol=symbol,name=names.get(symbol,symbol))
    try:
        q=live_quote(symbol)
        result.update({k:q[k] for k in ('name','price','pct','at','stale','confirmed','session') if q.get(k) is not None})
        rows=q.get('history',[])
    except industries.ERRORS:
        try:rows=engine.confirmed_bars(symbol)
        except industries.ERRORS:rows=[]
        result['stale']=True
        if rows:result.update(price=rows[-1]['close'],at=rows[-1]['date'])
        else:result['warning']='没有可核验的行情'
    closes=[r['close'] for r in rows]
    for n in (5,20,60):
        if len(closes)>=n:result['ma'+str(n)]=round(sum(closes[-n:])/n,3)
        if len(closes)>n and closes[-n-1]>0:result[f'change_{n}d_pct']=round(100*(closes[-1]/closes[-n-1]-1),2)
    try:
        financial=financial_data(symbol,cached_only=not re.search('财报|基本面|营收|利润|业绩|现金流|盈利能力',question))
        if financial:result['financial']={k:financial[k] for k in ('latest','analysis','stale')}
    except industries.ERRORS:pass
    return result


def research_scope(topic,names,question,account):
    context={}
    if topic.rules:
        context['rules']={k:account['rules'][k] for k in topic.rules if k in account['rules']}
    if topic.symbols:
        with ThreadPoolExecutor(max_workers=4) as pool:
            context['stocks']=list(pool.map(lambda s:research_stock(s,names,question),topic.symbols))
    if topic.market or topic.portfolio:
        clock=datetime.now(ZoneInfo('Asia/Shanghai'))
        try:
            m,warnings=research_market_snapshot()
            m=attach_industry(m,clock,[],True)
        except industries.ERRORS:
            m=dict(stocks={})
            warnings=['市场快照暂不可用']
        context['market']={k:m[k] for k in ('at','up','flat','down','sizes','median','amount') if k in m}
        boards=m.get('boards',[])
        context['market'].update(leaders=boards[:5],laggards=boards[-5:],warnings=warnings)
        if topic.market:
            try:context['market']['indices']=download_quotes(list(INDEX_CODES))
            except industries.ERRORS:warnings.append('指数行情未更新')
            flows=market_trends.flows(m)
            if flows:
                ranked=sorted(flows,key=flows.get,reverse=True)
                context['market']['同花顺行业净流入亿元']=dict(at=m['industry']['at'],values={k:flows[k] for k in ranked[:5]+ranked[-5:]})
            if m.get('at') and not warnings:
                try:
                    history,_=market_trends.compare(observe_market(m),m,market_trends.summary(m),{},None)
                    if history:context['market']['history']=history
                except industries.ERRORS:pass
        if topic.portfolio:
            context['portfolio']=portfolio_evidence(account,m,clock) or '当前没有持仓'
    return context


def research_topic(question,prior,current):
    catalog=industries.read_cache(DATA/'catalog.json')
    names=dict(industries.read_cache(DATA/'overview.json').get('stocks',{}))
    if not names and online and re.search('哪只更强|哪个更强|走势对比|比较.*和',question):
        try:names.update(snapshot().get('stocks',{}))
        except industries.ERRORS:pass
    names.update({s:v['name'] for s,v in catalog.items() if s not in INDEX_CODES and v.get('name')})
    account=read('account.json') if (DATA/'account.json').exists() else dict(stocks={},rules={})
    topic=research_dialog.resolve(question,names,account['rules'],prior,current,stock_code)
    return topic,names,account


def analyze(b):
    cfg=models.current()
    page=b.get('page','stocks')
    question=str(b['question'])[:1500].strip()
    if not question:raise ValueError('请输入问题')
    token=b.get('conversation')
    topic=research_dialog.Topic()
    turns=[]
    current=b.get('symbol') if page=='stocks' else None
    system=RESEARCH_SYSTEM
    extra=False
    if research_dialog.blocked(question):
        return dict(mode='范围提示',answer=research_dialog.REFUSAL)
    if cfg['enabled']:
        prior,turns=research_dialog.restore(token,cfg)
        topic,names,account=research_topic(question,prior,current)
        if not research_dialog.in_scope(question,topic,turns,names,page):
            return dict(mode='范围提示',answer=research_dialog.REFUSAL)
        if topic.portfolio and not cfg.get('holdingInsight'):
            return dict(mode='持仓权限',answer='请先在系统设置中勾选「允许 AI 分析持仓」并保存，再询问整个组合。')
        extra=bool(topic.market or topic.portfolio or topic.rules or topic.symbols)
        if topic.symbols==(current,) and not (topic.market or topic.portfolio):extra=False
        if page=='strategy' and (topic.rules and not topic.symbols or re.search('回测|模拟成交|胜率|回撤',question)):
            extra=False
            topic=research_dialog.Topic()
    if not extra and page not in ('screen','settings'):
        d=dashboard(); sym=b.get('symbol'); item=next((x for x in d['items'] if x['symbol']==sym),None)
    if extra:
        context=research_scope(topic,names,question,account)
        system=STOCK_SYSTEM if topic.symbols else RESEARCH_SYSTEM
    elif page=='settings':
        summary='设置页可管理策略、配置模型和初始化数据。'
        context={
            '页面':'设置',
            '模型配置':'选择接口预设，填写基础地址、模型 ID 和密钥。本机接口支持 HTTP，也可免密钥。测试连接只发送测试文本，保存后启用新配置。',
            '策略管理':'可查看规则、新建组合策略或使用任意日线策略作为模板另存。回测和信号由本机规则计算。',
            '数据初始化':'可分别清空持仓、自选和绑定，或清理闲置行情、财报及全市场回测缓存。保留总资产、策略、模型配置和基准指数。',
            '提示':'无法查看用户配置或代替用户执行操作。不要索取密钥。'}
    elif page=='screen':
        titles={'entries':'最新收盘新增入场','tails':'末段收益','leaders':'历史收益'}
        mode=b.get('mode') if b.get('mode') in titles else 'leaders'
        title=titles[mode]
        fields=('rule','days','minCount','maxDD','excludeST','minHoldout')
        filters={k:b.get('filters',{}).get(k) for k in fields}
        with scan_lock:
            snapshot=dict(scan_state)
            candidates=list(scan_state.get('_candidates',{}).values())[:10]
        params={k:snapshot.get(k) for k in fields} if snapshot else filters
        context=dict(周期单位='y 为自然年，m 为自然月，数字为交易日',榜单=title,页面筛选=filters,策略规则=snapshot.get('_rule') or read('account.json')['rules'].get(params['rule']),
                     扫描={k:snapshot[k] for k in (*fields,'status','begin','end','effectiveDays','valid','total','done','failed','short') if k in snapshot},
                     榜单数据=snapshot.get(mode,[])[:10],
                     说明='收益、最大回撤和胜率单位为百分比。末段收益为最后约30%交易日独立回测的净收益，holdoutTrades为0时表示无成交。新增入场表示前一日未满足而本次收盘满足入场条件。未完成时仅有部分排名。页面筛选如有变化，以扫描参数为准。')
        summary=f"{title} · {params['rule']} · {params['days']} · {snapshot.get('status','尚未扫描')}，当前榜单 {len(context['榜单数据'])} 只。"
        if snapshot.get('wave'):
            context=dict(策略规则=snapshot['_rule'],扫描=context['扫描'],候选样本=candidates,
                         说明='仅按收盘数据过滤，未核实盘中突破，无历史成交或收益。',过滤说明=snapshot.get('filterNote'))
            summary=f"{params['rule']} · {snapshot['status']}，入选 {snapshot.get('matched',0)} 只。"+snapshot.get('filterNote','')
    elif page=='market':
        m=read('overview.json') if (DATA/'overview.json').exists() else {}
        refresh_warnings=[]
        if cfg['enabled']:
            try:m,refresh_warnings=research_market_snapshot()
            except (OSError,ValueError,TypeError,KeyError):refresh_warnings=['市场快照未更新，使用缓存。']
        context={k:v for k,v in m.items() if k not in ('stocks','boards','moves')}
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
        report=b.get('result')
        context={'rules':d['account']['rules'],'result':report}
        summary='回测以收盘数据判断目标仓位，次日开盘模拟调整。胜率只统计已经完全平仓的交易周期。'
        if b.get('batchId') or b.get('scanId'):
            symbol=stock_code(b['symbol'])
            source='选股' if b.get('scanId') else '批量回测'
            lookup=scan_replay_data if b.get('scanId') else batch_replay_data
            account,_,index,days=lookup(b.get('scanId') or b.get('batchId'),symbol,period_value(b['days']))
            selected=b.get('rule')
            if selected not in account['rules'] or not isinstance(report,dict):
                raise ValueError('请选择'+source+'快照中的有效策略后再提问')
            context=dict(source=source+'快照，按原任务规则和费率解读',symbol=symbol,
                         begin=index[-days]['date'],end=index[-1]['date'],rules={selected:account['rules'][selected]},
                         result=dict(report,feeRates=account.get('feeRates') or engine.DEFAULT_FEES))
            summary='当前解读基于'+source+'快照。'+summary
        elif isinstance(report,dict) and report.get('step') in (1,5):
            context['rules']=d['account'].get('intraday',{})
            summary='分钟回测仅覆盖实际连续数据。按分钟线收盘确认突破、下一根开盘模拟买入，T+1 起检查退出。'
        elif isinstance(report,dict) and b.get('rule') and isinstance(b.get('ruleConfig'),dict):
            context['rules']={b['rule']:b['ruleConfig']}
    elif item:
        system=STOCK_SYSTEM
        context=stock_research_context(d,item) if cfg['enabled'] else {k:v for k,v in item.items() if k not in ('history','trades')}
        if topic.rules:context['rules']={k:d['account']['rules'][k] for k in topic.rules if k in d['account']['rules']}
        summary=f"{item['name']}截至 {item['date']} 收于 {item['price']} 元，持仓 {item['qty']} 股。"
        if item['rule'] in d['account'].get('intraday',{}):
            signal=context.get('live',{}).get('current_action') or {}
            summary+=f"已绑定{item['rule']}，{signal.get('action','请查看盘中监测')}。"
        else:summary+=f"已绑定{item['rule']}，规则动作是{item['action']}，建议变动 {item['n']} 股。" if item['rule'] else '尚未绑定策略，可先在单股复盘页回测，再为这只股票设置规则。'
        financial=financial_data(item['symbol'],cached_only=True)
        if financial:
            context['financialAnalysis']={k:financial[k] for k in ('latest','analysis','warnings','fetched_at','sources','scope','stale')}
            summary+=' 财报截至 '+financial['latest']['date']+'：'+financial['analysis']['summary']
    else:context={};summary='请先添加股票。'
    if not cfg['enabled']:
        return dict(mode='本地数据摘要',answer=summary)
    if models.current()!=cfg:raise ValueError('模型配置已变更，请重新打开研究助手')
    messages=[{'role':'system','content':research_dialog.SCOPE_SYSTEM+'\n'+system+'\n'+research_dialog.SYSTEM}]
    for ask,reply in turns:
        messages.extend([dict(role='user',content=ask),dict(role='assistant',content=reply)])
    messages.append(dict(role='user',content=json.dumps(context,ensure_ascii=False)+'\n'+question))
    answer=models.chat(cfg,messages)
    answer=re.sub(r'<think>.*?(?:</think>|$)','',answer,flags=re.I|re.S).strip()
    if not answer:raise ValueError('未取得模型的最终回答，请重试')
    if '[OUT_OF_SCOPE]' in answer or answer==research_dialog.REFUSAL or research_dialog.blocked(answer):
        return dict(mode='范围提示',answer=research_dialog.REFUSAL)
    token=research_dialog.remember(token,cfg,topic,turns,question,answer)
    return dict(mode='模型解读',answer=answer,conversation=token)


scan_lock = threading.Lock()
scan_state = {}
stop_scan = threading.Event()


refresh_lock=threading.Lock()
refresh_jobs={}


def shared_refresh(key,work):
    # Concurrent tabs share one in-flight fetch, including its failure.
    with refresh_lock:
        job=refresh_jobs.get(key)
        start=job is None
        if start:
            job=refresh_jobs[key]=Future()
    if not start:return job.result()
    try:
        result=work()
        job.set_result(result)
        return result
    except BaseException as exc:
        job.set_exception(exc)
        raise
    finally:
        with refresh_lock:refresh_jobs.pop(key,None)


def snapshot(force=False):
    path=DATA/'overview.json'
    if not force and path.exists():return read(path.name)
    def fetch():
        overview=market_snapshot(query)
        with lock:store(path.name,overview)
        return overview
    return shared_refresh('overview',fetch)


def holding_comparisons(data,held):
    if not held:return []
    ext=data.get('industry',{})
    catalog=read('catalog.json')
    mapped=industries.sector_map(DATA)
    sectors={b['name']:b['day'] for b in data.get('boards',[])}
    sizes={b['name']:b['day'] for b in data.get('sizes',[])}
    aliases={'家用电器':'家电行业','银行':'金融行业','非银金融':'金融行业','医药生物':'生物制药','食品饮料':'食品行业'}
    rows=[]
    for symbol in held:
        stock=catalog.get(symbol,{})
        sector=stock.get('sector')
        day,size=data.get('moves',{}).get(symbol,(None,None))
        row=dict(symbol=symbol,name=stock.get('name') or data['stocks'].get(symbol) or symbol,day=day,size=size)
        if day is not None:
            name=mapped.get(symbol) or ext.get('groups',{}).get(symbol)
            board=ext.get('rows',{}).get(name)
            if board:
                label,base=name+'（同花顺）',board['day']
                row.update(industry=name,industry_pct=base,flow_yi=board['flow'],flow_at=ext['at'])
            elif sector in sectors:
                label,base=sector if sector.endswith('行业') else sector+'行业',sectors[sector]
            elif data.get('boardSource')!='同花顺' and aliases.get(sector) in sectors:
                group=aliases[sector]
                label,base=group,sectors[group]
                if sector!='家用电器':
                    row['proxy']=True
                    label+='（宽行业参考）'
            elif size in sizes:
                label,base=size+'股',sizes[size]
            else:
                label,base='市场中位数',data.get('median')
            if base is not None:row.update(label=label,gap=round(day-base,2))
        rows.append(row)
    return rows


def overview_data(manual=False,auto=False):
    data=snapshot(manual)
    cfg=models.current()
    enabled=cfg['enabled']
    account=read('account.json') if enabled else {}
    held=[s for s,v in account.get('stocks',{}).items() if v['qty']>0] if enabled else []
    legacy=bool(held and 'moves' not in data and data.get('sizes'))
    if (auto or legacy) and not manual:
        now=datetime.now(ZoneInfo('Asia/Shanghai'))
        try:
            at=datetime.fromisoformat(data['at'])
            if at.tzinfo is None:at=at.replace(tzinfo=now.tzinfo)
            age=(now-at).total_seconds()
            due=legacy or age>=180 or age< -60 or session(at)!=session(now)
        except (KeyError,ValueError,TypeError):
            due=True
        if due:
            try:data=snapshot(True)
            except (OSError,ValueError,TypeError,KeyError,IndexError):
                data=dict(data,stale=True)
    clock=datetime.now(ZoneInfo('Asia/Shanghai'))
    data=attach_industry(data,clock,list(read('account.json')['stocks']),True)
    observe_market(data)
    result=dict(data)
    ext=result.pop('industry',{})
    if ext:
        result['flows']=list(ext['rows'].values())
        result['flowTotal']=ext['count']
        result['flowAt']=ext['at']
    result['flowPending']=industries.gate.locked()
    result['flowChecked']=bool(ext.get('done'))
    result['coverage']=len(result.pop('stocks'))
    result.pop('moves',None)
    result['modelEnabled']=enabled
    result['savedInsight']=current_insight(cfg,account) if enabled else None
    result['hasHistory']=enabled and (DATA/ARCHIVE).exists()
    result['holdingInsight']=enabled and cfg.get('holdingInsight') is True
    result['holdings']=holding_comparisons(data,held)
    return result


CLOSE_FILE='close-update.local.json'
online=False
industry_attempt={}


def industry_progress(account):
    symbols=set(account['stocks'])
    return dict(total=len(symbols),matched=len(symbols.intersection(industries.sector_map(DATA))))


def close_status():
    return industries.read_cache(DATA/CLOSE_FILE)


def update_tail(symbol,target):
    try:
        old=bars(symbol)
    except (OSError,ValueError,KeyError):old=[]
    if old and old[-1]['date']>=target:return True
    if len(old)>=30 and not symbol.startswith('bj'):
        try:
            recent,_=download_daily(symbol,limit=40)
            check_daily(recent)
            overlap={r['date']:r for r in recent}
            if (recent[-1]['date']==target and all(r['date'] in overlap and
                    all(abs(overlap[r['date']][key]-r[key])<.0001 for key in ('open','close','high','low','volume'))
                    for r in old[-3:])):
                rows=old+[r for r in recent if r['date']>old[-1]['date']]
                if all(a['date']<b['date'] for a,b in zip(rows,rows[1:])):
                    write_daily(symbol,rows[-max(640,len(old)):])
                    return True
        except industries.ERRORS:pass
    if not refresh_one(symbol):return False
    return bars(symbol)[-1]['date']==target


def run_close(clock,catch_up=False,mode=None):
    if is_open_day(clock.date()) and clock.strftime('%H:%M')>=('15:00' if mode else '15:10'):
        target=clock.date().isoformat()
    elif catch_up and (not is_open_day(clock.date()) or clock.hour<15):
        target=previous_weekday(clock.date()).isoformat()
    else:return
    with maintenance:
        symbols=list(read('account.json')['stocks'])
        if not symbols and not mode:return
        daily=symbols+['sh000001','sh000300']
        state=close_status()
        # A retry belongs to the last displayed sync job, even across the close.
        if mode=='retry' and state.get('date'):target=state['date']
        if state.get('date')!=target:
            state=dict(date=target,attempts=0,reports=[],complete=[])
        if state.get('status')=='已完成':state['attempts']=0
        if not mode and (state['attempts']>=3 or clock.timestamp()<state.get('next',0)):return
        if mode in ('force','check'):
            state.update(complete=[],reports=[],attempts=0)
        if mode=='retry':
            pending=[s for s in daily if s in state.get('missing',[])]
            funds=[s for s in symbols if s in state.get('missingReports',[])]
        else:
            pending=[s for s in daily if s not in state['complete']]
            funds=[s for s in symbols if s not in state['reports']]
        if not pending and not funds:return state
        def safe(fn,s):
            try:return fn(s)
            except industries.ERRORS:return False
        def daily_task(s):
            if mode=='force':return refresh_one(s) and bars(s)[-1]['date']>=target
            return update_tail(s,target)
        def report_task(s):
            path=DATA/'financial-cache'/(s+'.json')
            if mode not in ('force','retry') and path.exists() and datetime.fromtimestamp(path.stat().st_mtime,clock.tzinfo).date().isoformat()>=target:
                view=financial_data(s,cached_only=True)
                if view and not view['stale']:return True
            return refresh_fund(s)
        state.update(status='更新中',total=len(daily)+len(symbols))
        store(CLOSE_FILE,state)
        with ThreadPoolExecutor(max_workers=4) as pool:
            for tasks,key,fn in [(pending,'complete',daily_task),(funds,'reports',report_task)]:
                results=list(pool.map(lambda s:safe(fn,s),tasks))
                state[key].extend(s for s,ok in zip(tasks,results) if ok)
        missing=[s for s in daily if s not in state['complete']]
        missing_reports=[s for s in symbols if s not in state['reports']]
        state['attempts']+=1
        failed=bool(missing or missing_reports)
        state.update(status='待重试' if failed and state['attempts']<3 else '部分失败' if failed else '已完成',
                     missing=missing,missingReports=missing_reports,updated=clock.isoformat(),
                     next=clock.timestamp()+900 if failed else 0)
        store(CLOSE_FILE,state)
        return state


def industry_period(clock):
    day,label,half=insight_period(clock)
    return f'{day}/{label}/{half}'


def industry_data(clock,symbols,refresh=False):
    period=industry_period(clock)
    data=industries.read_cache(DATA/'industry-quotes.json')
    codes=industries.read_cache(DATA/'industry-directory.json')
    try:
        stamp=datetime.fromisoformat(data['at'])
        age=(clock-stamp).total_seconds()
        if (data['period']!=period or industries.quote_period(stamp)!=period or age< -60
                or not industries.valid_quotes(data,codes)):data={}
    except industries.ERRORS:data={}
    live=session(clock)=='trading'
    if online and refresh:
        quote_due=industries.quote_period(clock)==period and (not data or live and age>=1800)
        mapping_due=bool(set(symbols)-industries.sector_map(DATA).keys())
        now=clock.timestamp()
        if quote_due or mapping_due:
            key=('quotes',period) if quote_due else ('mapping',tuple(sorted(symbols)))
            if now-industry_attempt.get(key,0)>180 and not industries.gate.locked():
                for k,t in list(industry_attempt.items()):
                    if now-t>180:industry_attempt.pop(k,None)
                industry_attempt[key]=now
                industries.request_refresh(DATA,symbols,period if quote_due else None)
    if live and data and age>2100:return {}
    return data


def attach_industry(m,clock,symbols,refresh=False):
    ext=industry_data(clock,symbols,refresh)
    rows=ext.get('rows',{})
    if not rows or len(rows)!=ext['count'] or industry_period(clock)!=ext['period']:return m
    if industry_period(datetime.fromisoformat(m['at']))!=ext['period']:return m
    result=dict(m,industry=ext)
    result['boards']=sorted(rows.values(),key=lambda x:-x['day'])
    result['boardSource']='同花顺'
    return result


def collect_market_close(clock):
    # At most one fresh market download per close, reusing an existing close if available.
    day=clock.date().isoformat()
    m=industries.read_cache(DATA/'overview.json')
    if not (m.get('at','').startswith(day) and m['at'][11:16]>='15:00'):
        m=snapshot(True)
    m=attach_industry(m,clock,[],True)
    observe_market(m)
    return bool(m.get('industry'))


def service_tasks():
    checked=None
    close_attempts={}
    while True:
        clock=datetime.now(ZoneInfo('Asia/Shanghai'))
        try:
            check_key=(clock.date(),clock.hour>=15)
            if checked!=check_key:
                new_day=checked is None or checked[0]!=clock.date()
                checked=check_key
                with scan_lock:
                    pending_review=scan_state.get('status')=='已完成' and bool(scan_state.get('_errors'))
                if pending_review:
                    history_evidence.records(DATA,'continuous',True)
                    with scan_lock:review_saved_failures(scan_state)
                if new_day:
                    try:update_calendar(DATA,clock.date())
                    except industries.ERRORS:pass
            run_close(clock,catch_up=True)
            account=read('account.json')
            symbols=list(account['stocks'])
            if symbols and not industries.gate.locked() and (
                    session(clock)=='closed' and clock.hour>=15 and is_open_day(clock.date())
                    or industry_progress(account)['matched']<len(symbols)):
                industry_data(clock,symbols,True)
            if online and is_open_day(clock.date()) and clock.strftime('%H:%M')>='15:10':
                day=clock.date()
                attempts,due=close_attempts.get(day,(0,0))
                if attempts<3 and clock.timestamp()>=due:
                    close_attempts={day:(attempts+1,clock.timestamp()+300)}
                    if collect_market_close(clock):close_attempts[day]=(3,0)
        except Exception as exc:
            print('收盘任务未完成',type(exc).__name__,flush=True)
        time.sleep(60)


def refresh_stocks(mode):
    if mode not in ('check','retry','force'):raise ValueError('未知更新方式')
    state=run_close(datetime.now(ZoneInfo('Asia/Shanghai')),catch_up=True,mode=mode)
    failures=len(state.get('missing',[]))+len(state.get('missingReports',[]))
    return dict(message=f'{failures} 项未同步，已保留可用缓存' if failures else '日线与财报已检查完成')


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


def history_error(exc):
    if getattr(exc,'code',None):return f'返回 HTTP {exc.code}'
    if isinstance(exc,TimeoutError):return '请求超时'
    return '连接失败' if isinstance(exc,OSError) else '数据校验失败'


class HistoryNotes(list):
    def __init__(self):
        super().__init__()
        self.invalid_price=False
        self.inconclusive=False


def save_research_cache(path,series,original,source):
    # Compare again under the writer lock: another job may have extended it.
    with lock:
        digest=recent_digest(original)
        end=original[-1]['date']
        try:
            old=json.loads(path.read_bytes())
            previous=old['history']
            if old['end']>end or (previous and (previous[0]['date']<series[0]['date'] or len(previous)>len(series))):
                if old['end']==end and old['recent']==digest and previous[-1]['date']==end:
                    return previous
                return series
        except (OSError,ValueError,TypeError,IndexError,KeyError):pass
        path.parent.mkdir(exist_ok=True)
        save(path,json.dumps(dict(source=source,basis='整段前复权，未跨源拼接',end=end,recent=digest,history=series),separators=(',',':')))
    return series


def research_history_fallback(symbol,original,sufficient,cancel=None,notes=None):
    """Replace the complete research series; never splice adjustment providers."""
    end=original[-1]['date'];cache=DATA/'daily-cache'/(symbol+'-research.json')
    def valid(rows):
        return bool(rows and rows[-1]['date']==end and abs(rows[-1]['close']-original[-1]['close'])<=.021)
    best=None;source=None
    try:
        saved=json.loads(cache.read_bytes())
        if saved.get('end')==end and saved.get('recent')==recent_digest(original) and valid(saved['history']):
            if sufficient(saved['history']):return saved['history']
    except (OSError,ValueError,TypeError,KeyError,IndexError):pass
    sources={'sina':'新浪','eastmoney':'东方财富'}
    if notes is not None and symbol.startswith(('sh','sz')) and symbol not in INDEX_CODES:
        sources['ths']='同花顺'
    for provider,label in sources.items():
        if cancel and cancel.is_set():break
        try:
            if provider=='sina':
                # Sina rejects datalen above its supported limit; 1970 covers ~8 years.
                raw=sina_adjusted(symbol,1970)
            elif provider=='ths':
                raw=ths_history.adjusted(symbol)
            else:
                secid=('1.' if symbol.startswith('sh') else '0.')+symbol[2:]
                data=query('https://push2his.eastmoney.com/api/qt/stock/kline/get?secid='+secid+'&fields1=f1,f2,f3,f4,f5,f6&fields2=f51,f52,f53,f54,f55,f56&klt=101&fqt=1&end='+end.replace('-','')+'&lmt=4000')['data']
                raw=[line.split(',') for line in data['klines']]
            rows=[];last='';boundary=None
            for r in raw:
                date=r[0];datetime.fromisoformat(date)
                if date> end:continue
                if date<=last:raise ValueError('备用历史日期重复或逆序')
                last=date
                vals=list(map(float,r[1:6]))
                if len(vals)!=5 or not all(map(math.isfinite,vals)) or vals[4]<0:raise ValueError('备用历史含无效数字')
                if min(vals[:4])<=0:
                    boundary=date
                    rows=[]  # Preserve only the positive contiguous suffix.
                    continue
                if vals[2]<max(vals[0],vals[1]) or vals[3]>min(vals[0],vals[1]):raise ValueError('备用历史高低价异常')
                if provider=='eastmoney':vals[4]*=100
                rows.append(dict(date=date,**dict(zip(('open','close','high','low','volume'),vals))))
            if notes is not None and boundary:
                notes.append(f'{label} {boundary} 前复权价格出现零或负值，只能使用之后的连续日线')
            if not valid(rows):
                if isinstance(notes,HistoryNotes):notes.inconclusive=True
                if notes is not None:
                    notes.append(label+('无有效日线' if not rows else '仅更新至 '+rows[-1]['date'] if rows[-1]['date']!=end else '末日收盘价不一致'))
                continue
            if provider=='ths' and (len(rows)<3 or any(a['date']!=b['date'] or abs(a['close']-b['close'])>.021
                                                    for a,b in zip(rows[-3:],original[-3:]))):
                if isinstance(notes,HistoryNotes):notes.inconclusive=True
                notes.append('同花顺最近三个交易日与本地行情不一致')
                continue
            if sufficient(rows):
                best,source=rows,provider
                break
            if isinstance(notes,HistoryNotes) and boundary:notes.invalid_price=True
            if best is None or len(rows)>len(best):best,source=rows,provider
            if notes is not None and not boundary:notes.append(f'{label}仅提供 {len(rows)} 根有效日线')
        except (OSError,ValueError,TypeError,KeyError,IndexError,OverflowError,AttributeError) as exc:
            if isinstance(notes,HistoryNotes):notes.inconclusive=True
            if notes is not None:notes.append(label+history_error(exc))
            continue
    if best:
        stored=save_research_cache(cache,best,original,source)
        return best if sufficient(best) and not sufficient(stored) else stored
    return None


def with_prior_bars(symbol,history,required,cutoff=None,cancel=None,_refresh=True,strict=False,notes=None):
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
                    save_research_cache(research_cache,joined,original,saved.get('source'))
                return joined
            if saved.get('end')==original[-1]['date'] and saved.get('recent')==recent_digest(original) and sufficient(candidate):
                return candidate
    except (OSError,ValueError,TypeError,KeyError,IndexError):pass
    cached_length=len(history)
    listed=history_evidence.records(DATA,'listing',False).get(symbol[2:]) if notes is not None else None
    source='新浪' if symbol.startswith('bj') else '腾讯'
    fetch_failed=False
    for _ in range(6):
        if listed==history[0]['date']:return history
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
                    return with_prior_bars(symbol,recent,required,cutoff,cancel,_refresh=False,strict=strict,notes=notes)
            if not joined or len(joined)<=len(history):
                if notes is not None:
                    notes.append(source+('未返回更早的有效日线' if not page or joined else '重叠日的日期、价格或成交量不一致'))
                fetch_failed=joined is None
                break
            history=joined
            if len(page)<640 or symbol.startswith('bj'):
                break
        except (OSError,ValueError,KeyError,IndexError,TypeError) as exc:
            if isinstance(notes,HistoryNotes):notes.inconclusive=True
            if notes is not None:notes.append(source+history_error(exc))
            fetch_failed=True
            break
    if (fetch_failed or notes is not None) and listed!=history[0]['date'] and not sufficient(history) and not (cancel and cancel.is_set()):
        fallback=research_history_fallback(symbol,original,sufficient,cancel,notes=notes)
        if fallback and sufficient(fallback):return fallback
        if strict and not (cancel and cancel.is_set()):
            raise ValueError('历史补取失败或复权数据无法衔接')
        if fallback and len(fallback)>len(history):return fallback
    if len(history)>cached_length:
        with lock:
            cache.parent.mkdir(exist_ok=True)
            # Retain overlap for incremental updates as the recent window rolls.
            prefix=history[:len(history)-len(original)+min(260,len(original))]
            try:old=json.loads(cache.read_bytes())
            except (OSError,ValueError):old=[]
            if not (isinstance(old,list) and old and isinstance(old[0],dict) and
                    (old[0].get('date','9999')<prefix[0]['date'] or len(old)>len(prefix))):
                save(cache,json.dumps(prefix,separators=(',',':')))
    return history


def period_history(symbol,rows,period,warmup=0,partial=False,cancel=None,notes=None):
    if not rows:
        raise ValueError('暂无历史行情，请先更新数据')
    if isinstance(period,int):
        return with_prior_bars(symbol,rows,period+warmup,cancel=cancel,notes=notes),period,False
    cutoff=cutoff_date(rows[-1]['date'],period)
    history=with_prior_bars(symbol,rows,warmup,cutoff,cancel=cancel,notes=notes)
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
    history,count,short=period_history(symbol,rows,period,max(210,lookback(rule) if rule else 0),True)
    count=min(count,len(history))
    trades=[]
    if rule:
        lot=200 if symbol.startswith('sh688') else 100
        market={}
        if index_need(rule):
            idx,_=replay_calendar(history,period,index_need(rule))
            market=engine.market_flags(list(idx.values()),rule.get('marketDays'))
        series=Series(history,{k:v['close'] for k,v in idx.items()}) if relative(rule) else None
        try:trades=replay(history,rule,account['capital'],lot,market=market,rates=account.get('feeRates'),series=series)['trades']
        except ValueError:
            if not relative(rule):raise
    return dict(history=history,days=count,short=short,trades=trades,begin=history[-count]['date'],end=history[-1]['date'])


def calendar_gap(rows,calendar):
    dates=[r['date'] for r in rows]
    if dates==calendar:return ''
    available=set(dates)
    missing=[day for day in calendar if day not in available]
    return '交易日不齐'+('：缺少'+str(len(missing))+'个基准交易日，首个 '+missing[0] if missing else '：区间或日期顺序与基准不一致')


def gap_reason(symbol,history,calendar,warmup=0,probe=True,blockers=None):
    return history_evidence.diagnose(DATA,symbol,history,calendar,warmup,online,probe,blockers)


def replay_calendar(rows,period,warmup=0,symbol=None):
    # Single-stock research can still use actual trading bars across suspensions.
    try:
        index,count,_=period_history('sh000300',bars('sh000300'),period,warmup)
        idx={r['date']:r for r in index}
        calendar=[r['date'] for r in index[-count:]]
        warning=calendar_gap(rows,calendar) if len(index)>=count else '基准历史不足'
        if warning and symbol and len(index)>=count:
            warning=gap_reason(symbol,rows,calendar) or warning
    except (OSError,ValueError,KeyError,IndexError,TypeError):
        idx,warning={},'无法校验基准交易日'
    return idx,(warning+'。本次按个股有效日线计算，不可与严格对齐的批量结果直接比较。' if warning else '')


def formal_replay(history,days,rule,capital,lot,index=None,rates=None,series=None):
    needed=lookback(rule)
    if len(history)<days+needed:
        raise ValueError(f'预热需 {needed} 日，已有 {max(0,len(history)-days)} 日' if len(history)>=days else f'正式区间需 {days} 日，已有 {len(history)} 日')
    rows=history[-days:]
    market={}
    if rule.get('marketDays'):
        market=index if isinstance(index,dict) else engine.market_flags(index if index is not None else bars('sh000300'),rule['marketDays'])
        for row in history[-days-1:]:
            if row['date'] not in market:
                raise ValueError('沪深300均线数据不足或日期未对齐，首个缺口 '+row['date'])
    if series is None:
        idx=index if isinstance(index,list) else bars('sh000300') if relative(rule) else []
        series=Series(history,{r['date']:r['close'] for r in idx})
    if relative(rule) and any(r['date'] not in series.index for r in history[-days-needed:]):
        raise ValueError('相对强弱缺少同日沪深300数据')
    report=replay(rows,rule,capital,lot,series=series,warmup=history[:-days],market=market,rates=rates)
    cut=days*7//10
    tail=replay(rows[cut:],rule,capital,lot,series=series,warmup=history[:cut-days],market=market,rates=rates)
    report.update(holdout=tail['total'],holdoutTrades=len(tail['trades']),holdoutDays=tail['days'],holdoutBegin=tail['begin'])
    return report


def scan_item(symbol, name, history, days, rule, capital,index=None,rates=None):
    item=dict(symbol=symbol,name=name,days=days,date=history[-1]['date'],begin=history[-days]['date'] if len(history)>=days else None)
    lot = 200 if symbol.startswith('sh688') else 100
    try:
        full=formal_replay(history,days,rule,capital,lot,index,rates)
    except ValueError as exc:
        return dict(item,days=0,reason=str(exc))
    def effective(decision,bars):
        if decision and (rule.get("kind")=="combo" or any(decision.get(k) for k in ("risk","timed","blocked"))):return decision
        return signal(bars,rule)
    sig=effective(full['lastDecision'],history)
    if 'stage' in sig:
        label = {'entry':'触发入场条件','reduce':'触发减仓条件','exit':'触发清仓条件','hold':'维持股数'}[sig['stage']]
    else:
        label = f"目标仓位 {sig['fraction']*100:g}%"
    if sig.get('blocked') or sig.get('risk'):label=sig['reason']
    previous=effective(full['priorDecision'],history[:-1]) if len(history)>lookback(rule) else None
    def entering(value):
        return value['stage']=='entry' if 'stage' in value else value['fraction']>0
    return dict(item,newEntry=bool(previous and entering(sig) and not entering(previous)),signalLabel=label,total=full['total'],
                gross=full['gross'],fees=full['fees'],slippage=full['slippage'],feeRates=full['feeRates'],drawdown=full['drawdown'],count=full['count'],
                holdout=full['holdout'],holdoutDays=full['holdoutDays'],holdoutBegin=full['holdoutBegin'],
                holdoutTrades=full['holdoutTrades'],warmup=full['warmup'],end=full['end'],win=full['win'],trades=len(full['trades']),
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
        try:previous=json.loads(path.read_bytes())
        except (OSError,ValueError):previous=[]
        check_daily(rows,previous)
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


def confirmed_scan_limit(symbol,calendar,warmup,history,allow_fetch=False):
    """Only verified structural limits can take a failed request out of retry."""
    if not calendar:return ''
    listed=history_evidence.records(DATA,'listing',allow_fetch).get(symbol[2:])
    if listed and (not history or listed<=history[0]['date']):
        if listed>calendar[0]:return '上市时间不足 · '+listed+' 上市'
        if history and history[0]['date']==listed and sum(r['date']<calendar[0] for r in history)<warmup:
            return '上市后预热不足 · '+listed+' 上市'
    # Without bars, only a verified halt on the required cutoff explains a missing endpoint.
    if not history or history[-1]['date']<calendar[-1]:
        day=calendar[-1]
        halted,continuous=history_evidence.halt_days(DATA,symbol,[day],history,allow_fetch)
        if halted:return '停牌记录覆盖 1 日，首日 '+day
        if continuous:return '连续停牌 · 覆盖截止日 '+day
    return ''


def add_short_issue(state,issue):
    state['_short']=(state.get('_short',[])+[issue])[-5:]
    counts=state.setdefault('gapCounts',{})
    for tag in ('上市时间不足','停牌记录覆盖','连续停牌','数据源缺失','缺口待核实','预热不足'):
        if tag in issue['reason']:counts[tag]=counts.get(tag,0)+1


def review_saved_failures(state):
    # Rebuild the retry list in memory. Keep the original dates, progress and ranking.
    calendar=state.get('_calendar')
    if not calendar or state.get('wave') or state.get('_pending') or state.get('status')!='已完成':return
    for symbol,issue in list(state['_errors'].items()):
        if not re.fullmatch(r'(?:sh|sz|bj)[0-9]{6}',symbol):continue
        try:
            history=json.loads((DATA/'daily-cache'/(symbol+'.json')).read_bytes())
            history=[row for row in history if row['date']<=calendar[-1]]
        except industries.ERRORS:history=[]
        try:
            reason=confirmed_scan_limit(symbol,calendar,state.get('warmup',0),history)
        except industries.ERRORS:continue
        if not reason:continue
        del state['_errors'][symbol]
        state['failed']-=1
        state['short']+=1
        add_short_issue(state,dict(issue,kind='short',reason=reason))


def recover_ranked_bars(state):
    # Legacy checkpoints have no frozen prices. Only offer locally verified replays.
    if state.get('wave') or state.get('scanId') or not state.get('_calendar') or not state.get('feeRates'):return
    try:
        calendar=state['_calendar']
        days=len(calendar)
        rule=state['_rule']
        n=rule.get('marketDays',0)
        index=[r for r in bars('sh000300') if r['date']<=calendar[-1]][-days-n:]
        if len(index)!=days+n or calendar_gap(index[-days:],calendar):return
        if n and engine.market_flags(index,n)!=state.get('_index'):return
        ranked={x['symbol']:x for key in ('leaders','entries','tails') for x in state.get(key,[])}
    except industries.ERRORS:return
    payloads={}
    for symbol,item in ranked.items():
        try:
            history=json.loads((DATA/'daily-cache'/(symbol+'.json')).read_bytes())
            history=[r for r in history if r['date']<=calendar[-1]][-days-max(210,lookback(rule)):]
            if calendar_gap(history[-days:],calendar) or any(r['volume']<=0 for r in history[-days-lookback(rule):]):continue
            check_daily(history)
            actual=scan_item(symbol,item['name'],history,days,rule,state['_capital'],index,state['feeRates'])
            if all(actual[k]==item[k] for k in ('begin','end','total','fees','holdout','win','count','trades','drawdown','slippage')):
                payloads[symbol]=pack_scan_bars(history)
        except industries.ERRORS:continue
    if payloads:
        state.update(scanId=os.urandom(12).hex(),_replays=payloads,_benchmark=index,recovered=True)


def restore_scan():
    path=DATA/'screen-progress.json'
    if not path.exists():return
    try:
        saved=json.loads(path.read_bytes())
        if not isinstance(saved,dict) or not all(k in saved for k in ('_rule','_capital','days','_errors','status')):
            raise ValueError()
        if saved.get('wave') and not intraday.ENABLED:return
        if saved['status']=='扫描中':
            saved.update(status='已中断',phase='服务重启，已恢复最近断点')
        review_saved_failures(saved)
        recover_ranked_bars(saved)
        scan_state.clear()
        scan_state.update(saved)
    except (ValueError,OSError):
        scan_state['saveError']='断点无法读取，请重新开始'


def scan_view():
    s=scan_state
    view={k:v for k,v in s.items() if not k.startswith('_')}
    mapped=industries.sector_map(DATA)
    for key in ('leaders','entries','tails'):
        if key in view:
            view[key]=[dict(r,sector=mapped.get(r.get('symbol')),canReplay=r.get('symbol') in s.get('_replays',{})) for r in view[key]]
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
            if rule.get('kind')==intraday.DEFAULT['kind'] and 'ST' in name.upper():return 'valid',None
            try:history=market_history(symbol,calendar[-1])
            except DailyGap as conflict:
                if rule.get('kind')==intraday.DEFAULT['kind']:raise
                history=[r for r in conflict.rows if r['date']<=calendar[-1]]
                history,issue=resolve_scan_gaps(symbol,history,calendar,warmup,conflict.missing)
                if issue:return issue
            except (ValueError,OSError):
                if rule.get('kind')!=intraday.DEFAULT['kind']:
                    reason=confirmed_scan_limit(symbol,calendar,warmup,[],online)
                    if reason:return 'short',reason
                raise
            if rule.get('kind')==intraday.DEFAULT['kind']:
                base,why=intraday.setup(history,name,scan_state['_index'],rule,lambda date: session_amount(symbol,date))
                return 'valid',dict(base,symbol=symbol,name=name) if base else None
            if len(history)<days+warmup or history[0]['date']>calendar[0]:
                reason=confirmed_scan_limit(symbol,calendar,warmup,history,online)
                if reason:return 'short',reason
            try:history=with_prior_bars(symbol,history,days+warmup,cancel=stop_scan,strict=True)
            except ValueError:
                # A known suspension inside the actual coverage already rules out strict ranking.
                covered=[day for day in calendar if history and day>=history[0]['date']]
                if covered and calendar_gap(history[-len(covered):],covered):
                    blockers=set()
                    reason=gap_reason(symbol,history,covered,probe=False,blockers=blockers)
                    if blockers:return 'short',reason
                raise
            if stop_scan.is_set():return None
            zero=[r for r in history[-days-warmup:] if r.get('volume')==0]
            if zero:
                history,issue=resolve_scan_gaps(symbol,history,calendar,warmup,zero)
                if issue:return issue
            if len(history)<days+warmup or calendar_gap(history[-days:],calendar):
                blockers=set()
                gap=gap_reason(symbol,history,calendar,warmup,probe=False,blockers=blockers)
                if not blockers and '数据源缺失' in gap:return 'failed',gap
                return 'short',gap or '预热不足'
            item=scan_item(symbol,name,history,days,rule,capital,scan_state.get('_benchmark') if relative(rule) else scan_state.get('_index'),scan_state.get('feeRates'))
            if 'reason' in item:return 'short',item['reason']
            if scan_state.get('scanId'):item['_bars']=history[-days-max(210,warmup):]
            return 'valid',item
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
        else:add_short_issue(s,issue)
        return
    if s.get('wave'):
        if value:
            s['_candidates'][symbol]=value
            s['matched']=len(s['_candidates'])
        return
    history=value.pop('_bars',None)
    if (s.get('excludeST') and 'ST' in name.upper() or value['count']<s.get('minCount',0)
            or value['drawdown']>s.get('maxDD',100)):return
    traded=bool(value.get('holdoutTrades')) and value.get('holdout') is not None
    if s.get('minHoldout') is not None and (not traded or value['holdout']<s['minHoldout']):return
    # Older checkpoints only retained two rankings. A partial third one would be misleading.
    for group,include in [('entries',value.get('newEntry')),('leaders',value['trades']),('tails',traded and 'tails' in s)]:
        if include:
            metric='holdout' if group=='tails' else 'total'
            s[group]=sorted(s[group]+[value],key=lambda x:(-x[metric],x['drawdown'],x.get('symbol','')))[:10]

    if history:
        ranked={r['symbol'] for key in ('leaders','entries','tails') for r in s.get(key,[])}
        if symbol in ranked:
            snapshots=s.setdefault('_replays',{})
            snapshots[symbol]=pack_scan_bars(history)
            for dropped in snapshots.keys()-ranked:del snapshots[dropped]


def pack_scan_bars(rows):
    data=json.dumps(rows,separators=(',',':')).encode()
    return base64.b64encode(zlib.compress(data,1)).decode('ascii')


def scan_replay_data(scan_id,symbol,period):
    with scan_lock:
        state=scan_state
        if not scan_id or scan_id!=state.get('scanId') or period!=state.get('days'):
            raise ValueError('选股任务已变化，请返回选股榜重新打开')
        payload=state.get('_replays',{}).get(symbol)
        if not payload:raise ValueError('该股票已不在快照中，请返回选股榜或按最新数据回测')
        account=dict(recovered=state.get('recovered',False),capital=state['_capital'],rules={state['rule']:state['_rule']},feeRates=state['feeRates'])
        index=state['_benchmark']
        days=state['effectiveDays']
    return account,json.loads(zlib.decompress(base64.b64decode(payload))),index,days


def market_worker(rule,capital,days):
    s=scan_state
    started=time.monotonic()
    try:
        if '_calendar' not in s:
            path=DATA/'overview.json'
            universe=None
            with scan_lock:s.update(phase='补取沪深300基准日线')
            if stop_scan.is_set():return
            try:index=wave_daily_index() if s.get('wave') else download_daily('sh000300')[0]
            except (OSError,ValueError,TypeError,KeyError,IndexError):
                index=bars('sh000300')
                with scan_lock:s['cachedIndex']=True
            if s.get('wave') and s.get('cachedIndex'):raise ValueError('无法核对沪深300日期，请重新筛选')
            if s.get('wave'):
                count=rule['indexDays']
                if not intraday.environment(index,rule):
                    with scan_lock:s.update(filterNote=f"沪深300未高于{count}日均线，本轮无候选",total=0)
                    universe={}
            else:index,count,_=period_history('sh000300',index,days,index_need(rule),cancel=stop_scan)
            if universe is None:
                universe=snapshot(not path.exists() or datetime.now().timestamp()-path.stat().st_mtime>86400)['stocks']
                if not universe:raise ValueError('市场名单为空')
                with scan_lock:s.update(total=len(universe))
            calendar=[r['date'] for r in index[-count:]]
            if not count or len(calendar)<count:raise ValueError('基准日线不足')
            with scan_lock:
                if s.get('wave'):s['_index']=index[-count:]
                elif rule.get('marketDays'):
                    if len(index)<count+rule['marketDays']:raise ValueError('沪深300均线预热不足，请缩短区间')
                    s['_index']=engine.market_flags(index[-count-rule['marketDays']:],rule['marketDays'])
                if s.get('scanId'):s['_benchmark']=index[-count-index_need(rule):]
                s.update(_pending=dict(universe),_calendar=calendar,_errors={},_short=[],
                         end=calendar[-1],begin=calendar[0],warmup=0 if s.get('wave') else lookback(rule),effectiveDays=count)
                save_scan()
        with scan_lock:
            tasks=list(s['_pending'].items())
            s.update(_active={},roundDone=0,roundTotal=len(tasks),phase='重试失败股票' if s.get('_retry') else '筛选波幅收缩与成交额' if s.get('wave') else '读取缓存、补取日线并回测')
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
            if action=='resume' and '_calendar' not in s:s.pop('cachedIndex',None)
            if action=='start':
                account=read('account.json')
                wave=account.get('intraday',{}).get(b['rule'])
                rule=wave or account['rules'][b['rule']]
                new=dict(rule=b['rule'],days=wave['indexDays'] if wave else period_value(b['days']),done=0,total=0,valid=0,failed=0,
                         short=0,leaders=[],entries=[],tails=[],
                         minHoldout=None if b.get('minHoldout') in (None,'') else number(b['minHoldout'],-100,math.inf),
                         minCount=number(b.get('minCount',0),0,3000,True),
                         maxDD=number(b.get('maxDD',100),0,100),excludeST=bool(b.get('excludeST')),
                         _rule=rule,_capital=account['capital'],feeRates=account.get('feeRates',engine.DEFAULT_FEES),_errors={},_short=[])
                if wave:new.update(wave=True,_candidates={},matched=0)
                else:new.update(scanId=os.urandom(12).hex(),_replays={})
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
        match=re.fullmatch(r'((?:sh|sz|bj)\d{6})(-prior|-research|-m[15])?',path.stem)
        if not match:continue
        group='history' if match[2] in ('-prior','-research') else 'recent'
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
        step=number(b.get('step',5),1,5,True)
        if step not in (1,5):raise ValueError('请选择1分钟或5分钟')
        return dict(symbols=list(dict.fromkeys(symbols)),account=account,catalog=industries.cover_catalog(DATA,catalog),step=step)


def batch_worker(snapshot,period,symbols,cancel,phase,emit):
    account=snapshot['account'];catalog=snapshot['catalog'];stocks=account['stocks']
    bound=[]
    for symbol in symbols:
        rule=stocks[symbol]['rule']
        if rule in account.get('intraday',{}):
            if cancel.is_set():break
            item=dict(symbol=symbol,name=catalog[symbol]['name'],rule=rule,step=snapshot.get('step',5))
            phase(f"核对 {item['step']} 分钟行情并回测",item['name'])
            try:
                report=wave_test(item,snapshot)
                item.update({key:report[key] for key in ('total','drawdown','win','count','begin','end','days','warning','open_qty')})
                item.update(date=report['end'],signalLabel='持仓' if report['open_qty'] else '空仓')
            except (OSError,ValueError,TypeError,KeyError,IndexError,ArithmeticError) as exc:
                item['reason']=str(exc)[:240] or '分钟回测失败'
            emit(item)
            continue
        if not account['rules'].get(rule):emit(dict(symbol=symbol,name=catalog[symbol]['name'],rule=rule,skipped=True,reason='未绑定策略，已跳过'))
        else:bound.append(symbol)
    if not bound or cancel.is_set():return
    calendar=None;days=None;index_error=None
    if cancel.is_set():return
    try:
        phase('读取或补取沪深300基准历史')
        if 'benchmark' not in snapshot:
            warm=max(index_need(account['rules'][stocks[s]['rule']]) for s in bound)
            index,days,_=period_history('sh000300',bars('sh000300'),period,warm,cancel=cancel)
            if len(index)<days+warm:raise ValueError('基准区间不足')
            snapshot['benchmark']=(index[-days-warm:],days)
        index,days=snapshot['benchmark']
        calendar=[r['date'] for r in index[-days:]]
    except (OSError,ValueError,TypeError,KeyError,IndexError) as exc:index_error=str(exc)[:220]
    for symbol in bound:
        if cancel.is_set():break
        name=catalog[symbol]['name'];binding=stocks[symbol]['rule'];rule=account['rules'][binding]
        item=dict(symbol=symbol,name=name,rule=binding)
        try:
            if index_error:raise ValueError('基准历史不可用：'+index_error)
            phase('读取或补取个股历史（含预热）',name)
            recent=bars(symbol)
            recent=[r for r in recent if r['date']<=calendar[-1]]
            notes=HistoryNotes()
            history=with_prior_bars(symbol,recent,days+lookback(rule),cancel=cancel,notes=notes)
            if cancel.is_set():break
            if len(history)<days+lookback(rule) or calendar_gap(history[-days:],calendar):
                phase('核对上市日期、停复牌及原始行情',name)
                blockers=set()
                reason=gap_reason(symbol,history,calendar,lookback(rule),blockers=blockers) or '预热不足'
                if notes.invalid_price and len(history)<days+lookback(rule):
                    reason+='；前复权出现非正价格，连续有效日线不足'
                    if not notes.inconclusive:blockers.add('adjustment')
                item['retryable']=not blockers
                if notes and not blockers:item['sourceNotes']=list(dict.fromkeys(notes))
                raise ValueError(reason)
            phase('计算收益与末段回测',name)
            row=dict(scan_item(symbol,name,history,days,rule,account['capital'],index,account.get('feeRates')),rule=binding)
            if not row.get('reason'):
                # Freeze just the replay window and indicator seed, never the mutable CSV.
                seed=max(210,max(map(lookback,account['rules'].values())))
                payload=json.dumps(history[-days-seed:],separators=(',',':')).encode()
                snapshot.setdefault('replays',{})[symbol]=zlib.compress(payload,1)
        except (OSError,ValueError,TypeError,KeyError,IndexError,ArithmeticError) as exc:row=dict(item,reason=str(exc)[:240] or '历史行情获取失败')
        if row.get('reason'):row.setdefault('retryable',True)
        row['sector']=catalog[symbol].get('sector')
        emit(row)



def batch_replay_data(job_id,symbol,period):
    with batch_jobs.lock:
        job=batch_jobs.jobs.get(job_id)
        if not job or job['days']!=period:raise ValueError('批量记录已失效，请重新开始回测')
        snap=job['_snapshot']
        payload=snap.get('replays',{}).get(symbol)
        if not payload:raise ValueError('该股票没有已完成的批量日线结果')
        index,days=snap['benchmark']
    return snap['account'],json.loads(zlib.decompress(payload)),index,days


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
    warm=max(map(index_need,account['rules'].values()),default=0)
    index,days,_=period_history('sh000300',bars('sh000300'),period,warm)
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
            return dict(item,reason=gap_reason(symbol,history,calendar,lookback(rule)) or '基准区间不足')
        return dict(scan_item(symbol,name,history,days,rule,account['capital'],index,account.get('feeRates')),rule=binding)
    with ThreadPoolExecutor(max_workers=4) as pool:
        return sorted(pool.map(evaluate,dict.fromkeys(symbols)),key=lambda item:-item.get('total',-math.inf))


minute_guard=threading.Lock()


def wave_test(b,snapshot=None):
    symbol=stock_code(b['symbol'])
    step=number(b.get('step',5),1,5,True)
    limit=number(b.get('limit',0),0,500,True)
    if step not in (1,5):raise ValueError('请选择1分钟或5分钟')
    with lock:
        account=snapshot['account'] if snapshot else read('account.json')
        rule=account.get('intraday',{}).get(b['rule'])
        if not rule:raise ValueError('盘中策略不存在')
        name=snapshot['catalog'][symbol]['name'] if snapshot else read('catalog.json').get(symbol,{}).get('name')
        if not name:
            name=read('overview.json').get('stocks',{}).get(symbol) if (DATA/'overview.json').exists() else None
        if not name:raise ValueError('请先添加该股或更新市场名单')
        index=engine.confirmed_bars('sh000300')
        history=engine.confirmed_bars(symbol) if (DATA/(symbol+'.csv')).exists() else []
    path=DATA/'daily-cache'/f'{symbol}-m{step}.json'
    now=datetime.now(ZoneInfo('Asia/Shanghai'))
    today=now.date().isoformat()
    def closed(day):return day<today or day==today and now.hour>=15
    stamp=today+('-pm' if now.hour>=15 else '-am')
    warning=[]
    with minute_guard:
        try:
            cache=json.loads(path.read_bytes())
            minutes=cache['minutes']
            if not isinstance(minutes,dict) or not minutes:raise ValueError()
        except (OSError,KeyError,TypeError,ValueError):
            cache={};minutes={}
        source='本地缓存'
        lagging=minutes and index and max(minutes)<index[-1]['date']
        if cache.get('stamp')!=stamp or b.get('refresh') or (lagging and time.time()-path.stat().st_mtime>300):
            try:
                fresh,source=wave_replay.fetch(symbol,step,query)
                complete={date:rows for date,rows in fresh.items() if closed(date)}
                if not complete:raise ValueError('暂无已收盘的分钟行情')
                minutes.update(complete)
                minutes={date:minutes[date] for date in sorted(minutes)[-640:]}
                path.parent.mkdir(exist_ok=True)
                save(path,json.dumps(dict(stamp=stamp,source=source,minutes=minutes),separators=(',',':')))
            except (OSError,ValueError,KeyError,TypeError,IndexError) as exc:
                if not minutes:raise ValueError('未获取到完整分钟数据，请切换粒度或稍后重试') from exc
                source='本地缓存'
                warning.append('分钟更新失败，沿用本地缓存')
        if source=='本地缓存':source+=' · '+cache.get('source','')
    end=max(minutes)
    if not index or index[-1]['date']<end:
        try:index=wave_index()
        except (OSError,ValueError,KeyError,TypeError,IndexError):warning.append('指数更新失败')
    if not history or history[-1]['date']<end:
        try:history=market_history(symbol,end)
        except (OSError,ValueError,KeyError,TypeError,IndexError):warning.append('个股日线更新失败')
    if not history or not index:raise ValueError('请先更新个股与沪深300日线')
    common=min(end,index[-1]['date'],history[-1]['date'])
    if common<max(end,index[-1]['date'],history[-1]['date']):warning.append('行情截止日不一致，已取共同区间')
    index=[row for row in index if row['date']<=common and closed(row['date'])]
    result=wave_replay.replay(history,index,minutes,rule,name,account['capital'],
                              200 if symbol.startswith('sh688') else 100,step,limit,account.get('feeRates'))
    if result['warning']:warning.append(result['warning']+'，仅计算其后连续区间')
    if limit and result['days']<limit:warning.append(f'不足所选的 {limit} 日')
    result.update(source=source,warning=' · '.join(warning),rule=b['rule'],symbol=symbol)
    return result


def dispatch(path, b):
    if path=='/api/fees':
        rates=engine.normalize_fees(b)
        with lock:
            account=json.loads((DATA/'account.json').read_bytes())
            account['feeRates']=rates
            store('account.json',account)
        return dict(feeRates=rates)
    if not intraday.ENABLED and path in ('/api/wave/test','/api/screen/monitor'):
        raise ValueError('当前仅支持日线策略')
    if path=='/api/wave/test':return wave_test(b)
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
    if path=='/api/refresh':
        mode=b.get('mode','check')
        return shared_refresh('stocks-'+str(mode),lambda:refresh_stocks(mode))
    if path in ('/api/test','/api/compare','/api/account','/api/watch','/api/strategy/draft/test'):
        with maintenance:return dispatch_request(path,b)
    return dispatch_request(path,b)


INDEX_CODES=('sh000001','sz399001','sz399006','sh000300','sh000905','sh000852')

def index_histories(refresh):
    path=DATA/'indices.json'
    cache=read(path.name) if path.exists() else {}
    def accept(symbol,rows):
        if not rows:return
        try:check_daily(rows,cache.get(symbol))
        except (ValueError,TypeError,KeyError,IndexError):return
        cache[symbol]=rows
    for symbol in ('sh000001','sh000300'):
        accept(symbol,bars(symbol))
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
                accept(symbol,rows)
        with lock:
            latest=read(path.name) if path.exists() else {}
            for symbol,previous in latest.items():
                try:check_daily(cache.get(symbol,[]),previous)
                except (ValueError,TypeError,KeyError,IndexError):cache[symbol]=previous
            store(path.name,cache)
    return cache


def dispatch_request(path, b):
    if path=='/api/screen/monitor':return monitor_candidates(b)
    if path.startswith('/api/batch/'):
        return batch_request(path.rsplit('/',1)[-1],b)
    if path=='/api/strategy/draft':return generate_strategy(b)
    if path=='/api/strategy/draft/test':return test_strategy_draft(b)
    if path=='/api/market/quotes':return list_quotes(list(INDEX_CODES),market=True)
    if path=='/api/prices':return list_quotes(b.get('symbols',[]),prices_only=True)
    if path=='/api/quotes':return list_quotes(b.get('symbols',[]))
    if path=='/api/market/insight':
        # Old tabs may still poll. Only an explicit button action can invoke the model.
        if b.get('manual') is not True:return dict(enabled=False)
        return shared_refresh('market-insight',lambda:market_insight(manual=True))
    if path=='/api/live':return live_quote(b['symbol'],force=b.get('retry') is True)
    if path=='/api/fundamentals':return financial_data(b['symbol'],b.get('refresh',False))
    if path=='/api/history':return chart_history(b)
    if path=='/api/indices':return index_histories(b.get('refresh',False))
    if path=='/api/overview':
        return overview_data(b.get('refresh',False),b.get('auto',False))
    if path in ('/api/screen/start','/api/screen/status','/api/screen/stop','/api/screen/resume','/api/screen/retry'):
        return market_scan(path,b)
    if path=='/api/scan':return scan_strategy(b)
    if path=='/api/preview':return preview(b['symbol'])
    if path=='/api/market/history':return close_history()
    if path=='/api/close/status':
        return dict(close_status(),holidays=sorted(HOLIDAYS),industryProgress=industry_progress(read('account.json')))
    if path=='/api/settings':
        return models.public(models.current())
    if path=='/api/settings/clear':
        with lock:
            clear_insight(purge=True)
            return models.persist(dict(enabled=False,base='https://api.openai.com/v1',model='gpt-4o-mini',key=''))
    if path=='/api/settings/save':
        with lock:
            cfg=models.candidate(b)
            old=models.current()
            if cfg!=old:clear_insight(purge=old.get('holdingInsight') is True and not cfg.get('holdingInsight'))
            return models.persist(cfg)
    if path=='/api/settings/check':
        candidate=models.candidate(b)
        if not candidate['enabled']:raise ValueError('测试远程模型连接需要填写 API 密钥')
        models.chat(candidate,[{'role':'user','content':'请回复 OK。'}])
        return {'message':'连接成功，模型已返回文本。'}
    if path=='/api/ask':result=analyze(b)
    elif path in ('/api/test','/api/compare'):
        s=stock_code(b['symbol'])
        period=period_value(b['days'])
        job_id=b.get('batchId') if path=='/api/compare' else None
        scan_id=b.get('scanId') if path=='/api/compare' else None
        if scan_id:
            a,history,index,days=scan_replay_data(scan_id,s,period)
        elif job_id:
            a,history,index,days=batch_replay_data(job_id,s,period)
        else:
            with lock:
                a=read('account.json');cat=read('catalog.json')
                cached=DATA/'daily-cache'/(s+'.json')
                use_scan=b.get('screen') and cached.exists()
                if s not in cat and not use_scan and not (b.get('screen') and b.get('latest')):ensure_symbol(s,cat)
            if b.get('screen') and b.get('latest'):
                rows=download_daily(s)[0]
                if rows[-1]['date']<str(b.get('minDate','')):raise ValueError('最新行情早于选股截止日，请稍后重试')
            else:rows=json.loads(cached.read_bytes()) if use_scan else bars(s)
        rules=a['rules'] if path=='/api/compare' else {b['rule']:a['rules'][b['rule']]}
        if not rules:raise ValueError('暂无可回测的日线策略')
        needs=list(map(lookback,rules.values()))
        notes=[]
        short=False
        if not (job_id or scan_id):
            history,days,short=period_history(s,rows,period,max(needs),partial=True,notes=notes)
        if short or len(history)<days+min(needs):
            first,end=history[0]['date'],history[-1]['date']
            listed=history_evidence.records(DATA,'listing',online).get(s[2:])
            if short:
                cutoff=cutoff_date(end,period)
                if listed and cutoff<listed<=first:
                    raise ValueError(f'上市时间不足。该股于 {listed} 上市，所选区间的起点为 {cutoff} 后的首个交易日。')
                reason=f'历史区间不足。需要覆盖 {cutoff} 之后的行情，当前有效日线仅覆盖 {first} 至 {end}。'
            elif len(history)<days:
                reason=f'正式区间不足。需要 {days} 个交易日，当前仅有 {len(history)} 日（{first} 至 {end}）。'
            else:
                have=len(history)-days
                reason=(f'策略预热不足。正式区间有 {days} 个交易日，区间前仅有 {have} 根有效日线，'
                        f'至少需要 {min(needs)} 根，还差 {min(needs)-have} 根。')
                if first==listed:raise ValueError(reason+f'已追溯到上市日 {first}。')
                reason+=f'最早可用日线为 {first}。'
            raise ValueError(reason+('\n'+'。'.join(dict.fromkeys(notes))+'。' if notes else ''))
        rows=history[-days:]
        if job_id or scan_id:
            idx,warning={r['date']:r for r in index},''
        else:
            idx,warning=replay_calendar(rows,period,max(map(index_need,rules.values())),s)
        lot=200 if s.startswith('sh688') else 100
        series=Series(history,{k:v['close'] for k,v in idx.items()})
        def evaluate_rule(rule):
            report=formal_replay(history,days,rule,a['capital'],lot,list(idx.values()),a.get('feeRates'),series)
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
            result=dict(bars=rows,calendar_warning=warning,reports=reports,indicatorSeed=history[:-days][-max(210,max(needs)):])
            if scan_id:result.update(scanId=scan_id,recovered=a['recovered'],batchRules=rules,batchCapital=a['capital'],boundRule=next(iter(rules)))
            elif job_id:result.update(batchRules=rules,batchCapital=a['capital'],boundRule=a['stocks'][s]['rule'])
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
                self.reply(dashboard_view())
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
        global online
        online=True
        threading.Thread(target=service_tasks,daemon=True,name='close-update').start()
        url = f'http://127.0.0.1:{service.server_port}'
        print(f'砚台研究台已启动：{url}，关闭终端或按 Ctrl+C 停止。', flush=True)
        if open_browser:
            import webbrowser
            threading.Thread(target=webbrowser.open, args=(url,), daemon=True).start()
        try:
            service.serve_forever()
        except KeyboardInterrupt:
            pass
        finally:
            online=False


if __name__ == '__main__':
    parser = argparse.ArgumentParser()
    parser.add_argument('--port', type=int, default=8769)
    parser.add_argument('--open', action='store_true')
    args = parser.parse_args()
    if 'STOCKLAB_SCAN' in os.environ:
        scan_state.update(json.loads(os.environ.pop('STOCKLAB_SCAN')))
    restore_scan()
    start(args.port, args.open)
