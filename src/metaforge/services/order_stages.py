"""User-owned stage scheduling on the immutable demand of an order program."""
from __future__ import annotations

import copy
import json
import math
from datetime import datetime, timezone
from io import BytesIO

from bson import ObjectId

from metaforge.data_foundation import compiler
from metaforge.data_foundation.artifacts import ArtifactStore, compact_validation
from metaforge.data_foundation.repository import bson_value, json_value
from metaforge.data_foundation.workflow import dec, digest, uid

STAGES = ('production', 'assembly', 'delivery')


def configured_machines(snapshot, work, operation, task):
    """Resolve user choices against plant capability, not the recommendation list."""
    numbers=list(task.get('machine_options') or [])
    if task.get('machine_id') is not None and task['machine_id'] not in numbers:
        numbers.insert(0,task['machine_id'])
    if not numbers:raise ValueError('请在生产子系统配置候选机台')
    resources={r['code']:r for r in snapshot['resources'] if r['kind']=='machine'}
    chosen=[]
    for value in numbers:
        try:
            number=int(value)
            if isinstance(value,bool) or float(value)!=number or number<0:raise ValueError
        except (TypeError,ValueError,OverflowError):
            raise ValueError('机台编号须为非负整数') from None
        resource=resources.get('machine_'+str(number))
        if not resource:raise ValueError(f'机台{number}尚未在生产资源中登记')
        if resource['site_id']!=work['site_id'] or operation['id'] not in resource['capabilities']:
            raise ValueError(f'机台{number}不属于该生产工厂或不具备{operation["name"]}能力，请先维护生产资源')
        if resource['_id'] not in chosen:chosen.append(resource['_id'])
    return chosen


def manual(program):
    return program.get('workflow_mode') == 'manual_stages'


def merged_stock(plans):
    result={}
    for plan in plans:
        for row in plan.get('stock',[]):
            key=(row['material_id'],row['location'])
            if key not in result:result[key]={**row,'quantity':0}
            result[key]['quantity']+=row['quantity']
    return list(result.values())


def program_plan(f, program):
    revision=f.workflow.get('plan_revisions',program['dataset_id'],program['plan_revision_id'])
    if revision.get('result_kind')=='delivery_input' and revision.get('status')=='draft':
        plan=json.loads(ArtifactStore(f.artifact_root).verify(revision['artifact']['sha256']).read_text(encoding='utf-8'))
        if digest(plan)!=revision['output_hash']:raise ValueError('配送输入快照校验失败')
        return plan
    return f.workflow.revision_plan(program['dataset_id'],program['plan_revision_id'])


def snapshots(f, program):
    return [f.workflow.snapshot(program['dataset_id'], c) for c in program['chain_ids']]


def states(f, program):
    rows = snapshots(f, program)
    out = {}
    for stage in STAGES:
        count = sum(bool(s['chain']['published'].get(stage)) or (stage=='production' and not s['work_orders']) for s in rows)
        if stage == 'delivery' and program.get('delivery_override'):
            count = len(rows)
        out[stage] = {'status': 'ready' if count == len(rows) else 'partial' if count else 'pending',
                      'completed': count, 'total': len(rows)}
        if stage=='production':out[stage]['required']=any(s['work_orders'] for s in rows)
    return out


def assembly_estimate(snapshot):
    """Capacity/calendar-aware standard-work preview; never publishes a result."""
    raw = compiler.base_plan(snapshot)
    for batch in snapshot['assembly_batches']:
        terminals=[]
        for unit in batch['unit_ids']:
            _,terminal=compiler.routing_tasks(raw, batch, batch['routing_snapshot'], 1, batch['_id'],
                                              'assembly', raw['start_at'], unit)
            terminals.append(terminal)
        raw['orders'].append(dict(id=batch['_id'],name='组装能力预估',quantity=float(dec(batch['quantity'])),
                                  due_at=None,priority=10,fulfillment_stage='production',completion_task_ids=terminals))
    compiler.resource_rows(raw, snapshot)
    plan, _ = compiler.solve(raw, snapshot)
    return max((s['end_at'] for s in plan['schedule']), default=raw['start_at']) - raw['start_at']


