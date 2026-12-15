"""Decode the public THS forward-adjusted daily series without executing JSONP."""
from datetime import datetime
import json
import math
from urllib.request import Request,urlopen


def decode(payload):
    dates=payload['dates'].split(',')
    prices=list(map(int,payload['price'].split(',')))
    volumes=list(map(float,payload['volumn'].split(',')))
    scale=int(payload['priceFactor'])
    years=payload['sortYear']
    if (not years or scale<=0 or len(prices)!=4*len(dates) or len(volumes)!=len(dates)
            or sum(int(n) for _,n in years)!=int(payload['total'])
            or int(payload['total'])-len(dates) not in (0,1)):
        raise ValueError('日线字段长度不一致')
    # Some snapshots count today's still unpublished bar in the last year's total.
    rows=[]
    for year,count in years:
        for _ in range(int(count)):
            i=len(rows)
            if i==len(dates):break
            day=str(year)+dates[i]
            if len(day)!=8 or (not i and day!=payload['start']):raise ValueError('首日或日期异常')
            date=datetime.strptime(day,'%Y%m%d').date().isoformat()
            low,opening,high,close=prices[4*i:4*i+4]
            if (rows and date<=rows[-1][0] or min(opening,close)<0 or high<max(opening,close)
                    or not math.isfinite(volumes[i]) or volumes[i]<0):
                raise ValueError('日期或量价异常')
            rows.append([date,(low+opening)/scale,(low+close)/scale,(low+high)/scale,low/scale,volumes[i]])
    return rows


def adjusted(symbol):
    code=symbol[2:]
    url='https://d.10jqka.com.cn/v6/line/hs_'+code+'/01/all.js'
    req=Request(url,headers={'User-Agent':'Mozilla/5.0','Referer':'https://stockpage.10jqka.com.cn/'+code+'/'})
    with urlopen(req,timeout=6) as response:
        text=response.read().decode('utf-8').strip().rstrip(';')
    prefix='quotebridge_v6_line_hs_'+code+'_01_all('
    if not text.startswith(prefix) or not text.endswith(')'):raise ValueError('行情响应不匹配')
    payload=json.loads(text[len(prefix):-1])
    if payload.get('marketType')!='HS_stock_'+symbol[:2]:raise ValueError('交易市场不匹配')
    return decode(payload)
