"""Editable simulation recommendations, in minutes; not measured shop-floor standards."""
VERSION=3
LOT_SIZE=20
MACHINES=[('laser','激光下料机',12),('punch_laser','冲激复合中心',10),('brake','数控折弯机',7.5),('press','柔性压制成形中心',11),('weld','点焊中心',15),('surface','表面处理线',18),('inspect','尺寸外观检测台',2),('press_rivet','通用压装铆接中心',8),('cnc','数控铣槽加工中心',6)]
ELIGIBILITY={
    'cabinet':[('laser','punch_laser'),('punch_laser',),('brake','press'),('weld',),('surface',),('inspect',)],
    'door':[('laser','punch_laser'),('punch_laser',),('press','press_rivet'),('press',),('press_rivet',),('cnc',),('inspect',)],
}


def eligible(code):
    return ELIGIBILITY.get(code,[('laser','punch_laser'),('cnc',),('cnc',),('cnc','punch_laser'),('surface',),('inspect',)])
RECIPES={
    'cabinet': [('板材开料',1.8,2,12),('数控冲孔',1.2,1.5,8),('折弯成形',2,2,7.5),('点焊加固',1.5,1.5,15),('表面处理',1.8,2,18),('尺寸检验',.7,1,2)],
    'door': [('门板落料',1.4,2,10),('安装孔冲压',.9,1.5,8),('折弯拉伸',2.1,2,11),('内板成形',2,2,9),('铰链补强铆接',1.1,1,6),('密封槽加工',1.5,1.5,5.5),('外观尺寸检验',.6,1,2)],
}


def recipe(code):
    return RECIPES.get(code,[('毛坯下料',1.5,2,10),('粗加工',2.5,2,12),('精加工',2.5,1.5,9),('孔槽加工',1.5,1,7),('去毛刺清理',.8,1,3),('质量检验',.7,1,2)])


def machine(number,name,power):
    return dict(id=number,name=name,x=-120+(number%7)*40,y=7.5,z=-60+(number//7)*40,
                group='MFG',status='idle',power_kw=power,maintenance_hours=12,default_profile_version=VERSION)


def travel(a,b):
    # Simulation layout uses metres, 1 m/s loaded travel; retain a docking allowance.
    if a['id']==b['id']:return 0
    return round((abs(a['x']-b['x'])+abs(a['z']-b['z']))/60+.25,3)


def contention_report(snapshot,plan):
    """Measure real competition; an executable schedule must have zero overlaps."""
    from collections import defaultdict
    from metaforge.data_foundation.compiler import production
    raw=production(snapshot);tasks={t['id']:t for t in raw['tasks']}
    naive={};pending=list(raw['tasks'])
    while pending:
        ready=[t for t in pending if all(p in naive for p in t['predecessors'])]
        if not ready:raise ValueError('生产前置关系存在环')
        for task in ready:
            alt=task['alternatives'][0]
            start=max(task['release_at'],max((naive[p]['end_at'] for p in task['predecessors']),default=raw['start_at']))
            duration=alt.get('setup_seconds',0)+alt['unit_seconds']*task['quantity']
            naive[task['id']]=dict(task_id=task['id'],resource_id=alt['resource_id'],start_at=start,end_at=start+duration)
            pending.remove(task)
    def overlaps(rows):
        by_machine=defaultdict(list);count=0
        for row in rows:by_machine[row['resource_id']].append(row)
        for bookings in by_machine.values():
            bookings.sort(key=lambda r:r['start_at'])
            for i,a in enumerate(bookings):
                for b in bookings[i+1:]:
                    if b['start_at']>=a['end_at']-1e-5:break
                    count+=1
        return count
    actual={s['task_id']:s for s in plan['schedule']};waits=[]
    names={r['_id']:r['name'] for r in snapshot['resources']}
    for key,row in actual.items():
        if key not in tasks:continue
        task=tasks[key]
        ready=max(task['release_at'],max((actual[p]['end_at'] for p in task['predecessors']),default=raw['start_at']))
        wait=(row['start_at']-ready)/60
        if wait>1e-5:waits.append(dict(task=task['name'],resource=names[row['resource_id']],minutes=round(wait,3)))
    return dict(work_orders=len(snapshot['work_orders']),tasks=len(tasks),unconstrained_overlap_pairs=overlaps(naive.values()),
        final_overlap_pairs=overlaps(plan['schedule']),queued_tasks=len(waits),total_wait_minutes=round(sum(w['minutes'] for w in waits),3),
        largest_waits=sorted(waits,key=lambda w:-w['minutes'])[:5],makespan_minutes=round((max(s['end_at'] for s in plan['schedule'])-min(t['release_at'] for t in tasks.values()))/60,3))


def ensure_resources(f,program,*,reset=False):
    rows=program.get('production_resource_defaults') or []
    if not rows:return
    retired=[]
    if reset:
        current={r['id'] for r in rows}
        retired=[r['id'] for r in f.db.machines_layout.find({'$or':[{'default_profile_version':{'$in':[2,3]}},{'group':'MFG','name':{'$regex':r'^(箱体|门体).*设备\d+$'}}]}) if r['id'] not in current]
        if retired:f.db.machines_layout.delete_many({'id':{'$in':retired}})
    for row in rows:
        doc={k:v for k,v in row.items() if k not in {'power_kw','maintenance_hours'}}
        f.db.machines_layout.update_one({'id':row['id']},{'$set' if reset else '$setOnInsert':doc},upsert=True)
    from .resource_config import default_resource_config
    f.db.resource_config.update_one({'_id':'global_config'},{'$setOnInsert':default_resource_config()},upsert=True)
    cfg=f.db.resource_config.find_one({'_id':'global_config'})
    powers=dict(cfg.get('machine_powers') or {});limits=dict(cfg.get('maintenance_limits') or {})
    for number in retired:powers.pop(str(number),None);limits.pop(str(number),None)
    for row in rows:
        key=str(row['id'])
        if reset or key not in powers:powers[key]=row['power_kw']
        if reset or key not in limits:limits[key]=row['maintenance_hours']
    routes={(int(r['from_machine']),int(r['to_machine'])):r for r in cfg.get('agv_travel_times',[]) if r['from_machine'] not in retired and r['to_machine'] not in retired}
    for a in rows:
        for b in rows:
            if a['id']==b['id']:continue
            key=a['id'],b['id']
            if reset or key not in routes:routes[key]=dict(from_machine=a['id'],to_machine=b['id'],travel_minutes=travel(a,b))
    f.db.resource_config.update_one({'_id':'global_config'},{'$set':dict(machine_powers=powers,maintenance_limits=limits,agv_travel_times=list(routes.values()))})
