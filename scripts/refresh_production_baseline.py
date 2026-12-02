"""Refresh the selected order's simulation defaults, verify, then retire old centers.

Run with --apply while the backend is stopped. Original business inputs and mutable
collections are backed up first. Order windows/fleet are reused, not re-optimized.
"""
import argparse
import copy
import json
import os
from pathlib import Path
import sys
from datetime import datetime,timezone
from bson import ObjectId,json_util
from dotenv import load_dotenv

ROOT=Path(__file__).resolve().parents[1]
sys.path.insert(0,str(ROOT))
sys.path.insert(0,str(ROOT/'src'))


def save_production(f,p):
    from metaforge.services import order_stages,order_flow,production_defaults
    from metaforge.data_foundation import compiler
    from metaforge.utils.problem_builder import build_problem_from_custom_jobs
    from metaforge.utils.metrics import compute_schedule_metrics,compute_composite_score
    ids=order_stages.associate_production(f,p)
    for key in ids:
        doc=f.db.work_orders.find_one({'_id':ObjectId(key)})
        snapshot=f.workflow.snapshot(p['dataset_id'],doc['shared_chain_id'])
        problem,_,_=build_problem_from_custom_jobs(doc['jobs'])
        cfg=f.db.resource_config.find_one({'_id':'global_config'}) or {}
        results={};plans={}
        for algorithm in ['spt','ts']:
            plan,_=compiler.solve(compiler.production(snapshot),snapshot,algorithm);plans[algorithm]=plan
            slots={s['task_id']:s for s in plan['schedule']};rows=[]
            for ji,work in enumerate(snapshot['work_orders']):
                for oi,op in enumerate(work['routing_snapshot']['operations']):
                    slot=slots[work['_id']+':'+op['id']]
                    machine=next(r for r in snapshot['resources'] if r['_id']==slot['resource_id'])
                    rows.append(dict(job_id=ji,job_name=work['name'],operation_id=oi,operation_name=op['name'],machine_id=int(machine['code'].split('_')[-1]),
                        start=(slot['start_at']-doc['shared_origin_at'].timestamp())/3600,end=(slot['end_at']-doc['shared_origin_at'].timestamp())/3600,
                        agv_time=doc['jobs'][ji]['tasks'][oi].get('agv_time',0)))
            metrics=compute_schedule_metrics(rows,problem,resource_config={**cfg,'price_origin_at':doc['shared_origin_at'].isoformat()})
            results[algorithm]=dict(id=algorithm,name=algorithm.upper()+'工艺约束排程',algorithm=algorithm.upper(),gantt_data=rows,makespan=metrics['makespan'],metrics=metrics,best_score=compute_composite_score(metrics),time_unit='hours')
        chosen=min(results,key=lambda key:results[key]['best_score']);result=results[chosen]
        contention=production_defaults.contention_report(snapshot,plans[chosen])
        contention['algorithm_makespans_minutes']={key:round(v['makespan']*60,3) for key,v in results.items()}
        fields=dict(jobs=doc['jobs'],schedule_results=results,schedule_result=result,status='done',contention_report=contention)
        order_flow.accept_production(doc,fields,f)
        f.db.work_orders.update_one({'_id':doc['_id']},{'$set':fields})
        print('PRODUCTION',key,json.dumps(contention,ensure_ascii=False),flush=True)
    return f.db.order_flow_programs.find_one({'_id':p['_id']})