def requirements(f, program):
    materials = {m['_id']: m for m in f.db.df_materials.find({'dataset_id': program['dataset_id']})}
    sites = {s['_id']: s['name'] for s in f.db.df_sites.find({'dataset_id': program['dataset_id']})}
    parts, windows, operations = [], [], {}
    for index, snapshot in enumerate(snapshots(f, program)):
        window = program['global_batches'][index]
        origin = program['origin_at'].timestamp()
        deadline = origin + float(window['production_end_h']) * 3600
        estimate = assembly_estimate(snapshot)
        transport = max((sum(float(s['transport'].get(k, 0)) for k in
                            ('travel_seconds', 'loading_seconds', 'unloading_seconds'))
                         for s in snapshot['work_orders'] if s.get('transport')), default=0)
        windows.append(dict(chain_id=snapshot['chain']['_id'], name=snapshot['chain']['name'],
                            start_at=origin + float(window['production_start_h']) * 3600,
                            production_due_at=deadline-estimate-transport,
                            assembly_start_at=deadline-estimate, finished_due_at=deadline,
                            assembly_minutes=estimate/60, inbound_minutes=transport/60,
                            feasible=deadline-estimate-transport >= origin+float(window['production_start_h'])*3600,
                            advisory=True))
        for supply in snapshot['work_orders'] + snapshot['purchase_orders']:
            material = materials[supply['material_id']]
            batch = next(b for b in snapshot['assembly_batches'] if b['_id'] == supply['batch_id'])
            line = next(l for l in batch['bom_snapshot']['lines'] if l['id'] == supply['bom_line_id'])
            parts.append(dict(id=supply['_id'], chain_id=snapshot['chain']['_id'], batch_id=batch['_id'],
                              product=materials[batch['product_id']]['name'], code=material['code'], name=material['name'],
                              quantity=float(dec(supply['quantity'])), per_unit=float(dec(line['per_unit'])),
                              uom=supply['uom'], source='自制' if supply in snapshot['work_orders'] else '外协',
                              site=sites[supply['site_id']], operation_id=line['consume_operation_id']))
        for batch in snapshot['assembly_batches']:
            for op in batch['routing_snapshot']['operations']:
                operations[op['id']] = dict(id=op['id'], name=op['name'], minutes=float(op['seconds'])/60,
                                             resources=list(op['resources']), allowed_resources=[r['_id'] for r in snapshot['resources'] if r['kind']=='station' and op['id'] in r['capabilities']])
    return dict(parts=parts, windows=windows, operations=list(operations.values()),
                resources=[dict(id=r['_id'], name=r['name']) for r in
                           f.db.df_resources.find({'dataset_id': program['dataset_id'], 'kind': 'station'})])


def associate_production(f, program):
    """Create editable demand drafts only on explicit association; no solver here."""
    ids = []
    from .production_defaults import ensure_resources
    ensure_resources(f,program)
    windows = {w['chain_id']: w for w in requirements(f, program)['windows']}
    for snapshot in snapshots(f, program):
        chain = snapshot['chain']['_id']
        if not snapshot['work_orders']:continue
        existing = f.db.work_orders.find_one({'shared_chain_id': chain})
        if existing:
            if existing.get('status')=='pending':
                jobs=copy.deepcopy(existing['jobs'])
                for job in jobs:
                    job['due_date']=(windows[chain]['production_due_at']-windows[chain]['start_at'])/3600
                f.db.work_orders.update_one({'_id':existing['_id']},{'$set':{'jobs':jobs}})
            ids.append(str(existing['_id'])); continue
        origin = windows[chain]['start_at']
        jobs = []
        material_map = {m['_id']: m for m in snapshot['materials']}
        resource_map = {r['_id']: int(r['code'].split('_')[-1]) for r in snapshot['resources'] if r['kind']=='machine'}
        for w in snapshot['work_orders']:
            qty = int(dec(w['quantity']))
            tasks = []
            for op in w['routing_snapshot']['operations']:
                choices = [resource_map[r] for r in op['resources']]
                tasks.append(dict(name=op['name'], machine_id=choices[0], machine_options=choices,
                                  unit_time=float(op['seconds'])/3600, setup_time=(float(op['setup_seconds'])-float(op.get('agv_seconds',0)))/3600,
                                  agv_time=float(op.get('agv_seconds',0))/3600,agv_time_source='route',duration_input_mode='parameters',
                                  quantity=qty, duration=(float(op['seconds'])*qty+float(op['setup_seconds']))/3600))
            jobs.append(dict(job_id=w['_id'], work_order_id=w['_id'], name=w['name'], quantity=qty,
                             output_material_id=material_map[w['material_id']]['code'], priority=10,
                             material_arrival=0, due_date=(windows[chain]['production_due_at']-origin)/3600,
                             tasks=tasks, bom=[dict(material_id=r['code'],quantity_per_unit=float(dec(r['per_unit'])),consume_mode='job_start') for r in w['routing_snapshot'].get('raw_materials',[])]))
        doc = dict(_id=ObjectId(), plan_name=program['name']+' · '+snapshot['chain']['name']+' · 部件生产',
                   status='pending', jobs=jobs, schedule_results={}, time_unit='hours',
                   production_parameter_mode='recommended', production_recommendations=copy.deepcopy(jobs),
                   shared_origin_at=datetime.fromtimestamp(origin, timezone.utc), shared_dataset_id=program['dataset_id'],
                   shared_chain_id=chain, shared_program_id=program['_id'], created_at=datetime.now(timezone.utc))
        f.db.work_orders.insert_one(doc); ids.append(str(doc['_id']))
    program['production_plan_ids'] = ids
    f.db.order_flow_programs.update_one({'_id': program['_id']}, {'$set': {'production_plan_ids': ids}})
    return ids


