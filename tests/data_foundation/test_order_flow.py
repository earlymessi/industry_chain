from datetime import datetime,timedelta,timezone
import pytest
from test_mongo_integration import foundation
from metaforge.services import order_flow


def make_orders(f, origin):
    f.db.order_flow_settings.insert_one({'_id':'active'})
    for code in ['MAT_STEEL','MAT_ALUM','MAT_PLASTIC','MAT_SCREW']:
        f.db.materials_inventory.insert_one(dict(id=code,name=code,current_stock=100000,safe_level=0))
    for cid,name,lon,lat in [(101,'上海经销商',121.47,31.23),(102,'苏州经销商',120.59,31.30)]:
        f.db.legacy_supply_customerinfo.insert_one(dict(customer_id=str(cid),customer_name=name,longitude=lon,latitude=lat))
    for code,customer in [('1001','101'),('1002','102')]:
        f.db.legacy_supply_orderinfo.insert_one(dict(order_id=code,customer_id=customer,
            order_time_start=(origin+timedelta(hours=6)).isoformat(),order_time_end=(origin+timedelta(hours=18)).isoformat(),delivery_time_type='datetime'))
        f.db.legacy_supply_order_items.insert_one(dict(order_id=code,product_id='1',quantity=5))


def test_existing_screens_share_orders_without_manual_mapping(foundation,tmp_path,monkeypatch):
    from metaforge.operations import history
    monkeypatch.setattr(history,'DIRECTORY',tmp_path/'history')
    origin=(datetime.now(timezone.utc)+timedelta(days=1)).replace(microsecond=0)
    make_orders(foundation,origin)
    program=order_flow.from_supply(['1001','1002'],origin,[dict(order_ids=['1001','1002'],production_start_h=0,production_end_h=10,dispatch_start_h=10,return_end_h=18)],f=foundation,auto_schedule=True)
    assert program['status']=='ready'
    assert foundation.db.work_orders.count_documents({'shared_program_id':program['_id']})==1
    assert foundation.db.legacy_delivery_orders.count_documents({'shared_program_id':program['_id']})==2
    assert foundation.db.df_purchase_orders.count_documents({'dataset_id':program['dataset_id']})==10
    record=history.read_record('assembly',program['assembly_record_id'])
    assert len(record['payload']['episodes'][0])==90
    assert record['units']==10
    assert record['payload']['definition']['factories'][0]['workstation'] in {'钣金成型','总装合箱'}
    plan=record['payload']['plan']
    task_index={t['id']:t for t in plan['tasks']}
    assert min(s['start_at'] for s in plan['schedule'] if task_index[s['task_id']]['kind']=='loading')>=origin.timestamp()+10*3600
    assert max(s['end_at'] for s in plan['schedule'] if task_index[s['task_id']]['kind']=='return')<=origin.timestamp()+18*3600
    assert all(t['latest_end_at']==origin.timestamp()+10*3600 for t in plan['tasks'] if t['kind'] in {'production','assembly'})
    from metaforge.operations.models import new_state
    from metaforge.operations.runtime import advance
    end=max(s['end_at'] for s in plan['schedule'])
    state,_=advance(new_state(plan,plan['start_at']),end+1)
    assert all(t['status']=='completed' for t in state['tasks'].values())
    assert all(v>=0 for v in state['inventory'].values())
    assert sum(t['quantity'] for t in plan['tasks'] if t['kind']=='delivery')==10
    # An unchanged source does not duplicate plans or orders.
    again=order_flow.from_supply(['1001','1002'],origin,program['global_batches'],f=foundation,auto_schedule=True)
    assert again['_id']==program['_id']

    native=foundation.db.work_orders.find_one({'shared_program_id':program['_id']})
    fields={'schedule_results':native['schedule_results'],'jobs':native['jobs'],'scheduled_at':datetime.now()}
    order_flow.accept_production(native,fields,foundation)
    updated=foundation.db.order_flow_programs.find_one({'_id':program['_id']})
    assert updated['revision']==2
    # Projection can be retried after an interrupted write without reusing a version.
    order_flow.rebuild(foundation,updated)
    assert len(history.read_record('assembly',updated['assembly_record_id'])['payload']['episodes'][0])==90
    # A bad APS result must not alter the saved source or downstream pointers.
    import copy
    bad=copy.deepcopy(fields)
    bad['schedule_results']['ts']['gantt_data'][0]['end']+=1000
    before=foundation.db.df_chains.find_one({'_id':native['shared_chain_id']})
    with pytest.raises(ValueError):order_flow.accept_production(native,bad,foundation)
    assert foundation.db.df_chains.find_one({'_id':native['shared_chain_id']})==before
    from metaforge.data_foundation.execution import prepared_plan
    prepared=order_flow.prepare_current(foundation)
    second=order_flow.prepare_current(foundation)
    assert second['dataset_id']!=prepared['dataset_id']
    execution=prepared_plan(foundation,prepared['prepared_id'])
    assert execution['shared_program_id']==program['_id']
    assert all(t['name'].startswith('冰箱') for t in execution['tasks'] if t['kind']=='assembly')
    assert min(s['start_at'] for s in execution['schedule'])-datetime.now(timezone.utc).timestamp()<60


def test_fractional_hour_processes_fit_the_same_order_budget():
    from metaforge.utils.problem_builder import build_problem_from_custom_jobs
    problem,_,_=build_problem_from_custom_jobs([{'name':'半小时工单','quantity':10,'tasks':[{'machine_id':0,'setup_time':0,'unit_time':.025,'duration':.25}, {'machine_id':1,'duration':.125}]}])
    makespan=problem.evaluate([0,0]);rows=problem.get_schedule([0,0])
    assert makespan == pytest.approx(.375)
    assert rows[-1]['end'] == pytest.approx(.375)
