"""Read public THS industry tables. Keep partial coverage separate from market rankings."""
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime
from html import unescape
from urllib.request import Request,urlopen
from zoneinfo import ZoneInfo
import json
import math
import re
import threading
import time

URL='https://q.10jqka.com.cn/thshy/'
PAGE_URL='https://q.10jqka.com.cn/thshy/index/page/{}/'
ZONE=ZoneInfo('Asia/Shanghai')
ERRORS=(OSError,ValueError,TypeError,KeyError,IndexError,AttributeError)
gate=threading.Lock()


def page(url):
    with urlopen(Request(url,headers={'User-Agent':'Mozilla/5.0'}),timeout=5) as r:
        return r.read().decode('gb18030','replace')


def plain(html):
    return ' '.join(unescape(re.sub('<[^>]+>',' ',html)).split())


def number(s):
    v=float(s.rstrip('%').replace(',',''))
    if not math.isfinite(v):raise ValueError('数字无效')
    return v


def table(html):
    codes={name.strip():code for code,name in re.findall(r'/thshy/detail/code/(\d{6})/?["\x27][^>]*>\s*([^<>]+?)\s*</a>',html)}
    items={}
    if '净流入（亿元）' not in html:return codes,items
    for tr in re.findall(r'<tr[^>]*>(.*?)</tr>',html,re.S):
        cells=[plain(c) for c in re.findall(r'<td[^>]*>(.*?)</td>',tr,re.S)]
        if len(cells)<11 or cells[1] not in codes:continue
        try:
            items[cells[1]]=dict(name=cells[1],code=codes[cells[1]],day=number(cells[2]),
                flow=number(cells[5]),up=int(cells[6]),down=int(cells[7]),amount=number(cells[4]))
        except ValueError:continue
    return codes,items


def detail(html,name,code):
    text=plain(html)
    if name+' '+code not in text:raise ValueError('行业不匹配')
    def value(label):
        match=re.search(re.escape(label)+r'\s*([+\-\d.,]+)',text)
        if not match:raise ValueError('缺少行业字段')
        return number(match[1])
    breadth=re.search(r'涨跌家数\s*(\d+)\s+(\d+)',text)
    if not breadth:raise ValueError('缺少涨跌家数')
    return dict(name=name,code=code,day=value('板块涨幅'),flow=value('资金净流入(亿)'),
                up=int(breadth[1]),down=int(breadth[2]),amount=value('成交额(亿)'))


def classify(html,code,names):
    if code not in plain(html)[:180]:return None
    match=re.search(r'[三二]级行业分类[：:]\s*([^（(]{1,80})[（(]共',plain(html))
    if not match:return None
    for part in reversed(match[1].split('--')):
        name=part.strip().rstrip('ⅠⅡⅢ')
        if name in ('啤酒','乳品','饮料乳品','非白酒'):name='饮料制造'
        if name in names:return name


def read_cache(path):
    try:
        data=json.loads(path.read_bytes())
        if isinstance(data,dict):return data
    except ERRORS:pass
    return {}


def write_cache(path,data):
    tmp=path.with_suffix('.tmp')
    tmp.write_text(json.dumps(data,ensure_ascii=False))
    tmp.replace(path)


def merge_session(previous,current,codes):
    # Only combine a stationary lunch/closing snapshot within the same trade date.
    if (current['period']!=previous.get('period') or '/盘中解读/' in current['period']
            or previous.get('count')!=len(codes)):return current
    old=previous.get('rows',{})
    if any(old[k]!=v for k,v in current['rows'].items() if k in old):return current
    for name,item in old.items():
        if item.get('code')==codes.get(name) and name in codes:
            current['rows'].setdefault(name,item)
    current['attempts']=previous.get('attempts',1)+1
    return current


def sector_map(root):
    now=time.time()
    return {s:r['name'] for s,r in read_cache(root/'industry-map.json').items()
            if isinstance(r,dict) and isinstance(r.get('name'),str) and r['name']
            and isinstance(r.get('at'),(int,float)) and 0<=now-r['at']<60*86400}


def cover_catalog(root,catalog):
    for symbol,name in sector_map(root).items():
        if symbol in catalog and catalog[symbol].get('sector')!='指数':
            entry=catalog[symbol]
            entry.setdefault('parentSector',entry.get('sector'))
            entry['sector']=name
    return catalog


def valid_directory(codes,previous=0):
    return len(codes)>=max(90,previous) and len(set(codes.values()))==len(codes)


def list_pages(html):
    match=re.search(r'<span[^>]*class=["\']page_info["\'][^>]*>\s*\d+\s*/\s*(\d+)\s*</span>',html)
    try:return max(1,min(int(match.group(1)),20))
    except (AttributeError,TypeError,ValueError):return 1