def clear_downstream(program, stage):
    for key in ('baseline_id', 'delivery_override', 'native_delivery_history_id', 'native_upstream_hash'):
        program.pop(key, None)
    if stage == 'production':
        program.pop('assembly_record_id', None)
    program.pop('delivery_record_id', None)
    program['task_count']=0
    program['revision'] += 1


def store_revision(f, program, snapshot, plan, module, routing_updates=None):
    """Persist one chosen stage and invalidate dependants in the same transaction."""
    from metaforge.services import order_flow as flow
    from metaforge.data_foundation.domain import ChainCommand
    ds, chain = program['dataset_id'], snapshot['chain']['_id']
    artifact = ArtifactStore(f.artifact_root).put(BytesIO(json.dumps(plan, ensure_ascii=False).encode()))
    cmd = flow.command(f, ds, chain, ChainCommand)
    def mutation(session, now):
        current = f.workflow.require_chain(cmd, session)
        if f.workflow.snapshot(ds, chain, session)['source_hash'] != snapshot['source_hash']:
            raise ValueError('计算期间订单或资源变化，请重新计算')
        for collection, rows in (routing_updates or {}).items():
            for row in rows:
                f.db['df_'+collection].update_one({'_id': row['_id']},
                    {'$set': bson_value({'routing_snapshot': row['routing_snapshot'], 'updated_at': now}), '$inc': {'revision': 1}}, session=session)
        updated = f.workflow.snapshot(ds, chain, session)
        logical = chain+':'+module
        counter = f.db.df_plans.find_one_and_update({'_id': logical, 'dataset_id': ds},
                    {'$inc': {'next_revision': 1}, '$setOnInsert': {'module': module, 'chain_id': chain}},
                    upsert=True, return_document=True, session=session)
        published = {k:v for k,v in current['published'].items() if STAGES.index(k)<STAGES.index(module)}
        revision = f.workflow.insert('plan_revisions', dict(chain_id=chain, plan_id=logical,
                    revision_no=counter['next_revision'], module=module, status='published', result_kind='schedule',
                    basis_hash=f.workflow.stage_hash(updated, module), source_hash=updated['source_hash'],
                    output_hash=digest(plan), artifact=artifact, upstream_versions=copy.deepcopy(published),
                    algorithm='子系统配置排程', task_count=len(plan['tasks'])), ds, now, 'order_flow', session, 'pr')
        published[module] = revision['_id']
        return f.workflow.touch(current, session, now, published=published, latest_baseline_id=None)
    f._execute(cmd, 'order_flow', 'stage.saved', mutation)


