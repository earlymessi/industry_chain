import copy
from datetime import datetime,timezone
from types import SimpleNamespace

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from metaforge.services.order_master_plan import overview,catalog
from metaforge.services import order_flow


class Cursor(list):
    def sort(self,*args):return self
    def limit(self,n):return self[:n]


class Collection:
    def __init__(self,rows=()):self.rows=list(rows)
    def find(self,query):
        def matches(row):
            for key,value in query.items():
                if isinstance(value,dict):
                    if '$in' in value and row.get(key) not in value['$in']:return False
                    if '$exists' in value and (key in row)!=value['$exists']:return False
                elif row.get(key)!=value:return False
            return True
        return Cursor(copy.deepcopy([r for r in self.rows if matches(r)]))
    def find_one(self,query):return next(iter(self.find(query)),None)


class DB:
    def __init__(self,rows):self.collections={name:Collection(value) for name,value in rows.items()}
    def __getitem__(self,key):return self.collections.setdefault(key,Collection())
    def __getattr__(self,key):return self[key]


@pytest.fixture
def source():
    origin=datetime(2026,12,1,0,tzinfo=timezone.utc);base=origin.timestamp()
    program=dict(_id='master',name='订单总计划',history_name='订单计划20261201',status='ready',revision=3,
        origin_at=origin,dataset_id='dataset',chain_ids=['chain'],total_units=80,
        global_batches=[dict(order_ids=['ORDER-1'],production_start_h=1,production_end_h=5,dispatch_start_h=6,return_end_h=8)])
    db=DB({'order_flow_settings':[{'_id':'active','program_id':'master'}],'order_flow_programs':[program],
        'df_chains':[dict(_id='chain',dataset_id='dataset',published={})],
        'df_work_orders':[dict(_id='work',dataset_id='dataset',chain_id='chain')],
        'df_assembly_batches':[dict(_id='assembly',dataset_id='dataset',chain_id='chain')],
        'df_delivery_demands':[dict(_id='demand',dataset_id='dataset',chain_id='chain')]})
    return SimpleNamespace(db=db),program,base


def test_order_total_plan_loads_before_any_subsystem_is_scheduled(source):
    f,program,base=source;before=copy.deepcopy(program)
    result=overview(f,'master');rows={r['stage']:r for r in result['batches'][0]['rows']}
    assert rows['budget']['start_at']==base+3600 and rows['budget']['end_at']==base+5*3600
    assert rows['delivery']['window_start']==base+6*3600 and rows['delivery']['window_end']==base+8*3600
    assert all(rows[k]['status']=='pending' and rows[k]['start_at'] is None for k in ['production','assembly','delivery'])
    assert not result['execution_ready'] and result['time_basis']=='original'
    assert program==before
    assert catalog(f)['selected_id']=='master'


def test_subsystem_tasks_aggregate_by_order_and_stage_without_machine_rows(source,monkeypatch):
    f,p,base=source;p.update(plan_revision_id='combined',baseline_id='baseline')
    f.db.df_chains.rows[0]['published']={'delivery':'revision'}
    tasks=[dict(id='p1',kind='production',source_ref={'business_id':'work'}),dict(id='p2',kind='production',source_ref={'business_id':'work'}),
        dict(id='a',kind='assembly',source_ref={'business_id':'assembly'}),dict(id='d',kind='delivery',source_ref={'business_id':'demand'}),
        dict(id='load',kind='loading'),dict(id='return',kind='return')]
    slots=[dict(task_id=tid,resource_id=machine,start_at=base+a*3600,end_at=base+b*3600)
        for tid,machine,a,b in [('p1','machine1',1.2,1.7),('p2','machine2',1.5,2.4),('a','station1',3,4),
                              ('load','vehicle1',6,6.2),('d','vehicle1',6.2,7),('return','vehicle1',7,7.8)]]
    plan=dict(tasks=tasks,schedule=slots,route_groups=[dict(loading_task='load',return_task='return',delivery_tasks=['d'])])
    monkeypatch.setattr(order_flow,'_program_plan',lambda *a:plan)
    result=overview(f,'master');rows={r['stage']:r for r in result['batches'][0]['rows']}
    assert rows['production']['start_at']==base+1.2*3600 and rows['production']['end_at']==base+2.4*3600
    assert rows['assembly']['start_at']==base+3*3600
    assert rows['delivery']['start_at']==base+6*3600 and rows['delivery']['end_at']==base+7.8*3600
    assert rows['budget']['end_at']==base+5*3600
    assert 'machine1' not in str(result) and 'station1' not in str(result)


