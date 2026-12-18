"""Read-only live quotes. Incomplete bars never enter saved daily histories."""
from concurrent.futures import ThreadPoolExecutor
from trading_calendar import is_open_day, previous_weekday
from datetime import datetime, timedelta
import math
import re
from urllib.request import Request, urlopen
from zoneinfo import ZoneInfo


def quote_details(fields):
    # Tencent snapshot: amount in ten thousand yuan, rates in percentage points.
    result={}
    for key,i in (('turnover',38),('ratio',49),('amount',37),('amplitude',43)):
        try:
            v=value(fields[i])
            if v>=0:result[key]=v
        except (IndexError,ValueError,TypeError):pass
    return result


def download_quotes(symbols,now=None):
    now=now or datetime.now(ZoneInfo('Asia/Shanghai'))
    result=[]
    for start in range(0,len(symbols),50):
        requested=symbols[start:start+50]
        request=Request('https://qt.gtimg.cn/q='+','.join(requested),headers={'User-Agent':'Mozilla/5.0'})
        with urlopen(request,timeout=12) as response:
            text=response.read().decode('gb18030')
        for symbol,raw in re.findall(r'v_((?:sh|sz|bj)\d{6})="([^"]*)"',text):
            if symbol not in requested:
                continue
            fields=raw.split('~')
            try:
                if len(fields)<31 or fields[2]!=symbol[2:]:
                    continue
                price,previous=value(fields[3]),value(fields[4])
                at=datetime.strptime(fields[30],'%Y%m%d%H%M%S').replace(tzinfo=ZoneInfo('Asia/Shanghai'))
                if min(price,previous)<=0 or (at-now).total_seconds()>60:
                    continue
                tick=dict(symbol=symbol,details=quote_details(fields),price=price,previous=previous,pct=round((price/previous-1)*100,2),at=at.isoformat())
                result.append(tick)
                # A valid price can arrive before a usable daily bar.
                opening,high,low,volume=map(value,(fields[5],fields[33],fields[34],fields[6]))
                if 0<low<=min(opening,price)<=max(opening,price)<=high and volume>0:
                    tick['bar']=dict(date=at.date().isoformat(),open=opening,high=high,low=low,close=price,volume=volume)
            except (ValueError,TypeError,IndexError):
                continue
    return result


def value(x):
    n=float(x)
    if not math.isfinite(n):
        raise ValueError('行情含无效数字')
    return n


def session(now):
    t=now.strftime('%H:%M')
    if not is_open_day(now.date()):
        return 'closed'
    if t<'09:30':
        return 'preopen'
    if t<'11:30' or '13:00'<=t<'15:00':
        return 'trading'
    if t<'13:00':
        return 'lunch'
    return 'closed'


def quote_stale(at, now):
    state=session(now)
    if state in ('trading','lunch'):
        reference=now if state=='trading' else now.replace(hour=11,minute=30,second=0,microsecond=0)
        return at.date()!=now.date() or (reference-at).total_seconds()>180
    expected=now.date()
    if state=='preopen' or not is_open_day(expected):
        expected=previous_weekday(expected)
    return at.date()!=expected or at.hour<15


def minute_points(block,date,stamp):
    data=block.get('data') or {}
    if data.get('date')!=date.replace('-',''):
        raise ValueError('分时日期与报价不一致')
    result=[]
    previous_volume=0
    last_time=''
    for line in data.get('data',[]):
        parts=line.split()
        if len(parts)<3:
            continue
        t=parts[0]
        if not (len(t)==4 and t.isdigit() and ('0930'<=t<='1130' or '1300'<=t<='1500')):
            continue
        if t>stamp[8:12] or t<=last_time:
            continue
        price,cumulative=value(parts[1]),value(parts[2])*100
        if price<=0 or cumulative<previous_volume:
            raise ValueError('分时价格或累计成交量异常')
        point=dict(time=t[:2]+':'+t[2:],price=price,volume=cumulative-previous_volume,lots=cumulative/100)
        if len(parts)>=4 and cumulative>0:
            try:
                avg=value(parts[3])/cumulative
                if avg>0:point['vwap']=avg
            except (ValueError,TypeError):pass
        result.append(point)
        previous_volume=cumulative
        last_time=t
    return result