def project(f, program):
    """Expose only saved results; input artifacts never become executable baselines."""
    from metaforge.services import order_flow as flow
    rows = snapshots(f, program)
    program['stages'] = states(f, program)
    assembly_ready = program['stages']['assembly']['status'] == 'ready'
    if assembly_ready:
        plans = [compiler.delivery(s, f.workflow.revision_plan(program['dataset_id'], s['chain']['published']['assembly'])) for s in rows]
        plan = copy.deepcopy(plans[0])
        for key in ('tasks','orders','schedule','supplies','route_groups','routes','stock'):
            plan[key] = [v for p in plans for v in p.get(key, [])]
        plan['stock']=merged_stock(plans)
        plan['resources'] = list({r['id']:r for p in plans for r in p['resources']}.values())
        plan['travel_seconds'] = {k:v for p in plans for k,v in p['travel_seconds'].items()}
        snapshot = copy.deepcopy(rows[0])
        for key in ('work_orders','purchase_orders','assembly_batches','delivery_demands','flow_links'):
            snapshot[key] = [v for s in rows for v in s[key]]
        # Check the complete upstream together, including cross-batch shared resources.
        from metaforge.operations.plans import normalize_plan
        from metaforge.operations.models import new_state
        from metaforge.operations.validator import validate
        upstream = copy.deepcopy(plan)
        upstream['tasks'] = [t for t in plan['tasks'] if t['kind'] not in {'loading','delivery','return'}]
        upstream['route_groups']=[]; upstream['routes']=[]
        upstream['orders']=[o for o in plan['orders'] if o.get('fulfillment_stage')=='production']
        upstream=normalize_plan(upstream)
        report = validate(new_state(upstream, plan['start_at']), {'schedule':plan['schedule'], 'routes':[]}, plan['start_at'])
        if not report['passed']:
            raise ValueError('跨批生产/组装衔接冲突：'+str(report['violations'][:1]))
        artifact = ArtifactStore(f.artifact_root).put(BytesIO(json.dumps(plan, ensure_ascii=False).encode()))
        revision = uid('pr')
        input_counter=f.db.df_plans.find_one_and_update({'_id':program['_id']+':delivery-input'}, {'$inc':{'next_revision':1}},upsert=True,return_document=True)
        f.db.df_plan_revisions.insert_one(dict(_id=revision, dataset_id=program['dataset_id'], chain_id=program['chain_ids'][0],
            plan_id=program['_id']+':delivery-input', revision_no=input_counter['next_revision'], module='delivery', status='draft', result_kind='delivery_input',
            artifact=artifact, output_hash=digest(plan)))
        program['plan_revision_id']=revision
        flow.project_delivery_orders(f, program, snapshot, plan)
        if not program.get('assembly_record_id'):
            program['assembly_record_id']=flow.archive_stage(f, program, plan, 'assembly', snapshot)
        if program.get('delivery_override'):
            final = json.loads(ArtifactStore(f.artifact_root).verify(program['delivery_override']).read_text(encoding='utf-8'))
            final.update(shared_program_id=program['_id'], shared_revision=program['revision'])
            report=validate(new_state(final, final['start_at']), {'schedule':final['schedule'],'routes':final['routes']},final['start_at'])
            if not report['passed']:raise ValueError('完整计划校验失败：'+str(report['violations'][:1]))
            artifact=ArtifactStore(f.artifact_root).put(BytesIO(json.dumps(final,ensure_ascii=False).encode()))
            revision=uid('pr');baseline=uid('bl')
            final_counter=f.db.df_plans.find_one_and_update({'_id':program['_id']}, {'$inc':{'next_revision':1}},upsert=True,return_document=True)
            f.db.df_plan_revisions.insert_one(dict(_id=revision,dataset_id=program['dataset_id'],chain_id=program['chain_ids'][0],
                plan_id=program['_id'],revision_no=final_counter['next_revision'],module='delivery',status='published',artifact=artifact,output_hash=digest(final)))
            f.db.df_baselines.insert_one(bson_value(dict(_id=baseline,dataset_id=program['dataset_id'],chain_id=program['chain_ids'][0],
                name=program['name'],source_hash=program['input_hash'],published={'delivery':revision},snapshot=snapshot,
                validation=compact_validation(ArtifactStore(f.artifact_root),report),mode='simulation')))
            program.update(baseline_id=baseline,plan_revision_id=revision,task_count=len(final['tasks']))
            program['delivery_record_id']=flow.archive_stage(f,program,final,'delivery',snapshot)
    else:
        program.pop('plan_revision_id',None)
        f.db.legacy_delivery_orders.delete_many({'shared_program_id':program['_id']})
    f.db.order_flow_programs.replace_one({'_id':program['_id']},bson_value(program))


