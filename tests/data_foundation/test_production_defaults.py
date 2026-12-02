from test_mongo_integration import foundation
from test_order_stages import make_program
from metaforge.services import order_stages,production_defaults


def test_recommended_routes_reach_native_jobs_and_all_five_resource_inputs(foundation):
    f=foundation;p=make_program(f)
    p=f.db.order_flow_programs.find_one({'_id':p['_id']})
    ids=order_stages.associate_production(f,p)
    doc=f.db.work_orders.find_one({'shared_program_id':p['_id']})
    assert sorted(len(job['tasks']) for job in doc['jobs'])==[6,7]
    assert all(job['bom'] for job in doc['jobs'])
    assert all(task['setup_time']>0 and task['unit_time']>0 for job in doc['jobs'] for task in job['tasks'])
    assert all(task['agv_time']>0 for job in doc['jobs'] for task in job['tasks'][1:])
    cfg=f.db.resource_config.find_one({'_id':'global_config'})
    assert len(p['production_resource_defaults'])==13
    for row in p['production_resource_defaults']:
        assert cfg['machine_powers'][str(row['id'])]>0
        assert cfg['maintenance_limits'][str(row['id'])]>0
        assert f.db.machines_layout.find_one({'id':row['id']})
    assert len(cfg['agv_travel_times'])==13*12
    for work in f.db.df_work_orders.find({'dataset_id':p['dataset_id']}):
        ops=work['routing_snapshot']['operations']
        assert [op['predecessors'] for op in ops]==[[]]+[[ops[i-1]['id']] for i in range(1,len(ops))]


def test_multiple_lots_compete_for_shared_machines_and_overlap_is_rejected(foundation):
    from datetime import datetime,timedelta,timezone
    from test_order_flow import make_orders
    from metaforge.services import order_flow
    from metaforge.data_foundation import compiler
    from metaforge.operations.models import new_state
    from metaforge.operations.plans import normalize_plan
    from metaforge.operations.validator import validate
    f=foundation;origin=datetime.now(timezone.utc)+timedelta(days=1);make_orders(f,origin)
    f.db.legacy_supply_order_items.update_many({}, {'$set':{'quantity':40}})
    p=order_flow.from_supply(['1001','1002'],origin,[dict(order_ids=['1001','1002'],production_start_h=0,production_end_h=24,dispatch_start_h=24,return_end_h=30)],f=f)
    snap=f.workflow.snapshot(p['dataset_id'],p['chain_ids'][0])
    assert len(snap['work_orders'])==8
    assert sum(float(w['quantity'].to_decimal()) for w in snap['work_orders'])==160
    assert all(float(w['quantity'].to_decimal())==20 for w in snap['work_orders'])
    operations=[o for w in snap['work_orders'] for o in w['routing_snapshot']['operations']]
    assert any(set(a['resources']) & set(b['resources']) for a in operations for b in operations if a['id']!=b['id'])
    plan,_=compiler.solve(compiler.production(snap),snap,'spt')
    report=production_defaults.contention_report(snap,plan)
    assert report['unconstrained_overlap_pairs']>0
    assert report['queued_tasks']>0
    assert report['final_overlap_pairs']==0
    # Deliberately overlap two lots of the same operation: the independent
    # validator must reject it, rather than only trusting a solver's score.
    from copy import deepcopy
    broken=deepcopy(plan['schedule'])
    task_map={t['id']:t for t in plan['tasks']}
    a=next(s for s in broken if task_map[s['task_id']]['source_ref']['operation_id']=='cabinet_0')
    b=next(s for s in broken if s['task_id']!=a['task_id'] and task_map[s['task_id']]['source_ref']['operation_id']=='cabinet_0')
    b.update(resource_id=a['resource_id'],start_at=a['start_at'],end_at=a['end_at'])
    result=validate(new_state(normalize_plan(plan),plan['start_at']),{'schedule':broken,'routes':[]},plan['start_at'])
    assert not result['passed'] and any(v['code']=='exclusive' for v in result['violations'])