def valid_quotes(data,codes=None):
    try:
        rows=data['rows']
        if not isinstance(rows,dict) or len(rows)!=data['count'] or len(rows)<90:return False
        if codes and set(rows)!=set(codes):return False
        seen=set()
        for name,row in rows.items():
            code=row['code']
            if not re.fullmatch(r'\d{6}',code) or code in seen or name!=row['name']:return False
            if codes and codes[name]!=code:return False
            seen.add(code)
            if not all(math.isfinite(row[k]) for k in ('day','flow','amount','up','down')):return False
            if row['amount']<=0 or min(row['up'],row['down'])<0:return False
        return any(r['day'] for r in rows.values()) and any(r['flow'] for r in rows.values())
    except ERRORS:return False


def match_symbols(root,symbols,codes):
    path=root/'industry-map.json'
    known=read_cache(path)
    now=time.time()
    def lookup(s):
        try:
            name=classify(page('https://basic.10jqka.com.cn/'+s[2:]+'/field.html'),s[2:],codes)
            if name:return s,dict(name=name,at=now)
        except ERRORS:pass
        return s,None
    pending=[s for s in symbols if now-known.get(s,{}).get('at',0)>30*86400]
    with ThreadPoolExecutor(max_workers=3) as pool:
        for start in range(0,len(pending),30):
            for s,result in pool.map(lookup,pending[start:start+30]):
                if result:known[s]=result
            write_cache(path,known)
    mapping={s:known[s]['name'] for s in symbols if known.get(s,{}).get('name') in codes and now-known[s]['at']<60*86400}
    return mapping,known


def refresh_mapping(root,symbols):
    codes=read_cache(root/'industry-directory.json')
    if not codes:
        cached=read_cache(root/'industry-quotes.json')
        if valid_quotes(cached):codes={k:v['code'] for k,v in cached['rows'].items()}
    if not codes:
        codes,_=table(page(URL))
    if valid_directory(codes):match_symbols(root,symbols,codes)


def fetch(root,symbols,period):
    started=datetime.now(ZONE)
    now=time.time()
    html=page(URL)
    codes,items=table(html)
    # The HTML pager exposes page 2 as a normal page URL; its AJAX endpoint is
    # rejected with HTTP 401. Read the remaining pages directly so a partial
    # first page does not leave the ranking short of its required coverage.
    for number in range(2,list_pages(html)+1):
        time.sleep(.35)
        try:
            more_codes,more_items=table(page(PAGE_URL.format(number)))
        except ERRORS:
            break
        if not more_items:break
        codes.update(more_codes)
        items.update(more_items)
    directory=root/'industry-directory.json'
    if not items or not valid_directory(codes,len(read_cache(directory))):return {}
    mapping,known=match_symbols(root,symbols,codes)
    path=root/'industry-map.json'
    result=dict(period=period,at=started.isoformat(timespec='seconds'),count=len(codes),
                rows=items,groups=mapping,requested=sorted(symbols))
    target=root/'industry-quotes.json'
    missing=sorted(set(codes)-set(items),key=lambda name:(name not in mapping.values(),name))
    # Public detail pages are independent of the paginated list. Stop on access errors.
    failures=0
    for i,name in enumerate(missing):
        if failures>=3 or time.time()-now>100:break
        time.sleep(.85)
        try:
            code=codes[name]
            html=page(URL+'detail/code/'+code+'/')
            items[name]=detail(html,name,code)
            members=set(re.findall(r'\b\d{6}\b',plain(html.split('<tbody')[-1].split('</tbody>')[0])))
            for symbol in symbols:
                if symbol[2:] in members:
                    mapping[symbol]=name
                    known[symbol]=dict(name=name,at=now)
            failures=0
        except ERRORS as exc:
            if getattr(exc,'code',0) in (401,403,429):
                result['restricted']=True
                break
            failures+=1
    write_cache(path,known)
    result['done']=True
    result['unmapped']=[s for s in symbols if s not in mapping]
    # Reject a result that straddles a session boundary, even if every row arrived.
    result['published']=False
    if period and valid_quotes(result,codes) and quote_period(started)==period==quote_period(datetime.now(ZONE)):
        result['published']=True
        write_cache(target,result)
        write_cache(directory,codes)
    return result


def quote_period(clock):
    from live_quotes import session
    from trading_calendar import is_open_day
    state=session(clock)
    if state=='preopen' or not is_open_day(clock.date()):return None
    label={'trading':'盘中解读','lunch':'午间总结','closed':'收盘总结'}[state]
    half=clock.hour>=13 if state=='trading' else None
    return f'{clock.date()}/{label}/{half}'


def request_refresh(root,symbols,period):
    if not gate.acquire(False):return
    def worker():
        try:
            if period and quote_period(datetime.now(ZONE))==period:fetch(root,symbols,period)
            else:refresh_mapping(root,symbols)
        except ERRORS:pass
        finally:gate.release()
    threading.Thread(target=worker,daemon=True,name='industry-refresh').start()
