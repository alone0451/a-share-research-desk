"""Evidence for gaps only. Never create candles, adjust prices or change the sample."""
from datetime import datetime
import json
import math
import re
import threading
import time
from urllib.parse import urlencode
from urllib.request import Request,urlopen
from zoneinfo import ZoneInfo

ZONE=ZoneInfo('Asia/Shanghai')
ERRORS=(OSError,ValueError,KeyError,TypeError,IndexError,AttributeError)
gate=threading.Lock()
memory={}


def fetch(url):
    with urlopen(Request(url,headers={'User-Agent':'Mozilla/5.0'}),timeout=5) as r:
        return json.load(r)


def reports(kind):
    ipo=kind=='listing'
    params=dict(source='WEB',client='WEB',pageSize=500,sortTypes=-1,
                sortColumns='LISTING_DATE' if ipo else 'SUSPEND_START_DATE',
                columns='SECURITY_CODE,LISTING_DATE' if ipo else 'ALL',
                reportName='RPTA_APP_IPOAPPLY' if ipo else 'RPT_CUSTOM_SUSPEND_DATA_INTERFACE')
    if not ipo:params['filter']='''(MARKET="全部")(DATETIME='2014-01-01')'''
    data={}
    for page in range(1,31):
        params['pageNumber']=page
        result=fetch('https://datacenter-web.eastmoney.com/api/data/v1/get?'+urlencode(params))['result']
        for item in result['data']:
            code=item['SECURITY_CODE']
            if ipo:
                day=str(item.get('LISTING_DATE',''))[:10]
                if re.fullmatch(r'\d{4}-\d\d-\d\d',day):
                    data[code]=min(day,data.get(code,day))
            else:
                start=item.get('SUSPEND_START_TIME')
                end=item.get('SUSPEND_END_TIME')
                if not start or not end:continue
                a,b=datetime.fromisoformat(start),datetime.fromisoformat(end)
                # A partial-day halt cannot explain a completely absent daily bar.
                data.setdefault(code,[]).append([a.isoformat(),b.isoformat()])
        if page>=result['pages']:
            if not data:raise ValueError('缺少有效记录')
            return data
    raise ValueError('数据分页不完整')


def records(root,kind,online):
    today=str(datetime.now(ZONE).date())
    with gate:
        key=(root,kind)
        now=time.time()
        saved=memory.get(key)
        if saved and saved[0]==today and now<saved[1]:return saved[2]
        path=root/('events-'+kind+'.json')
        try:
            payload=json.loads(path.read_bytes())
            data=payload['records']
            if not isinstance(data,dict):raise ValueError()
            if payload.get('date')==today:
                memory[key]=(today,now+86400,data)
                return data
        except ERRORS:data={}
        if not online:return data
        try:
            data=reports(kind)
            tmp=path.with_suffix('.tmp')
            tmp.write_text(json.dumps(dict(date=today,records=data)))
            tmp.replace(path)
            wait=86400
        except ERRORS:wait=900
        memory[key]=(today,now+wait,data)
        return data


def traded_dates(symbol,missing):
    # Check unadjusted OHLCV independently of the adjusted replay series.
    result=set()
    for _ in range(3):
        if not missing:break
        end=missing[-1]
        try:
            block=fetch('https://web.ifzq.gtimg.cn/appstock/app/fqkline/get?param='+symbol+',day,,'+end+',640,')['data'][symbol]
            bars=block['day']
            if not bars:break
            for row in bars:
                values=[float(v) for v in row[1:6]]
                if len(values)==5 and all(v>0 and math.isfinite(v) for v in values):result.add(row[0])
            missing=[d for d in missing if d<bars[0][0]]
        except ERRORS:break
    return result


def verified_dates(root,symbol,missing,online):
    if not missing:return set()
    path=root/'events-trades'/(symbol+'.json')
    try:
        cached=json.loads(path.read_bytes())
        verified=set(cached['dates'])
        recently_checked=set(cached['checked']) if 0<=time.time()-cached['at']<86400 else set()
    except ERRORS:
        verified=set()
        recently_checked=set()
    pending=sorted(set(missing)-verified-recently_checked)
    if online and pending:
        verified.update(traded_dates(symbol,pending).intersection(pending))
        with gate:
            try:
                path.parent.mkdir(exist_ok=True)
                tmp=path.with_suffix('.tmp')
                tmp.write_text(json.dumps(dict(at=time.time(),dates=sorted(verified),checked=pending)))
                tmp.replace(path)
            except OSError:pass
    return verified


def diagnose(root,symbol,history,calendar,warmup=0,online=False,probe=True,blockers=None):
    if not calendar:return '基准区间不足'
    present={r['date'] for r in history}
    missing=[d for d in calendar if d not in present]
    before=sum(r['date']<calendar[0] for r in history)
    if not missing and before>=warmup:
        return '' if [r['date'] for r in history[-len(calendar):]]==calendar else '日期重复或顺序异常，待核实'
    messages=[]
    if blockers is None:blockers=set()
    code=symbol[2:]
    first=history[0]['date'] if history else None
    if not first or first>calendar[0] or before<warmup:
        listed=records(root,'listing',online).get(code)
        if listed and (not first or listed<=first):
            if listed>calendar[0]:
                blockers.add('listing')
                messages.append('上市时间不足 · '+listed+' 上市')
                missing=[d for d in missing if d>=listed]
            elif before<warmup and first==listed:
                blockers.add('listing')
                messages.append('上市后预热不足 · '+listed+' 上市')
    if missing:
        periods=records(root,'suspension',online).get(code,[])
        halted=[d for d in missing if any(start<=d+'T09:30:00' and end>=d+'T15:00:00' for start,end in periods)]
        if halted:blockers.add('suspension')
        unresolved=sorted(set(missing)-set(halted))
        traded=verified_dates(root,symbol,unresolved,online and probe)
        for label,days in [('停牌记录覆盖',halted),('数据源缺失（原始行情有成交）',[d for d in unresolved if d in traded]),
                           ('缺口待核实',[d for d in unresolved if d not in traded])]:
            if days:messages.append(f'{label} {len(days)} 日，首日 {days[0]}')
    if before<warmup and not any('上市' in m for m in messages):
        messages.append(f'预热不足 {before}/{warmup} 日'+('，可用起点 '+first if first else ''))
    return '；'.join(messages)
