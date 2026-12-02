"""Read-only order-master windows and stage envelopes; no invented sub-schedules."""
from __future__ import annotations

from .order_dates import absolute_date


def catalog(f):
    active=f.db.order_flow_settings.find_one({'_id':'active'}) or {}
    return {'selected_id':active.get('program_id'), 'plans':[
        dict(id=p['_id'],name=p.get('history_name') or p['name'],units=p.get('total_units',0))
        for p in f.db.order_flow_programs.find({'status':'ready','deleted_at':{'$exists':False}}).sort('created_at',-1).limit(100)]}


def overview(f, program_id):
    from . import order_flow
    p=f.db.order_flow_programs.find_one({'_id':program_id,'status':'ready','deleted_at':{'$exists':False}})
    if not p:raise ValueError('订单总计划不存在，请重新选择')
    origin=absolute_date(p['origin_at']).timestamp();ds=p['dataset_id']
    chains=p['chain_ids'];positions={cid:i for i,cid in enumerate(chains)}
    business={}
    for collection in ('df_work_orders','df_purchase_orders','df_assembly_batches','df_delivery_demands','df_order_lines'):
        for row in f.db[collection].find({'dataset_id':ds}):
            if row.get('chain_id') in positions:business[row['_id']]=row['chain_id']
    plans=[]
    if p.get('delivery_override'):
        import json
        from metaforge.data_foundation.artifacts import ArtifactStore
        plans.append(json.loads(ArtifactStore(f.artifact_root).verify(p['delivery_override']).read_text(encoding='utf-8')))
    elif p.get('plan_revision_id'):
        plans.append(order_flow._program_plan(f,p))
    # Production-only programs have no combined plan yet. Read their actual
    # published revisions without triggering production/assembly calculation.
    published={};combined=bool(plans)
    for chain in f.db.df_chains.find({'dataset_id':ds,'_id':{'$in':chains}}):
        published[chain['_id']]=chain.get('published',{})
        if not combined and chain.get('published',{}).get('production'):
            plans.append(f.workflow.revision_plan(ds,chain['published']['production']))
    spans={};seen=set()
    for plan in plans:
        tasks={t['id']:t for t in plan['tasks']}
        task_chains={}
        for tid,t in tasks.items():
            ref=t.get('source_ref',{})
            cid=business.get(ref.get('business_id')) or business.get(ref.get('batch_id')) or business.get(t.get('order_id'))
            if cid:task_chains[tid]={cid}
        for group in plan.get('route_groups',[]):
            linked=set().union(*(task_chains.get(tid,set()) for tid in group.get('delivery_tasks',[])))
            for key in ('loading_task','return_task'):
                if group.get(key) and linked:task_chains[group[key]]=linked
        for slot in plan.get('schedule',[]):
            t=tasks.get(slot['task_id'])
            if not t:continue
            kind=t['kind'];stage={'loading':'delivery','return':'delivery','transport':'material'}.get(kind,kind)
            if stage not in {'production','assembly','delivery','material'}:continue
            for cid in task_chains.get(t['id'],set()):
                # Draft delivery input can contain placeholders, never published routes.
                if stage=='delivery' and not (p.get('delivery_override') or published.get(cid,{}).get('delivery')):continue
                key=(cid,stage,t['id'])
                if key in seen:continue
                seen.add(key);spans.setdefault((cid,stage),[]).append((float(slot['start_at']),float(slot['end_at'])))
    batches=[]
    if len(chains)!=len(p['global_batches']):raise ValueError('订单批次与总计划窗口不一致')
    for i,(cid,budget) in enumerate(zip(chains,p['global_batches'])):
        def at(key):return origin+float(budget[key])*3600
        name='、'.join(map(str,budget.get('order_ids') or [])) or f'批次{i+1}'
        rows=[dict(id=cid+':budget',stage='budget',name='生产＋组装总窗口',start_at=at('production_start_h'),end_at=at('production_end_h'),status='window')]
        for stage,label in [('material','来料衔接'),('production','生产'),('assembly','组装'),('delivery','配送')]:
            slots=spans.get((cid,stage),[])
            row=dict(id=cid+':'+stage,stage=stage,name=label,status='scheduled' if slots else 'pending',
                     start_at=min((s[0] for s in slots),default=None),end_at=max((s[1] for s in slots),default=None))
            if stage=='delivery':row.update(window_start=at('dispatch_start_h'),window_end=at('return_end_h'))
            rows.append(row)
        batches.append(dict(id=cid,name=name,rows=rows))
    return dict(id=p['_id'],name=p.get('history_name') or p['name'],revision=p['revision'],origin_at=origin,
        units=p.get('total_units',0),batches=batches,execution_ready=bool(p.get('baseline_id')),
        source='order_master_plan',time_basis='original',selection=p.get('selection',{}))
