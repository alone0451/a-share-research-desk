"""Bounded market observations. Never reconstruct an unobserved trading session."""
from datetime import datetime
import math
from zoneinfo import ZoneInfo
from trading_calendar import is_open_day,previous_weekday
from live_quotes import session

FILE='market-trends.local.json'
ZONE=ZoneInfo('Asia/Shanghai')


def valid(x):
    return type(x) in (float,int) and math.isfinite(x)


def stamp(value):
    dt=datetime.fromisoformat(value)
    return dt.astimezone(ZONE) if dt.tzinfo else dt.replace(tzinfo=ZONE)


def summary(m):
    counts=[m.get(k) for k in ('up','down','flat')]
    if not all(valid(n) and n>=0 for n in counts) or not sum(counts):return {}
    result=dict(at=m['at'],up_pct=round(100*counts[0]/sum(counts),2),
                sizes={r['name']:round(r['day'],2) for r in m.get('sizes',[]) if valid(r.get('day'))})
    if valid(m.get('median')):result['median']=round(m['median'],2)
    if valid(m.get('amount')) and m['amount']>0:result['amount_yi']=round(m['amount'],2)
    return result


def flows(m):
    ext=m.get('industry') or {}
    rows=ext.get('rows',{})
    if not rows or len(rows)!=ext.get('count'):return {}
    return {name:round(r['flow'],2) for name,r in rows.items() if valid(r.get('flow'))}


def observe(book,m):
    if m.get('stale') or not m.get('at'):return False
    now=stamp(m['at'])
    slot=session(now)
    point=summary(m)
    if not is_open_day(now.date()) or slot=='preopen' or 'amount_yi' not in point:return False
    day=now.date().isoformat()
    row=book.setdefault(day,{})
    # One sample per minute during trading. Lunch and close have stationary totals.
    key=now.strftime('%H:%M') if slot=='trading' else slot
    points=row.setdefault('points',{})
    old=points.get(key)
    if old and old['at']>point['at']:return False
    changed=old!=point
    points[key]=point
    if slot=='closed':
        values=flows(m)
        if values and row.get('flows')!=values:
            row['flows']=values
            changed=True
    for expired in sorted(book)[:-7]:del book[expired]
    return changed


def prior_days(now):
    day=now.date()
    for _ in range(5):
        day=previous_weekday(day)
        yield day.isoformat()


def turnover(book,now,current):
    if 'amount_yi' not in current:return
    day=previous_weekday(now.date()).isoformat()
    points=book.get(day,{}).get('points',{})
    slot=session(now)
    if slot=='trading':
        # Compare within the same half-session, at most two minutes apart.
        def distance(r):
            return abs((stamp(r['at']).replace(year=now.year,month=now.month,day=now.day)-now).total_seconds())
        options=[r for k,r in points.items() if ':' in k and (k<'12:00')==(now.hour<12)]
        base=min(options,key=distance,default=None)
        if not base or distance(base)>120:return
    else:base=points.get(slot)
    if base and valid(base.get('amount_yi')) and base['amount_yi']>0:
        return dict(at=base['at'],amount_yi=base['amount_yi'],
                    change_pct=round((current['amount_yi']/base['amount_yi']-1)*100,2))


def snapshot(m,portfolio):
    point=summary(m)
    if portfolio:
        keys=('action','signal_type','strategy','weight_pct','profit_pct','label','gap','quote_at','last_close_date')
        point['positions']={r['symbol']:{k:r[k] for k in keys if k in r} for r in portfolio['positions']}
    return point


def relative_history(archive,scope,point):
    # Only authorized closing observations with an unchanged comparison group.
    result={}
    for code,current in point.get('positions',{}).items():
        if not current.get('label') or not valid(current.get('gap')):continue
        values=[]
        for day in prior_days(stamp(point['at'])):
            entry=archive.get(day,{})
            if entry.get('scope')!=scope:break
            baseline=entry.get('baseline',{})
            if baseline.get('at','')[:10]!=day:break
            old=baseline.get('positions',{}).get(code,{})
            if old.get('label')!=current['label'] or not valid(old.get('gap')):break
            values.append([day,old['gap']])
        if values:result[code]=dict(label=current['label'],gap_pp=values)
    return result


def compare(book,m,point,previous,portfolio):
    now=stamp(m['at'])
    if not is_open_day(now.date()) or session(now)=='preopen':return {},[]
    days=list(prior_days(now))
    history={}
    labels=[]
    old=previous.get('baseline') or {}
    if previous.get('snapshot_at') and stamp(previous['snapshot_at'])<now and previous.get('answer'):
        then=stamp(previous['snapshot_at'])
        if then.date().isoformat() in days+[now.date().isoformat()]:
            text=previous['answer'].split('后市展望')[-1].strip()[:380]
            history['previous']=dict(at=previous['snapshot_at'],outlook=text)
            labels.append('上次解读 '+then.strftime('%m-%d %H:%M'))
            if valid(old.get('up_pct')):
                delta=round(point['up_pct']-old['up_pct'],2)
                history['previous'].update(up_pct=old['up_pct'],sizes=old.get('sizes',{}),up_delta_pp=delta)
                labels.append(f'上涨占比较上次 {delta:+.2f} 个百分点')
    base=turnover(book,now,point)
    if base:
        history['prior_session_turnover']=base
        basis={'closed':'收盘','lunch':'午间'}.get(session(now),'相近时刻')
        labels.append(f"成交额较上个交易日{basis} {base['change_pct']:+.2f}%")
    closes={d:book.get(d,{}).get('points',{}).get('closed') for d in days}
    if any(closes.values()):
        history['recent_closes']=[r for r in reversed(list(closes.values())) if r]
        labels.append(f"近 5 个交易日有 {len(history['recent_closes'])} 份收盘快照")
    current=flows(m)
    if current:
        ranks=sorted(current,key=current.get)
        names=set(ranks[:5]+ranks[-5:])
        if portfolio:names.update(r.get('industry') for r in portfolio['positions'])
        trends={}
        for name in sorted(names & current.keys()):
            values=[]
            for day in days:
                value=book.get(day,{}).get('flows',{}).get(name)
                if not valid(value):break
                values.append(value)
            if values:trends[name]=values
        if trends:
            history['ths_flow_yi']=dict(prior_dates=days,by_sector_newest_first=trends)
            streaks=[]
            for name,values in trends.items():
                count=0
                for value in values:
                    if not value or value*current[name]<=0:break
                    count+=1
                if count>=2:streaks.append((count,abs(current[name]),name))
            if streaks:
                n,_,name=max(streaks)
                direction='净流入' if current[name]>0 else '净流出'
                labels.append(f'同花顺 · {name}此前 {n} 个交易日均{direction}，本次同向')
    if portfolio and old.get('at') and stamp(old['at'])<now and stamp(old['at']).date().isoformat() in days+[now.date().isoformat()]:
        prior={}
        for code,r in point.get('positions',{}).items():
            before=old.get('positions',{}).get(code)
            if not before:continue
            values=dict(before)
            if before.get('label')!=r.get('label'):
                values.pop('gap',None)
                values.pop('label',None)
            if values:prior[code]=values
        if prior:
            history['previous_positions']=dict(at=old['at'],positions=prior)
            if 'previous' not in history:labels.append('上次持仓快照 '+stamp(old['at']).strftime('%m-%d %H:%M'))
    return history,labels
