"""Snapshot and validate the process data actually used by the loaded QMIX environment."""
import math
from collections import defaultdict
from metaforge.operations.sources import fingerprint


def snapshot(environment):
    order=[int(job.index_id) for job in environment.task]
    sites=environment.sites_obj.sites_object_list
    processes=[]
    for index,pid in enumerate(order):
        job=environment.jobs[pid]
        processes.append(dict(id=pid,name=str(job.name),minutes=float(job.time_span),
            predecessors=order[index-1:index],workstations=[int(s.site_id) for s in sites if pid in s.resource_ids_list]))
    result=dict(schema='qmix-native-v1',name='QMIX模型工艺',time_unit='minutes',process_order=order,processes=processes,
        workstations=[dict(id=int(s.site_id),name=f'多能力工位{s.site_id}',position=[float(v) for v in s.absolute_position],
            processes=[int(v) for v in s.resource_ids_list]) for s in sites],
        shared_resources={str(a):{str(b):list(ids) for b,ids in neighbors.items()} for a,neighbors in environment.sites_obj.restrict_dict.items()},
        duration_note='模型原任务顺序；工序占用时间含移动和服务时间')
    result['version']=fingerprint(result)
    return result


def validate(rows, units, contract):
    if contract.get('schema')!='qmix-native-v1':raise ValueError('未知QMIX工艺版本')
    expected=contract['version']
    if fingerprint({k:v for k,v in contract.items() if k!='version'})!=expected:raise ValueError('QMIX工艺快照校验失败')
    definitions={p['id']:p for p in contract['processes']}
    mapped=[];by_key={};by_station=defaultdict(list)
    if not isinstance(units,int) or not 1<=units<=1000:raise ValueError('无效的产品数量（1至1000台）')
    for row in rows:
        if len(row)!=5:raise ValueError('QMIX记录须明确保存工序ID，请重新计算')
        start,duration,station,unit,pid=row
        if any(not isinstance(v,(int,float)) or not math.isfinite(v) for v in row):raise ValueError('QMIX结果包含无效数值')
        if any(int(v)!=v for v in (station,unit,pid)) or not 0<=unit<units or pid not in definitions or station not in definitions[pid]['workstations']:
            raise ValueError('QMIX工位不具备所需工序能力')
        if start<0 or duration<=0:raise ValueError('QMIX工序时间无效')
        key=(int(unit),int(pid))
        if key in by_key:raise ValueError('QMIX同一产品工序重复')
        value=dict(unit=int(unit),process=int(pid),workstation=int(station),offset=float(start),duration=float(duration))
        mapped.append(value);by_key[key]=value;by_station[int(station)].append(value)
    if set(by_key)!={(u,p) for u in range(units) for p in definitions}:
        raise ValueError(f'QMIX结果不完整：需要{units*len(definitions)}道工序，实际{len(rows)}道，请重新计算')
    for value in mapped:
        for previous in definitions[value['process']]['predecessors']:
            pred=by_key[(value['unit'],previous)]
            if pred['offset']+pred['duration']>value['offset']+1e-7:raise ValueError('QMIX工序前置时间冲突')
    for tasks in by_station.values():
        tasks.sort(key=lambda x:x['offset'])
        if any(a['offset']+a['duration']>b['offset']+1e-7 for a,b in zip(tasks,tasks[1:])):raise ValueError('QMIX工位占用重叠')
    for a in mapped:
        for other,ids in contract.get('shared_resources',{}).get(str(a['workstation']),{}).items():
            if a['process'] not in ids:continue
            for b in by_station[int(other)]:
                if a['process']==b['process'] and min(a['offset']+a['duration'],b['offset']+b['duration'])>max(a['offset'],b['offset'])+1e-7:
                    raise ValueError('QMIX共享资源占用重叠')
    return mapped
