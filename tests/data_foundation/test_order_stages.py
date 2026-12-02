import copy
from datetime import datetime, timedelta, timezone

import pytest

from test_mongo_integration import foundation
from test_order_flow import make_orders
from metaforge.services import order_flow, order_stages
from metaforge.data_foundation import compiler


def make_program(f):
    origin=(datetime.now(timezone.utc)+timedelta(days=1)).replace(microsecond=0)
    make_orders(f,origin)
    return order_flow.from_supply(['1001','1002'],origin,[dict(order_ids=['1001','1002'],
        production_start_h=0,production_end_h=10,dispatch_start_h=10,return_end_h=18)],f=f)


def save_production(f,program):
    ids=order_stages.associate_production(f,program)
    for key in ids:
        doc=f.db.work_orders.find_one({'_id':__import__('bson').ObjectId(key)})
        snapshot=f.workflow.snapshot(program['dataset_id'],doc['shared_chain_id'])
        plan,_=compiler.solve(compiler.production(snapshot),snapshot,'ts')
        slots={s['task_id']:s for s in plan['schedule']}; rows=[]
        for ji,w in enumerate(snapshot['work_orders']):
            for oi,op in enumerate(w['routing_snapshot']['operations']):
                s=slots[w['_id']+':'+op['id']]
                resource=next(r for r in snapshot['resources'] if r['_id']==s['resource_id'])
                rows.append(dict(job_id=ji,job_name=w['name'],operation_id=oi,operation_name=op['name'],
                    machine_id=int(resource['code'].split('_')[-1]),start=(s['start_at']-doc['shared_origin_at'].timestamp())/3600,
                    end=(s['end_at']-doc['shared_origin_at'].timestamp())/3600))
        fields={'jobs':doc['jobs'],'schedule_results':{'ts':{'gantt_data':rows,'makespan':max(s['end'] for s in rows),'best_score':1}}}
        order_flow.accept_production(doc,fields,f)
        f.db.work_orders.update_one({'_id':doc['_id']},{'$set':{**fields,'status':'done'}})
    return f.db.order_flow_programs.find_one({'_id':program['_id']})


def test_order_creates_demands_only_and_explicit_stage_scheduling(foundation,tmp_path,monkeypatch):
    from metaforge.operations import history
    monkeypatch.setattr(history,'DIRECTORY',tmp_path/'history')
    foundation.db.machines_layout.insert_one({'id':0,'name':'生产侧维护的机台名称'})
    p=make_program(foundation)
    assert foundation.db.machines_layout.find_one({'id':0})['name']=='生产侧维护的机台名称'
    assert p['workflow_mode']=='manual_stages'
    assert foundation.db.work_orders.count_documents({})==0
    assert foundation.db.df_plan_revisions.count_documents({})==0
    assert not p.get('baseline_id') and not p.get('assembly_record_id')
    from fastapi import FastAPI
    from fastapi.testclient import TestClient
    from metaforge.services.order_flow_api import install
    app=FastAPI();install(app)
    monkeypatch.setattr(order_flow,'service',lambda:foundation)
    with TestClient(app) as client:
        assert client.get('/api/order-flow/programs').json()['programs'][0]['id']==p['_id']
        response=client.post('/api/order-flow/associate',json={'program_id':p['_id'],'stage':'production'})
        assert response.status_code==200 and response.json()['production_plan_ids']
        assert client.get('/api/order-flow/stages/assembly').json()['record'] is None
        stale=client.post('/api/order-flow/stages/assembly/configure-and-schedule',json={
            'program_id':p['_id'],'revision':-1,'operations':[]})
        assert stale.status_code==422
    req=order_stages.requirements(foundation,foundation.db.order_flow_programs.find_one({'_id':p['_id']}))
    assert sum(r['quantity'] for r in req['parts'] if r['code']=='cabinet')==10
    assert req['windows'][0]['production_due_at']<req['windows'][0]['assembly_start_at']<req['windows'][0]['finished_due_at']
    with pytest.raises(ValueError,match='完成生产'):
        order_flow.prepare_current(foundation)
    raw=foundation.db.order_flow_programs.find_one({'_id':p['_id']})
    with pytest.raises(ValueError,match='生产子系统'):
        order_stages.schedule_assembly(foundation,raw,req['operations'])
    # Assumptions can be configured before production, without publishing assembly.
    initial=copy.deepcopy(req['operations']);initial[0]['minutes']+=.5
    raw=order_stages.configure_assembly(foundation,raw,initial)
    assert not raw.get('assembly_record_id') and not raw.get('baseline_id')
    raw=foundation.db.order_flow_programs.find_one({'_id':p['_id']})
    configured=order_stages.requirements(foundation,raw)
    assert configured['windows'][0]['production_due_at']<req['windows'][0]['production_due_at']
    p=save_production(foundation,raw)
    assert p['stages']['production']['status']=='ready'
    assert p['stages']['assembly']['status']=='pending'
    assert not p.get('baseline_id')
    req=order_stages.requirements(foundation,p)
    changes=copy.deepcopy(req['operations']);changes[0]['minutes']+=1
    p=order_stages.schedule_assembly(foundation,p,changes)
    assert p['stages']['assembly']['status']=='ready'
    assert p['stages']['delivery']['status']=='pending'
    assert p.get('assembly_record_id') and not p.get('baseline_id')
    with pytest.raises(ValueError,match='尚未发布'):
        foundation.workflow.revision_plan(p['dataset_id'],p['plan_revision_id'])
    rows=order_flow.logistics_rows(foundation)
    assert sum(r['demand'] for r in rows)==10
    p=foundation.db.order_flow_programs.find_one({'_id':p['_id']})
    req=order_stages.requirements(foundation,p)
    assert req['operations'][0]['minutes']==changes[0]['minutes']
    # A production re-save invalidates selected downstream results, retains history.
    before=p['assembly_record_id']
    p=save_production(foundation,p)
    assert p['stages']['assembly']['status']=='pending'
    assert not p.get('assembly_record_id') and order_flow.logistics_rows(foundation)==[]
    assert history.read_record('assembly',before)