def schedule_assembly(f, program, operations):
    from metaforge.services import order_flow as flow
    from .assembly_materials import check_supply
    check_supply(f,program)
    if states(f, program)['production']['status'] != 'ready':
        raise ValueError('请先在生产子系统完成并保存所有批次的排程')
    rows=snapshots(f,program)
    changes=assembly_changes(rows,operations)
    from metaforge.operations.plans import normalize_plan
    updated_rows=[];sources=[]
    for snapshot in rows:
        updated=copy.deepcopy(snapshot)
        for batch in updated['assembly_batches']:
            for op in batch['routing_snapshot']['operations']:
                op['seconds'],op['resources']=changes[op['id']]
        updated_rows.append(updated)
        sources.append(f.workflow.revision_plan(program['dataset_id'],snapshot['chain']['published']['production']) if snapshot['work_orders'] else compiler.base_plan(snapshot))
    # Schedule all batches together against the same workstations and transport fleet.
    merged=copy.deepcopy(updated_rows[0]);source=copy.deepcopy(sources[0])
    for key in ('work_orders','purchase_orders','assembly_batches','delivery_demands','flow_links'):
        merged[key]=[v for row in updated_rows for v in row[key]]
    for key in ('tasks','orders','schedule','supplies','stock'):
        source[key]=[v for plan in sources for v in plan.get(key,[])]
    source['resources']=list({r['id']:r for plan in sources for r in plan['resources']}.values())
    source['stock']=merged_stock(sources)
    raw=compiler.assembly(merged,source)
    deadlines={b['_id']:program['origin_at'].timestamp()+float(program['global_batches'][i]['production_end_h'])*3600
               for i,row in enumerate(rows) for b in row['assembly_batches']}
    for task in raw['tasks']:
        if task['kind']=='assembly':task['latest_end_at']=deadlines[task['order_id']]
    combined,_=compiler.solve(raw,merged,'original',source['schedule'])
    previews=[]
    for snapshot,updated,production in zip(rows,updated_rows,sources):
        individual=compiler.assembly(updated,production)
        ids={t['id'] for t in individual['tasks']}
        individual['tasks']=[t for t in combined['tasks'] if t['id'] in ids]
        individual['schedule']=[s for s in combined['schedule'] if s['task_id'] in ids]
        previews.append((snapshot,updated,normalize_plan(individual)))
    for snapshot,updated,plan in previews:
        store_revision(f,program,snapshot,plan,'assembly',{'assembly_batches':updated['assembly_batches']})
    clear_downstream(program,'assembly');program.pop('assembly_record_id',None)
    project(f,program)
    return json_value(program)


def assembly_changes(rows,operations):
    allowed={op['id']:op for s in rows for b in s['assembly_batches'] for op in b['routing_snapshot']['operations']}
    changes={}
    for item in operations:
        if not isinstance(item,dict):raise ValueError('组装参数格式无效')
        key=item.get('id')
        try:minutes=float(item.get('minutes',0))
        except (ValueError,TypeError):raise ValueError('工时须为有效数字') from None
        if key not in allowed or key in changes or not math.isfinite(minutes) or minutes<=0:
            raise ValueError('组装工序标识须唯一，单台工时须为正数')
        resources=item.get('resources') or []
        if not isinstance(resources,list) or any(not isinstance(r,str) for r in resources):raise ValueError('工位参数格式无效')
        if not resources or len(set(resources))!=len(resources) or not set(resources)<={r['_id'] for s in rows for r in s['resources'] if r['kind']=='station' and key in r['capabilities']}:
            raise ValueError('请选择具备原工序能力的工位')
        changes[key]=(minutes*60,resources)
    if set(changes)!=set(allowed):raise ValueError('请配置全部组装工序工时与工位')
    return changes


def configure_assembly(f,program,operations):
    """Save planning assumptions before production; no assembly result is created."""
    from metaforge.services import order_flow as flow
    from metaforge.data_foundation.domain import ChainCommand
    rows=snapshots(f,program);changes=assembly_changes(rows,operations)
    previews=[]
    for original in rows:
        updated=copy.deepcopy(original)
        for batch in updated['assembly_batches']:
            for op in batch['routing_snapshot']['operations']:
                op['seconds'],op['resources']=changes[op['id']]
        assembly_estimate(updated)  # Reject unusable configuration before writing anything.
        previews.append((original,updated))
    for original,updated in previews:
        cmd=flow.command(f,program['dataset_id'],original['chain']['_id'],ChainCommand)
        def mutation(session,now):
            current=f.workflow.require_chain(cmd,session)
            if f.workflow.snapshot(program['dataset_id'],original['chain']['_id'],session)['source_hash']!=original['source_hash']:
                raise ValueError('配置期间上游已变化，请刷新')
            for batch in updated['assembly_batches']:
                f.db.df_assembly_batches.update_one({'_id':batch['_id']},{'$set':bson_value({'routing_snapshot':batch['routing_snapshot']}),'$inc':{'revision':1}},session=session)
            return f.workflow.touch(current,session,now,published={k:v for k,v in current['published'].items() if k=='production'},latest_baseline_id=None)
        f._execute(cmd,'order_flow','assembly.configured',mutation)
    clear_downstream(program,'production');project(f,program)
    return json_value(program)
