"""Free public market breadth and financial statement adapters."""
from datetime import datetime
from urllib.parse import urlencode
from zoneinfo import ZoneInfo


def latest_fund(symbol, query):
    code = symbol[2:] + '.' + symbol[:2].upper()
    params = dict(reportName='RPT_F10_FINANCE_MAINFINADATA', columns='REPORT_DATE,TOTALOPERATEREVETZ,PARENTNETPROFITTZ',
                  filter=f'(SECUCODE="{code}")', pageNumber=1, pageSize=1, sortColumns='REPORT_DATE',sortTypes='-1')
    data = query('https://datacenter.eastmoney.com/securities/api/data/v1/get?'+urlencode(params))
    row = data['result']['data'][0]
    return dict(report_date=row['REPORT_DATE'][:10],revenue_growth=row.get('TOTALOPERATEREVETZ'),profit_growth=row.get('PARENTNETPROFITTZ'))


def breadth(query):
    moves={}
    for exchange in ('sh','sz'):
        for page in range(1,80):
            params=urlencode(dict(page=page,num=100,sort='symbol',asc=1,node=exchange+'_a'))
            rows=query('https://vip.stock.finance.sina.com.cn/quotes_service/api/json_v2.php/Market_Center.getHQNodeData?'+params)
            if not isinstance(rows,list):raise ValueError('市场宽度接口数据不完整')
            for row in rows:
                if float(row.get('trade') or 0)>0:moves[row['symbol']]=float(row['changepercent'])
            if len(rows)<100:break
        else:raise ValueError('市场宽度超出分页范围')
    if len(moves)<1000:raise ValueError('市场宽度覆盖不足')
    values=list(moves.values())
    return dict(at=datetime.now(ZoneInfo('Asia/Shanghai')).isoformat(timespec='seconds'),up=sum(x>0 for x in values),down=sum(x<0 for x in values),flat=values.count(0))


def market_snapshot(query):
    from concurrent.futures import ThreadPoolExecutor
    from statistics import fmean, median
    from math import isfinite
    from urllib.request import Request, urlopen
    import json
    import re

    base = 'https://vip.stock.finance.sina.com.cn/quotes_service/api/json_v2.php/Market_Center.'
    def page(pair):
        exchange, n = pair
        params = urlencode(dict(page=n,num=100,sort='symbol',asc=1,node=exchange+'_a'))
        for attempt in range(2):
            try:
                data = query(base+'getHQNodeData?'+params)
                if not isinstance(data,list):
                    raise ValueError('名单响应异常')
                return data
            except (OSError, ValueError):
                if attempt:
                    raise

    def industry():
        req = Request('https://vip.stock.finance.sina.com.cn/q/view/newSinaHy.php',headers={'User-Agent':'Mozilla/5.0'})
        with urlopen(req,timeout=12) as response:
            raw = response.read().decode('gb18030')
        rows = json.loads(raw.split('=',1)[1].strip().rstrip(';'))
        result = []
        for value in rows.values():
            fields = value.split(',')
            if len(fields)>=13 and fields[5] not in ('null',''):
                result.append(dict(name=fields[1],count=int(fields[2]),day=float(fields[5]),
                                   amount=float(fields[7])/1e8,leader=fields[-1]))
        return sorted(result,key=lambda x:-x['day'])

    stocks = {}
    boards = []
    with ThreadPoolExecutor(max_workers=6) as pool:
        board_task = pool.submit(industry)
        for start in range(1,81,5):
            if start==1:
                active = ['hs']
            tasks = [(ex,n) for ex in active for n in range(start,start+5)]
            for (ex,n),batch in zip(tasks,pool.map(page,tasks)):
                if ex not in active:
                    continue
                for r in batch:
                    symbol = r['symbol']
                    if not re.fullmatch(r'(sh|sz|bj)\d{6}',symbol):
                        continue
                    try:day=float(r.get('changepercent'))
                    except (TypeError,ValueError):day=None
                    stocks[symbol] = dict(symbol=symbol,name=r['name'],cap=float(r.get('mktcap') or 0),
                        day=day,amount=float(r.get('amount') or 0),
                        active=day is not None and isfinite(day) and float(r.get('trade') or 0)>0 and float(r.get('volume') or 0)>0)
                if len(batch)<100:
                    active.remove(ex)
            if not active:
                break
        if active or any(sum(k.startswith(ex) for k in stocks)<minimum for ex,minimum in [('sh',1000),('sz',1000),('bj',100)]):
            raise ValueError('市场名单不完整')
        try:
            boards=board_task.result()
        except (OSError,ValueError,IndexError):
            pass
    traded = [r for r in stocks.values() if r['active']]
    sized = sorted((r for r in traded if r['cap']>0),key=lambda r:-r['cap'])
    if len(sized)<2000:
        raise ValueError('市值数据不足')
    groups={}
    sizes=[]
    for name,group in [('大盘',sized[:300]),('中盘',sized[300:800]),('小盘',sized[800:])]:
        groups.update((r["symbol"],name) for r in group)
        sizes.append(dict(name=name,count=len(group),day=fmean(r['day'] for r in group),
                          up=sum(r['day']>0 for r in group)))
    moves=[r['day'] for r in traded]
    distribution=[sum(v<=-5 for v in moves),sum(-5<v<=-2 for v in moves),
                  sum(-2<v<0 for v in moves),moves.count(0),sum(0<v<2 for v in moves),
                  sum(2<=v<5 for v in moves),sum(v>=5 for v in moves)]
    return dict(at=datetime.now(ZoneInfo('Asia/Shanghai')).isoformat(timespec='seconds'),
                up=sum(v>0 for v in moves),down=sum(v<0 for v in moves),flat=moves.count(0),
                distribution=distribution,sizes=sizes,boards=boards,median=median(moves),amount=sum(r['amount'] for r in traded)/1e8,
                moves={r['symbol']:[round(r['day'],2),groups.get(r['symbol'])] for r in traded},
                stocks={k:v['name'] for k,v in stocks.items()})
