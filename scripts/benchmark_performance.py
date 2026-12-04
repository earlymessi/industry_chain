"""Read-only business snapshot benchmark. Outputs never replace published plans.

Run: python scripts/benchmark_performance.py
Online chat/page measurements are exercised separately through the actual UI.
"""
from __future__ import annotations

import copy
import json
import os
from pathlib import Path
import sys
from types import SimpleNamespace
from uuid import uuid4

ROOT=Path(__file__).resolve().parents[1]
sys.path[:0]=[str(ROOT/'src'),str(ROOT/'Scheduletool'),str(ROOT)]
sys.stdout.reconfigure(encoding='utf-8')


def main():
    from dotenv import load_dotenv
    load_dotenv(ROOT/'.env')
    from metaforge.services import order_flow,order_stages
    from metaforge.services.performance import recent
    from metaforge.services.supply_history import fingerprint,plain
    from metaforge.utils.compare_solvers import compare_solvers
    from metaforge.utils.objectives import DEFAULT_WEIGHTS
    from metaforge.utils.problem_builder import build_problem_from_custom_jobs,apply_downtime_blocks
    from metaforge.utils.solver_registry import list_solver_ids
    from metaforge.services.event_reschedule import dispatch_event_reschedule
    import numpy as np
    import pandas as pd

    import argparse
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--resume',type=Path,help='Resume an owned benchmark output directory')
    options=parser.parse_args()
    if options.resume and not options.resume.resolve().is_relative_to((ROOT/'.integration').resolve()):
        raise ValueError('恢复目录必须位于本项目.integration中')
    run_id=options.resume.name.removeprefix('performance-') if options.resume else 'audit-'+uuid4().hex[:12]
    os.environ['METAFORGE_PERFORMANCE_RUN_ID']=run_id
    scratch=options.resume or ROOT/'.integration'/('performance-'+run_id);scratch.mkdir(parents=True,exist_ok=True)
    f=order_flow.service();program=order_flow.current(f)
    if not program:raise RuntimeError('请先保存订单总计划')
    program=f.db.order_flow_programs.find_one({'_id':program['_id']})
    original=fingerprint(plain(program))
    snapshot=next(s for s in order_stages.snapshots(f,program) if s['work_orders'])
    windows={w['chain_id']:w for w in order_stages.requirements(f,program)['windows']}
    window=windows[snapshot['chain']['_id']]
    machines={r['_id']:int(r['code'].split('_')[-1]) for r in snapshot['resources'] if r['kind']=='machine'}
    jobs=[]
    for w in snapshot['work_orders']:
        from metaforge.data_foundation.workflow import dec
        quantity=int(dec(w['quantity']));tasks=[]
        for op in w['routing_snapshot']['operations']:
            choices=[machines[r] for r in op['resources']]
            tasks.append(dict(name=op['name'],machine_id=choices[0],machine_options=choices,
                duration=(float(op['seconds'])*quantity+float(op['setup_seconds']))/3600,
                agv_time=float(op.get('agv_seconds',0))/3600,duration_input_mode='manual'))
        jobs.append(dict(name=w['name'],quantity=quantity,priority=10,material_arrival=0,
                         due_date=(window['production_due_at']-window['start_at'])/3600,tasks=tasks))
    problem,_,_=build_problem_from_custom_jobs(jobs,instance_name=run_id)
    config=f.db.resource_config.find_one({'_id':'global_config'}) or {}
    config.pop('_id',None)
    config['price_origin_at']=program['origin_at'].isoformat()
    apply_downtime_blocks(problem,config)
    weights=dict(DEFAULT_WEIGHTS)
    # Explicit smoke profile: do not present short RL training as default-budget performance.
    params={'ts':{'max_iterations':60,'neighbors_sample':20},
        'ga':{'population_size':24,'generations':30},'sa':{'max_iterations':300},
        'aco':{'num_ants':10,'iterations':20},'q':{'episodes':20},
        'dqn-naive':{'episodes':8},'dqn-replay':{'episodes':8},
        'neuroevo':{'pop_size':10,'generations':5},'ppo':{'episodes':8}}
    report=dict(run_id=run_id,program_id=program['_id'],units=program['total_units'],
                production_jobs=len(jobs),production_operations=sum(len(j['tasks']) for j in jobs),
                profile='轻量全算法实测；不是默认训练预算',solver_params=params,weights=weights,
                scratch=str(scratch))
    input_hash=fingerprint(plain(dict(program=program,jobs=jobs,resource_config=config,weights=weights,solver_params=params)))
    manifest=scratch/'input-fingerprint.json'
    if options.resume:
        if not manifest.exists() or json.loads(manifest.read_text(encoding='utf-8')).get('input_hash')!=input_hash:
            raise ValueError('实测输入指纹缺失或业务输入已变化，请开始新的一轮测试')
    else:
        manifest.write_text(json.dumps({'input_hash':input_hash,'program_id':program['_id']}),encoding='utf-8')
    report['input_hash']=input_hash
    print('PRODUCTION',report['production_jobs'],report['production_operations'],flush=True)
    results_path=scratch/'production-results.json'
    results=json.loads(results_path.read_text(encoding='utf-8')) if options.resume and results_path.exists() else compare_solvers(
        [s for s in list_solver_ids() if s!='fcfs'],problem,weights=weights,resource_config=config,
        random_seed=42,solver_params=params,include_benchmark=True)
    (scratch/'production-results.json').write_text(json.dumps(plain(results),ensure_ascii=False,indent=2),encoding='utf-8')
    report['production']={k:{field:v.get(field) for field in ['name','runtime_sec','score','benchmark_score','improvement_pct','error']} for k,v in results.items()}
    selected=next(v for v in results.values() if v.get('gantt_data') and not v.get('error'))
    interrupted=next(op for op in selected['gantt_data'] if op['end']>op['start'])
    fault=(interrupted['start']+interrupted['end'])/2
    envelope=dict(event_type='machine_breakdown',base_jobs=jobs,
        params=dict(machine_id=interrupted['machine_id'],breakdown_start=fault,breakdown_duration=1/6,freeze_time=fault),
        reschedule_options=dict(solvers=['spt'],weights=weights,random_seed=42,
            baseline_gantt=selected['gantt_data'],baseline_solver=selected['id'],resource_config=config))
    fault_path=scratch/'fault-result.json'
    event=json.loads(fault_path.read_text(encoding='utf-8')) if options.resume and fault_path.exists() else dispatch_event_reschedule(envelope)
    report['reschedule']={'error':event.get('error'),'performance':event.get('performance')}
    (scratch/'fault-result.json').write_text(json.dumps(plain(event),ensure_ascii=False),encoding='utf-8')

    print('ORDER',flush=True)
    history_key=program.get('history_id') or program.get('selection',{}).get('history_id')
    saved=f.db.supply_schedule_runs.find_one({'_id':history_key}) if history_key else None
    if not saved:saved=f.db.supply_schedule_runs.find_one({'deleted_at':{'$exists':False}},sort=[('created_at',-1)])
    inputs=copy.deepcopy(saved['payload']);order_dir=scratch/'order';order_dir.mkdir(exist_ok=True)
    from metaforge.services.order_dates import absolute_date
    origin=absolute_date(inputs['origin_at']);settings=inputs['parameters'];products=settings['products'];fleet=settings['vehicles']
    demand=[]
    for order in inputs['orders']:
        qty={str(i['product_id']):i['quantity'] for i in order['items']}
        demand.append([qty.get(str(p['product_id']),0) for p in products]+[(absolute_date(order[k])-origin).total_seconds()/3600 for k in ['window_start','window_end']])
    pd.DataFrame(demand).to_excel(order_dir/'retailsneed.xlsx',header=False,index=False)
    pd.DataFrame(np.array(settings['travel_minutes'])/60).to_excel(order_dir/'traveltime.xlsx',header=False,index=False)
    from metaforge.services.vehicle_availability import available_hours
    cols=[[p['takt_minutes']/60 for p in products],[p['production_cost'] for p in products],[p['pallet'] for p in products],
          [v['capacity'] for v in fleet],[v['fixed_cost'] for v in fleet],[v['variable_cost'] for v in fleet],
          [available_hours(v,origin) for v in fleet]]
    pd.DataFrame({i:pd.Series(c) for i,c in enumerate(cols)}).to_excel(order_dir/'other.xlsx',header=False,index=False)
    from Scheduletool.fuxian import KDCEA
    if options.resume and (order_dir/'metrics.json').exists():
        report['order']=json.loads((order_dir/'metrics.json').read_text(encoding='utf-8'))
        observations=recent(300,action='order.solve',run_id=run_id)
        if observations:report['order']['performance']={'duration_sec':observations[0]['duration_sec']}
    else:
        report['order']=KDCEA(SimpleNamespace(instance=str(order_dir),outdir=str(order_dir),seed=42,run_id=1,
            max_iteration=50,population_num=100,max_seconds=30,performance_orders=len(inputs['orders']),
            performance_units=sum(i['quantity'] for o in inputs['orders'] for i in o['items'])))

    print('LOGISTICS',flush=True)
    from metaforge.operations import history
    from zhenjie import shili_run2 as engine
    from zhenjie.app import OUTPUT_PATH_KEYS,ORDER_FIELDS,CHAIN_FIELDS
    from zhenjie.result_versions import status
    for delivery in sorted(history.records('delivery'),key=lambda row:row['created_at'],reverse=True):
        source=history.delivery_dataset(delivery['id'])/'zhenjie'
        publication=status(source)
        if publication.get('verified') and publication.get('effective_config'):
            cfg=publication['effective_config'];break
    else:raise RuntimeError('没有带完整输入版本的物流历史可进行实测')
    frames=[pd.read_csv(source/f'customers_day{day}.csv') for day in range(1,int(cfg['T'])+1)]
    target=scratch/'delivery';target.mkdir(exist_ok=True)
    overrides={**cfg,'N_RUNS':1,'N_PARTICLES':20,'N_ITERS':50,'ALNS_ITERS':50}
    for key in OUTPUT_PATH_KEYS:overrides[key]=str(target/Path(engine.CFG[key]).name)
    overrides['CSV_PATTERN']=str(target/'customers_day{}.csv')
    delivery_result=engine.run_pipeline(overrides,day_frames=frames)
    report['logistics']={'source_history':delivery['id'],'rows':sum(len(frame) for frame in frames),
                         'performance':delivery_result['performance'],'calendar_multi_trip':delivery_result.get('calendar_multi_trip')}
    report['business_program_unchanged']=fingerprint(plain(f.db.order_flow_programs.find_one({'_id':program['_id']})))==original
    report['records']=recent(300,run_id=run_id)
    (scratch/'report.json').write_text(json.dumps(plain(report),ensure_ascii=False,indent=2),encoding='utf-8')
    (ROOT/'.integration/performance-latest.json').write_text(json.dumps(plain(report),ensure_ascii=False,indent=2),encoding='utf-8')
    print('REPORT',str(scratch/'report.json'),flush=True)
    assert report['business_program_unchanged']
    assert not any(row.get('error') for row in report['production'].values()),report['production']
    assert not event.get('error'),event.get('error')


if __name__=='__main__':main()