def test_bad_assembly_parameters_do_not_replace_saved_stage(foundation):
    p=make_program(foundation);p=save_production(foundation,foundation.db.order_flow_programs.find_one({'_id':p['_id']}))
    ops=order_stages.requirements(foundation,p)['operations']
    before=foundation.db.df_chains.find_one({'_id':p['chain_ids'][0]})
    for value in (0,-1,float('nan'),100000):
        bad=copy.deepcopy(ops);bad[0]['minutes']=value
        with pytest.raises(ValueError):order_stages.schedule_assembly(foundation,p,bad)
        assert foundation.db.df_chains.find_one({'_id':p['chain_ids'][0]})==before


def test_production_recommendations_do_not_lock_user_machine_or_duration(foundation,monkeypatch):
    from metaforge.data_foundation.models import ResourceCreate
    from metaforge.services import plan_store
    from metaforge.utils.problem_builder import build_problem_from_custom_jobs
    p=make_program(foundation)
    p=foundation.db.order_flow_programs.find_one({'_id':p['_id']})
    ids=order_stages.associate_production(foundation,p)
    doc=foundation.db.work_orders.find_one({'_id':__import__('bson').ObjectId(ids[0])})
    recommendations=copy.deepcopy(doc['production_recommendations'])
    snapshot=foundation.workflow.snapshot(p['dataset_id'],doc['shared_chain_id'])
    work=next(w for w in snapshot['work_orders'] if w['_id']==doc['jobs'][0]['work_order_id'])
    operation=work['routing_snapshot']['operations'][0]
    original_resource=next(r for r in snapshot['resources'] if r['_id']==operation['resources'][0])
    machine=foundation.create_master('resources',ResourceCreate(**order_flow.request(p['dataset_id'],
        code='machine_901',name='生产侧增配加工设备',kind='machine',site_id=work['site_id'],
        physical_identity='machine_901',capabilities=[operation['id']],working_windows=original_resource['working_windows'])),'test')
    jobs=copy.deepcopy(doc['jobs'])
    for job in jobs:
        for task in job['tasks']:
            task['machine_id']=task['machine_options'][-1]
            task['machine_options']=[task['machine_id']]
    # Deliberately keep stale duration: the same parameter calculation as APS is authoritative.
    task=jobs[0]['tasks'][0]
    task.update(machine_id=901,machine_options=[901],unit_time=.01,setup_time=.005)
    assert 901 not in recommendations[0]['tasks'][0]['machine_options']
    problem,_,_=build_problem_from_custom_jobs(jobs)
    rows=problem.get_schedule([i for i,j in enumerate(jobs) for _ in j['tasks']])
    for row in rows:row['job_name']=jobs[int(row['job_id'])]['name']
    fields={'jobs':jobs,'status':'done','schedule_results':{'spt':{'gantt_data':rows,'makespan':max(r['end'] for r in rows),'best_score':1}}}
    monkeypatch.setattr(order_flow,'service',lambda:foundation)
    monkeypatch.setattr(plan_store,'_coll',foundation.db.work_orders)
    saved,error=plan_store.apply_plan_fields(ids[0],fields)
    assert not error,error
    assert saved['production_parameter_mode']=='configured'
    actual=foundation.db.df_work_orders.find_one({'_id':work['_id']})['routing_snapshot']['operations'][0]
    assert actual['resources']==[machine['_id']]
    assert float(actual['seconds'])*float(dec_quantity(work))==pytest.approx((.005+.01*float(dec_quantity(work)))*3600)
    assert saved['production_recommendations']==recommendations
    order_stages.associate_production(foundation,foundation.db.order_flow_programs.find_one({'_id':p['_id']}))
    assert foundation.db.work_orders.find_one({'_id':doc['_id']})['jobs']==jobs
    bad=copy.deepcopy(fields);bad['jobs'][0]['tasks'][0]['quantity']+=1
    before=foundation.db.df_chains.find_one({'_id':doc['shared_chain_id']})
    with pytest.raises(ValueError,match='加工数量'):
        order_flow.accept_production(doc,bad,foundation)
    assert foundation.db.df_chains.find_one({'_id':doc['shared_chain_id']})==before


def dec_quantity(work):
    from metaforge.data_foundation.workflow import dec
    return dec(work['quantity'])


def test_machine_configuration_still_checks_real_plant_capability():
    snapshot={'resources':[dict(_id='M',code='machine_7',kind='machine',site_id='A',capabilities=['cut'])]}
    work={'site_id':'A'};op={'id':'cut','name':'开料','resources':['a_recommendation']}
    assert order_stages.configured_machines(snapshot,work,op,{'machine_id':7})==['M']
    for task in ({'machine_id':999},{'machine_id':True},{'machine_id':-1}):
        with pytest.raises(ValueError):order_stages.configured_machines(snapshot,work,op,task)
    with pytest.raises(ValueError):order_stages.configured_machines(snapshot,{'site_id':'B'},op,{'machine_id':7})
