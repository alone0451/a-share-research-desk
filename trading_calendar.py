"""Shanghai exchange closures, shared with the browser via the dashboard."""
from datetime import date,timedelta
from html import unescape
from urllib.request import urlopen
import json
import re

SOURCE='https://www.sse.com.cn/disclosure/dealinstruc/closed/'
HOLIDAYS=set()


def dates(start,end):
    if not 0<=(end-start).days<20:raise ValueError('休市区间无效')
    return {(start+timedelta(days=i)).isoformat() for i in range((end-start).days+1)}


for year,periods in [(2025,'0101 0128-0204 0404-0406 0501-0505 0531-0602 1001-1008'),
                     (2026,'0101-0103 0215-0223 0404-0406 0501-0505 0619-0621 0925-0927 1001-1007')]:
    for period in periods.split():
        ends=[date(year,int(s[:2]),int(s[2:])) for s in period.split('-')]
        HOLIDAYS.update(dates(ends[0],ends[-1]))


def is_open_day(day):
    return day.weekday()<5 and day.isoformat() not in HOLIDAYS


def previous_weekday(day):
    day-=timedelta(days=1)
    while not is_open_day(day):day-=timedelta(days=1)
    return day


def parse_schedule(html,year):
    text=re.sub(r'\s+','',unescape(re.sub('<[^>]+>','',html)))
    if f'{year}年休市安排' not in text:return set()
    text=text.split(f'{year}年休市安排',1)[1].split('相关公告')[0]
    text=re.sub(r'（星期.）','',text)
    closed=set()
    for m,d,n,e in re.findall(r'(\d+)月(\d+)日(?:至(?:(\d+)月)?(\d+)日)?休市',text):
        closed.update(dates(date(year,int(m),int(d)),date(year,int(n or m),int(e or d))))
    return closed if 15<=len(closed)<=45 and f'{year}-10-01' in closed else set()


def update_calendar(root,today):
    path=root/'exchange-days.json'
    try:
        for entry in json.loads(path.read_bytes()):
            d=date.fromisoformat(entry)
            if d.year>2026:HOLIDAYS.add(d.isoformat())
    except (OSError,ValueError,TypeError):pass
    target=today.year+int(today.month==12)
    if target<=2026 or f'{target}-10-01' in HOLIDAYS:return
    with urlopen(SOURCE,timeout=8) as r:days=parse_schedule(r.read().decode(),target)
    if days:
        HOLIDAYS.update(days)
        tmp=path.with_suffix('.tmp')
        tmp.write_text(json.dumps(sorted(HOLIDAYS)))
        tmp.replace(path)
