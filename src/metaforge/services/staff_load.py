"""Minute-resolution operator demand; total hours use exact occupied durations."""
import math
from collections import defaultdict, Counter


def staffing_load(schedule):
    if not schedule:
        return [], dict(max_peak=0,avg_load=0,total_hours=0)
    end=max(float(r['end']) for r in schedule)
    if not math.isfinite(end) or end < 0 or end*60 > 1_000_000:
        raise ValueError('排程跨度超出人员分析范围')
    buckets=[set() for _ in range(max(1,math.ceil(end*60)))]
    work=0
    for row in schedule:
        start,finish=float(row['start']),float(row['end'])
        if not all(math.isfinite(v) and v>=0 for v in (start,finish)) or finish<start:
            raise ValueError('无效的工序时间')
        work+=finish-start
        for minute in range(math.floor(start*60),min(len(buckets),math.ceil(finish*60-1e-9))):
            buckets[minute].add(int(row['machine_id']))
    peak=max(map(len,buckets),default=0)
    return [dict(time=i/60,count=len(machines),machines=sorted(machines)) for i,machines in enumerate(buckets)], dict(max_peak=peak,avg_load=round(work/end,2) if end>0 else 0,total_hours=work)


def staffing_analysis(schedule, staff):
    """Exact change points: consecutive sub-minute operations must not create a false gap."""
    from .staff_dispatch import staff_can_operate
    available=sum(1 for s in staff if s.get('is_active') and staff_can_operate(s,0))
    events=defaultdict(Counter)
    events[0]
    for row in schedule:
        start,end=float(row['start']),float(row['end']);mid=int(row['machine_id'])
        if not all(math.isfinite(t) and t>=0 for t in (start,end)) or end<start or end*60>1_000_000 or mid<0:
            raise ValueError('无效的工序时间或排程跨度')
        if end==start:continue
        events[start][mid]+=1;events[end][mid]-=1
    times=sorted(events);active=Counter();intervals=[];shortages=[]
    peak=0;peak_at=0;work=0;shortage_hours=0;shortage_work=0
    for i,t in enumerate(times[:-1]):
        active.update(events[t]);machines=sorted(m for m,n in active.items() if n>0)
        count=len(machines);end=times[i+1];duration=end-t
        row=dict(time=t,end=end,count=count,available=available,shortage=max(0,count-available),machines=machines)
        intervals.append(row);work+=count*duration
        if count>peak:peak=count;peak_at=t
        if row['shortage']:
            shortage_hours+=duration;shortage_work+=row['shortage']*duration
            if shortages and shortages[-1]['end']==t and all(shortages[-1][k]==row[k] for k in ('count','shortage','machines')):
                shortages[-1]['end']=end
            else:shortages.append(dict(row))
    finish=times[-1]
    # Keep the existing minute timeline for older clients, using actual concurrent peaks per minute.
    timeline=[dict(time=i/60,count=0,machines=[]) for i in range(math.ceil(finish*60))]
    for row in intervals:
        for i in range(math.floor(row['time']*60),min(len(timeline),math.ceil(row['end']*60-1e-9))):
            if row['count']>timeline[i]['count']:timeline[i].update(count=row['count'],machines=row['machines'])
    return dict(timeline=timeline,intervals=intervals,shortages=shortages,stats=dict(
        max_peak=peak,avg_load=round(work/finish,2) if finish else 0,total_hours=work,
        skilled_active=available,peak_shortage=max(0,peak-available),peak_time=peak_at,
        shortage_minutes=round(shortage_hours*60,6),shortage_person_minutes=round(shortage_work*60,6)))