def download_live(symbol,query,now=None):
    now=now or datetime.now(ZoneInfo('Asia/Shanghai'))
    root='https://web.ifzq.gtimg.cn/appstock/app/'
    with ThreadPoolExecutor(max_workers=2) as pool:
        minute=pool.submit(query,root+'minute/query?code='+symbol)
        daily=query(root+'fqkline/get?param='+symbol+',day,,,640,qfq')['data'][symbol]
        try:
            minute=minute.result()['data'][symbol]
        except (OSError,ValueError,TypeError,KeyError,IndexError):
            minute=None
    q=daily.get('qt',{}).get(symbol) or []
    if len(q)<35 or q[2]!=symbol[2:]:
        raise ValueError('暂未取得有效报价')
    stamp=str(q[30])
    at=datetime.strptime(stamp,'%Y%m%d%H%M%S').replace(tzinfo=ZoneInfo('Asia/Shanghai'))
    if (at-now).total_seconds()>60:
        raise ValueError('行情时间晚于当前时间')
    date=at.date().isoformat()
    price,previous,opening,high,low=map(value,[q[3],q[4],q[5],q[33],q[34]])
    volume=value(q[6])
    if min(price,previous,opening,high,low)<=0 or low>min(price,opening) or high<max(price,opening) or volume<0:
        raise ValueError('停牌或报价尚未形成有效日K')
    rows=[]
    for raw in daily.get('qfqday') or daily.get('day') or []:
        if raw[0]>date:
            continue
        numbers=list(map(value,raw[1:6]))
        if len(numbers)!=5 or min(numbers[:4])<=0 or numbers[4]<0:
            raise ValueError('日K数据异常')
        if rows and raw[0]<=rows[-1]['date']:
            raise ValueError('日K日期异常')
        rows.append(dict(date=raw[0],**dict(zip(('open','close','high','low','volume'),numbers))))
    if not rows:
        raise ValueError('日K暂不可用')
    # The last adjusted bar must agree with the unadjusted current quote.
    # If it has not arrived yet, retain the provider's adjusted prior history
    # and synthesize just this day's bar from the matching quote timestamp.
    if rows[-1]['date']==date:
        if abs(rows[-1]['close']-price)>.011:
            raise ValueError('报价与复权日K暂未同步，请稍后重试')
        rows.pop()
    current=dict(date=date,open=opening,close=price,high=high,low=low,volume=volume)
    rows.append(current)
    state=session(now)
    today=now.date().isoformat()
    stale=quote_stale(at,now)
    confirmed=not stale and state in ('closed','preopen') and at.hour>=15
    points=[]
    minute_message=''
    if isinstance(minute,dict):
        try:
            points=minute_points(minute,date,stamp)
        except (ValueError,TypeError,KeyError,IndexError):
            minute_message='分时与报价日期不一致或数据异常，暂不显示分时。'
    if not points and not minute_message:
        minute_message='分时暂不可用，日K与报价仍可查看。'
    return dict(symbol=symbol,details=quote_details(q),name=q[1],at=at.isoformat(),date=date,price=price,previous=previous,
                pct=round((price/previous-1)*100,2),history=rows,points=points,
                session=state,stale=stale,confirmed=confirmed,is_today=date==today,
                minute_message=minute_message,source='腾讯公开行情',
                fetched_at=now.isoformat(timespec='seconds'))


def download_fallback(symbol, rows, query, now=None):
    """Use Sina adjusted history and a fresh Tencent quote, with strict basis checks."""
    req=Request('https://qt.gtimg.cn/q='+symbol,headers={'User-Agent':'Mozilla/5.0'})
    with urlopen(req,timeout=12) as response:
        text=response.read().decode('gb18030')
    match=re.search(r'v_'+re.escape(symbol)+r'="([^\"]*)"',text)
    if not match:
        raise ValueError('备用报价未返回该股票')
    q=match[1].split('~')
    if len(q)<35 or q[2]!=symbol[2:]:
        raise ValueError('备用报价字段不完整')
    date=datetime.strptime(q[30],'%Y%m%d%H%M%S').date().isoformat()
    history=[r for r in rows if r[0]<date]
    if not history or abs(value(history[-1][2])-value(q[4]))>.021:
        raise ValueError('备用日线复权口径与最新昨收不一致，暂不拼接')
    # Sina reports share volume; the Tencent daily interface uses lots.
    history=[[r[0],*r[1:5],value(r[5])/100] for r in history]
    daily={'data':{symbol:{'qfqday':history,'qt':{symbol:q}}}}
    def fallback_query(url):
        if 'minute/query' not in url:
            return daily
        raw=query('https://quotes.sina.cn/cn/api/json_v2.php/CN_MarketDataService.getKLineData?symbol='+symbol+'&scale=1&ma=no&datalen=240')
        total=0
        points=[]
        for r in raw or []:
            if r['day'][:10]!=date:
                continue
            total+=value(r['volume'])/100
            points.append(r['day'][11:16].replace(':','')+' '+str(r['close'])+' '+str(total))
        return {'data':{symbol:{'data':{'date':date.replace('-',''),'data':points}}}}
    result=download_live(symbol,fallback_query,now)
    result['source']='腾讯实时报价 / 新浪备用日线与分时'
    if not result['stale']:result['fetch_message']='已切换备用行情源。'
    return result