def test_draft_delivery_is_still_pending_even_when_input_contains_placeholder_slots(source,monkeypatch):
    f,p,base=source;p['plan_revision_id']='draft'
    monkeypatch.setattr(order_flow,'_program_plan',lambda *a:dict(tasks=[dict(id='d',kind='delivery',source_ref={'business_id':'demand'})],
        schedule=[dict(task_id='d',start_at=base+6*3600,end_at=base+7*3600)]))
    delivery=next(r for r in overview(f,'master')['batches'][0]['rows'] if r['stage']=='delivery')
    assert delivery['status']=='pending' and delivery['start_at'] is None


def test_each_saved_production_batch_is_read_when_combined_plan_does_not_exist(source):
    f,p,base=source;p['chain_ids']=['chain','chain2'];p['global_batches']*=2
    f.db.df_chains.rows[0]['published']={'production':'one'}
    f.db.df_chains.rows.append(dict(_id='chain2',dataset_id='dataset',published={'production':'two'}))
    f.db.df_work_orders.rows.append(dict(_id='work2',dataset_id='dataset',chain_id='chain2'))
    def revision(ds,key):
        return dict(tasks=[dict(id=key,kind='production',source_ref={'business_id':'work' if key=='one' else 'work2'})],
            schedule=[dict(task_id=key,start_at=base+3600,end_at=base+7200)])
    f.workflow=SimpleNamespace(revision_plan=revision)
    assert all(next(r for r in b['rows'] if r['stage']=='production')['status']=='scheduled' for b in overview(f,'master')['batches'])


def test_deleted_plan_cannot_be_loaded(source):
    f,p,_=source;p['deleted_at']='deleted'
    with pytest.raises(ValueError,match='不存在'):overview(f,'master')


def test_loading_a_stale_selected_revision_is_rejected_before_execution_copy(source):
    f,p,_=source
    with pytest.raises(ValueError,match='已更新'):
        order_flow.prepare_current(f,program_id='master',expected_revision=p['revision']-1)


def test_explicit_order_selection_does_not_silently_reuse_another_running_plan(monkeypatch):
    from metaforge.services.order_flow_api import install
    async def read():return {'run_id':'old-run','plan':{'shared_program_id':'old'}},0
    app=FastAPI();app.state.operations=SimpleNamespace(store=SimpleNamespace(read=read))
    install(app)
    with TestClient(app) as client:
        response=client.post('/api/order-flow/execution',json={'program_id':'new'})
    assert response.status_code==409


def test_explicit_order_is_prepared_without_changing_global_association(monkeypatch):
    from metaforge.services.order_flow_api import install
    captured={}
    def prepare(**kwargs):captured.update(kwargs);return {'prepared_id':'prepared'}
    monkeypatch.setattr(order_flow,'prepare_current',prepare)
    async def read():return None,0
    async def submit(kind,body,cid):captured.update(body)
    async def await_command(cid):return {'status':'done'}
    app=FastAPI();app.state.operations=SimpleNamespace(store=SimpleNamespace(read=read),submit=submit,await_command=await_command)
    install(app)
    with TestClient(app) as client:response=client.post('/api/order-flow/execution',json={'program_id':'selected'})
    assert response.status_code==200 and captured['program_id']=='selected' and captured['prepared_id']=='prepared'