def refresh(f,backup_root,*,native_root=None):
    from metaforge.services import order_flow,order_stages,product_bom,production_defaults,supply_history,history_management
    from metaforge.services.supply_validation import assert_snapshot_current
    from metaforge.data_foundation import runtime
    from metaforge.operations import history
    runtime.configure(f)
    settings=f.db.order_flow_settings.find_one({'_id':'active'}) or {}
    old=f.db.order_flow_programs.find_one({'_id':settings.get('program_id')})
    if not old or old.get('status')!='ready':raise ValueError('请先选择有效的订单总体计划')
    source=f.db.supply_schedule_runs.find_one({'_id':old.get('history_id') or old.get('selection',{}).get('history_id')})
    if not source:raise ValueError('当前订单缺少可核验的历史输入')
    ids=[o['order_id'] for o in old['orders']]
    assert_snapshot_current(source['payload'],list(f.db.legacy_supply_orderinfo.find({'order_id':{'$in':ids}})),list(f.db.legacy_supply_order_items.find({'order_id':{'$in':ids}})),list(f.db.legacy_supply_productinf.find()),list(f.db.legacy_supply_vehicleinf.find()))
    # Every overwritten collection is exported before the first business write.
    backup_root=Path(backup_root);backup_root.mkdir(parents=True,exist_ok=False)
    for name in ['supply_schedule_runs','work_orders','assembly_schedule_runs','order_flow_programs','order_flow_settings','machines_layout','resource_config','materials_inventory','product_bom_catalog','product_bom_versions','legacy_delivery_orders']:
        (backup_root/(name+'.json')).write_text(json_util.dumps(list(f.db[name].find()),ensure_ascii=False),encoding='utf-8')
    delivery_metadata={r['id']:json.loads((history.record_dir('delivery',r['id'])/'record.json').read_text(encoding='utf-8')) for r in history.records('delivery')}
    (backup_root/'delivery_metadata.json').write_text(json.dumps(delivery_metadata,ensure_ascii=False),encoding='utf-8')
    print('BACKUP',str(backup_root),flush=True)
    try:
        product_ids=sorted({str(i['product_id']) for i in f.db.legacy_supply_order_items.find({'order_id':{'$in':ids}})})
        for pid in product_ids:
            body=product_bom.definition(f,pid)
            if not body['revision']:product_bom.save(f,pid,body,0)
        inputs=copy.deepcopy(source['payload'])
        for key in ['solutions','selected_solution_id','provenance']:inputs.pop(key,None)
        inputs['product_boms']=product_bom.freeze(f,product_ids)
        inputs['production_recipe_version']=production_defaults.VERSION
        selected=old.get('selection',{}).get('solution_id') or source['payload']['selected_solution_id']
        meta=supply_history.save(inputs,source['payload']['solutions'],selected,name='订单计划 '+history.label_time()+' · 新版工艺',database=f.db,provenance='production_recipe_refresh_reused_order_windows')
        p=order_flow.from_supply(ids,old['origin_at'],old['global_batches'],selection={'history_id':meta['id'],'solution_id':selected},source_inputs=inputs,f=f)
        p=f.db.order_flow_programs.find_one({'_id':p['_id']})
        production_defaults.ensure_resources(f,p,reset=True)
        # Explicit simulation inventory: 25% buffer above the selected case's real BOM demand.
        demand={}
        for work in f.db.df_work_orders.find({'dataset_id':p['dataset_id']}):
            for raw in work['routing_snapshot'].get('raw_materials',[]):
                demand[raw['code']]=demand.get(raw['code'],0)+float(raw['per_unit'])*float(work['quantity'].to_decimal())
        for code,quantity in demand.items():
            f.db.materials_inventory.update_one({'id':code},{'$set':{'current_stock':round(quantity*1.25,3),'safe_level':round(quantity*.2,3),'stock_source':'simulation_baseline_v'+str(production_defaults.VERSION)}})
        p=save_production(f,p)
        order_stages.schedule_assembly(f,p,order_stages.requirements(f,p)['operations'])
        print('ASSEMBLY_SAVED',flush=True)
        from zhenjie import app as vehicles
        if native_root is not None:
            native_root=Path(native_root);native_root.mkdir(parents=True,exist_ok=True);vehicles.BASE_DIR=str(native_root)
        vehicles._mongo_client=f.client;vehicles.MONGO_DB_NAME=f.db.name
        vehicles._run_worker(1,{},True)
        if vehicles._job['status']!='done':raise ValueError(vehicles._job['error'])
        p=f.db.order_flow_programs.find_one({'_id':p['_id']})
        from metaforge.operations.models import new_state
        from metaforge.operations.validator import validate
        from metaforge.operations.runtime import advance
        plan=f.workflow.revision_plan(p['dataset_id'],p['plan_revision_id'])
        validation=validate(new_state(plan,plan['start_at']),{'schedule':plan['schedule'],'routes':plan['routes']},plan['start_at'])
        if not validation['passed']:raise ValueError(str(validation['violations'][:3]))
        state,_=advance(new_state(plan,plan['start_at']),max(s['end_at'] for s in plan['schedule'])+1)
        assert all(t['status']=='completed' for t in state['tasks'].values())
        assert all(q>=-1e-6 for q in state['inventory'].values())
        delivered=sum(t['quantity'] for t in plan['tasks'] if t['kind']=='delivery')
        assert delivered==p['total_units']
        # Retire centers only after replacement is fully executable.
        keeps={'supply':{meta['id']},'production':set(p['production_plan_ids']),'assembly':{p['assembly_record_id']},'delivery':{p['delivery_record_id'],p['native_delivery_history_id']}}
        removed={}
        for module,collection in [('supply','supply_schedule_runs'),('production','work_orders'),('assembly','assembly_schedule_runs')]:
            rows=list(f.db[collection].find({'deleted_at':{'$exists':False}},{'_id':1}))
            removed[module]=0
            for row in rows:
                if str(row['_id']) not in keeps[module]:history_management.delete(f,module,str(row['_id']),reason='replaced_by_production_recipe_v'+str(production_defaults.VERSION));removed[module]+=1
        removed['delivery']=0
        for row in history.records('delivery'):
            if row['id'] not in keeps['delivery']:history_management.delete(f,'delivery',row['id'],reason='replaced_by_production_recipe_v'+str(production_defaults.VERSION));removed['delivery']+=1
        f.db.order_flow_programs.update_many({'_id':{'$ne':p['_id']}},{'$set':{'deleted_at':datetime.now(timezone.utc),'deletion_reason':'replaced_by_production_recipe_v'+str(production_defaults.VERSION)}})
        report=dict(program_id=p['_id'],history_id=meta['id'],units=p['total_units'],production_plans=len(p['production_plan_ids']),machines=len(p['production_resource_defaults']),operations_per_part={'cabinet':6,'door':7},tasks=len(plan['tasks']),delivered=delivered,validation_passed=True,execution_completed=True,removed=removed,backup=str(backup_root),contention=[d['contention_report'] for d in f.db.work_orders.find({'shared_program_id':p['_id']})])
        (backup_root/'report.json').write_text(json.dumps(report,ensure_ascii=False,indent=2),encoding='utf-8')
        return report
    except Exception:
        # Keep the old selected plan available; never clean centers on a failed replacement.
        f.db.order_flow_settings.replace_one({'_id':'active'},settings,upsert=True)
        raise


if __name__=='__main__':
    sys.stdout.reconfigure(encoding='utf-8')
    parser=argparse.ArgumentParser(description=__doc__);parser.add_argument('--apply',action='store_true');args=parser.parse_args()
    if not args.apply:parser.error('确认已停止后端后，使用--apply执行；备份先于所有修改')
    load_dotenv(ROOT/'.env',override=False)
    from metaforge.data_foundation.config import FoundationConfig
    from metaforge.data_foundation.service import FoundationService
    cfg=FoundationConfig.from_env();client=cfg.sync_client();f=FoundationService(cfg,client)
    from metaforge.services.production_defaults import VERSION
    try:print(json.dumps(refresh(f,ROOT/'data/backups'/('production-v'+str(VERSION)+'-'+datetime.now().strftime('%Y%m%d-%H%M%S'))),ensure_ascii=False),flush=True)
    finally:client.close()
