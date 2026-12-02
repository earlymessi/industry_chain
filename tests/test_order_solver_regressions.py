import copy
import importlib
from pathlib import Path
import random
import threading
import time
from types import SimpleNamespace

import numpy as np
import pytest

from metaforge.operations.coordinator import _material_ready, Infeasible, schedule
from metaforge.operations.models import new_state
from metaforge.operations.plans import normalize_plan
from metaforge.operations.validator import validate
from metaforge.services.supply_validation import validate_solver_inputs


def native(monkeypatch, name):
    monkeypatch.syspath_prepend(str(Path(__file__).resolve().parents[1] / 'Scheduletool'))
    return importlib.import_module('Scheduletool.' + name)


def test_overloaded_500_units_fail_before_optimization():
    products=[dict(product_id=str(i),takt=1,pc=10,pallet=p) for i,p in [(1,1),(2,1.2),(3,1.5)]]
    items={str(i):[dict(product_id=p,quantity=100)] for i,p in enumerate(['1','2','3','1','2'])}
    vehicles=[dict(capacity=120,constcost=1000,varcost=10)]*6
    with pytest.raises(ValueError,match='150.*120'):
        validate_solver_inputs([(oid,{}) for oid in items],items,products,vehicles)
    for vehicle in vehicles:
        vehicle['capacity']=180
    validate_solver_inputs([(oid,{}) for oid in items],items,products,vehicles)


def test_material_ledger_matches_reference_and_protects_future_consumption():
    rng=random.Random(42)
    for _ in range(200):
        events=[(rng.randrange(12),rng.choice([-1,1,2])) for _ in range(15)]
        task=dict(name='part',inputs=[dict(location='L',material_id='M',quantity=2)])
        earliest=rng.randrange(12);inventory={'L|M':10}
        points=sorted({earliest}|{t for t,q in events if q>0 and t>=earliest})
        expected=next((c for c in points if all(10+sum(q for t,q in events if t<=at+1e-7)>=2-1e-7 for at in {c}|{t for t,_ in events if t>=c})),None)
        if expected is None:
            with pytest.raises(Infeasible):_material_ready(task,'R',earliest,inventory,{'L|M':events})
        else:
            assert _material_ready(task,'R',earliest,inventory,{'L|M':events})==expected


def test_500_units_nine_operations_schedule_and_validate_without_old_limit():
    tasks=[]
    for unit in range(500):
        for op in range(9):
            tasks.append(dict(id=f'{unit}:{op}',name='assembly',kind='assembly',order_id='O',quantity=1,release_at=0,
                duration_mode='batch',alternatives=[dict(resource_id='R',duration_seconds=1)],
                predecessors=[f'{unit}:{op-1}'] if op else [],inputs=[],outputs=[]))
    plan=normalize_plan(dict(id='P',name='500',source='test',start_at=0,tasks=tasks,
        orders=[dict(id='O',name='500',quantity=500,priority=1,due_at=None,fulfillment_stage='production',completion_task_ids=[f'{u}:8' for u in range(500)])],
        resources=[dict(id='R',kind='assembly',capacity=1,working_windows=[[0,100000]])],
        stock=[],supplies=[],route_groups=[],routes=[],travel_seconds={},schedule=[]))
    state=new_state(plan,0)
    started=time.perf_counter();candidate=schedule(state,0)
    assert len(candidate['schedule'])==4500
    assert max(s['end_at'] for s in candidate['schedule'])==4500
    assert time.perf_counter()-started<20
    assert validate(state,candidate,0)['passed']


def test_status_lock_is_reentrant_and_cancelled_worker_blocks_new_run(monkeypatch):
    page=native(monkeypatch,'views.schedulePage')
    from flask import Flask
    app=Flask(__name__)
    event=threading.Event()
    def completion():
        with page._kdcea_lock:
            page._kdcea_cancelled(0)
        event.set()
    worker=threading.Thread(target=completion,daemon=True);worker.start()
    assert event.wait(1), 'completion deadlocked while checking cancellation'
    waiting=threading.Event()
    worker=threading.Thread(target=lambda:waiting.wait(2),daemon=True);worker.start()
    monkeypatch.setitem(page._kdcea_state,'thread',worker)
    monkeypatch.setitem(page._kdcea_state,'status','cancelled')
    try:
        with app.test_request_context():
            response,status=page._single_kdcea_request(lambda:pytest.fail('old worker still owns global inputs'))()
            assert status==409
    finally:
        waiting.set();worker.join(1)


def test_native_search_time_limit_saves_finite_incumbent_and_resets_cache(monkeypatch,tmp_path):
    module=native(monkeypatch,'fuxian')
    data=dict(produce=np.array([[5,5]]),pallet=np.array([1]),takt=np.array([.1]),pc=np.array([10]),
        vcapacity=np.array([[2],[20],[3]]),vfixcost=np.ones(3)*100,vvarcost=np.ones(3),
        timewindows=np.array([[1,10],[2,12]]),X={0:[.5,1,1.5],1:[.5,1,1.5]},
        timespan={(i,j):[0,0,0] if i==j else [.5,1,1.5] for i in range(2) for j in range(2)})
    monkeypatch.setattr(module.read_para,'read_para',lambda *a:copy.deepcopy(data))
    monkeypatch.setattr(module,'k_means',lambda *a:np.array([0,1,2]))
    module.global_vars['_fitness_cache']={(-1,):'stale'}
    result=module.KDCEA(SimpleNamespace(instance=str(tmp_path),outdir=str(tmp_path),seed=42,run_id=1,
        max_iteration=100,population_num=50,max_seconds=.000001))
    ep=np.load(tmp_path/'EP_text1.npy')
    assert result['stop_reason']=='time_limit'
    assert np.isfinite(ep).all()
    assert (ep[:,:2]==1).all()  # Only actual vehicle index 1 can carry these orders.
    assert (-1,) not in module.global_vars['_fitness_cache']


def test_subpopulations_and_saved_objectives_stay_consistent(monkeypatch,tmp_path):
    module=native(monkeypatch,'fuxian')
    data=dict(produce=np.array([[1,1]]),pallet=np.array([1]),takt=np.array([1]),pc=np.array([10]),
        vcapacity=np.array([[2],[2],[2]]),vfixcost=np.array([10,5,20]),vvarcost=np.ones(3),
        timewindows=np.array([[0,288],[24,312]]),X={0:[.5,1,1.5],1:[.5,1,1.5]},
        timespan={(i,j):[0,0,0] if i==j else [.5,1,1.5] for i in range(2) for j in range(2)},
        vehicle_available=np.array([288,312,0]))
    monkeypatch.setattr(module.read_para,'read_para',lambda *a:copy.deepcopy(data))
    monkeypatch.setattr(module,'k_means',lambda *a:np.array([0,1,2]))
    populations=[]
    original=module.mating.mating
    def observed(*args):
        population=args[3]
        if not any(p is population for p in populations):populations.append(population)
        return original(*args)
    monkeypatch.setattr(module.mating,'mating',observed)
    metrics=module.KDCEA(SimpleNamespace(instance=str(tmp_path),outdir=str(tmp_path),seed=42,run_id=1,
        max_iteration=2,population_num=50,max_seconds=10))
    assert len(populations)==2
    assert not np.shares_memory(populations[0],populations[1])
    ep=np.load(tmp_path/'EP_text1.npy')
    independent=dict(data,occupy=np.array([1,1]),Re=1,Rd=3,holding=10)
    expected=module.fuzzyEx.fuzzy(module.Fitnessvalue.Fitnessvalue(ep[:,:2],independent),2)
    np.testing.assert_allclose(ep[:,-2:],expected)
    assert metrics['objective_scores_verified'] is True


def test_delivery_splitting_keeps_quantity_and_converts_pallets():
    from metaforge.data_foundation.compiler import _split_delivery_demands
    demand=dict(_id='D',quantity='100',load_units_per_uom='1.5')
    pieces=_split_delivery_demands([demand],{'V':dict(capacity='120')},['V'])
    assert [float(d['quantity']) for d in pieces]==[80,20]
    assert sum(float(d['quantity'])*float(d['load_units_per_uom']) for d in pieces)==150


def test_pareto_ranking_keeps_distinct_routes_with_equal_objectives(monkeypatch):
    sorter=native(monkeypatch,'non_domination_sort_mod_min').non_domination_sort_mod_min
    objectives=[(1,4),(2,3),(3,2),(4,1),(2,4),(3,3),(4,4),(5,5),(1,4)]
    rows=np.array([[i,*o] for i,o in enumerate(objectives)],dtype=float)
    result=sorter(rows,2,1)
    by_id={int(row[0]):int(row[3]) for row in result}
    assert by_id==dict(enumerate([1,1,1,1,2,2,3,4,1]))
    assert len(result)==len(rows)


def test_transport_cost_uses_the_assigned_vehicle_parameters(monkeypatch):
    objective=native(monkeypatch,'objective').objective
    # The native decoder uses zero-based indices. Distinct costs expose an
    # off-by-one error hidden by fleets whose vehicles all cost the same.
    for vehicle,expected in [(0,106),(1,230),(2,360)]:
        index=np.zeros((3,1),dtype=int)
        index[vehicle,0]=1
        result=objective(np.zeros((1,1)),np.zeros((1,1)),{'start':[[0,0,0]]},
            {'vehicle':[vehicle],'transport_time':[[2,3,4]],'nodes':[[0]]},
            index,np.zeros((1,1)),np.zeros((1,1)),np.array([100,200,300]),
            np.array([0]),10,np.array([2,10,20]),np.array([[0,100]]),
            {0:[0,0,0]},np.array([1]),{(0,0):[0,0,0]},1,3)
        assert np.mean(result['cost'])==expected


def test_wide_window_departures_include_zero_penalty_interval(monkeypatch):
    s2=native(monkeypatch,'S2_besttime')
    penalty=native(monkeypatch,'Fuzzypenaltytime').fuzzy_penalty_time
    windows=np.array([[72.,360.]])
    travel={0:[1.2933333333,1.6166666667,2.0208333333]}
    routes,times=s2.S2_besttime([[[0]]],windows,{(0,0):[0,0,0]},travel,np.array([20.]),1,3)
    for depart in times[0][0]:
        assert max(penalty([0],float(depart),windows,travel,np.array([20.]),{},1,3))<1e-7
    assert times[0][0][0]==pytest.approx(72-travel[0][0])
    assert times[0][0][-1]==pytest.approx(360-travel[0][2])


def test_reserved_fleet_creates_true_tradeoffs_without_shortening_windows(monkeypatch):
    import itertools
    fitness=native(monkeypatch,'Fitnessvalue').Fitnessvalue
    fuzzy=native(monkeypatch,'fuzzyEx').fuzzy
    sorter=native(monkeypatch,'non_domination_sort_mod_min').non_domination_sort_mod_min
    data=dict(produce=np.array([[1,1]]),pallet=np.array([1]),takt=np.array([1]),pc=np.array([10]),
        occupy=np.array([1,1]),vcapacity=np.array([[2],[2],[2]]),vfixcost=np.array([10,5,20]),
        vvarcost=np.ones(3),timewindows=np.array([[0,288],[24,312]]),
        X={0:[.5,1,1.5],1:[.5,1,1.5]},
        timespan={(i,j):[0,0,0] if i==j else [.5,1,1.5] for i in range(2) for j in range(2)},
        vehicle_available=np.array([288,312,0]),Re=1,Rd=3,holding=10)
    pop=np.array(list(itertools.product(range(3),repeat=2)))
    objectives=fuzzy(fitness(pop,data),2)
    ranked=sorter(np.hstack((pop,objectives)),2,2)
    points=np.unique(ranked[ranked[:,4]==1,2:4],axis=0)
    assert len(points)>1
    assert points[:,1].min()<1e-7
    assert points[:,1].max()>0
    assert (data['timewindows'][:,1]-data['timewindows'][:,0]==12*24).all()


def test_vehicle_release_and_return_limits_survive_schedule_compression(monkeypatch):
    adjust=native(monkeypatch,'S3_PLadjustment').S3_PLadjustment
    windows=dict(start=[1,2],end=[10,20],vehicle=[0,0],transport_time=[[1,2,4],[1,2,4]])
    _,_,delivery,_=adjust([[[0],[1]]],np.array([[1.,1.]]),np.array([[1.,1.]]),
        np.array([[1,2]]),windows,np.array([1]),np.array([30.]))
    assert min(delivery['start'][0])>=30
    assert min(delivery['start'][1])>=max(delivery['end'][0])


def test_summary_distinguishes_solutions_from_objective_points(monkeypatch):
    page=native(monkeypatch,'views.schedulePage')
    from flask import Flask
    monkeypatch.setattr(page,'_ensure_read_ep_loaded',lambda:(True,None))
    monkeypatch.setattr(page.readEP,'getEp',lambda:np.array([[100,0,0,0],[100,0,0,0],[90,1,0,0]]))
    with Flask(__name__).test_request_context():
        result=page.optimization_summary().get_json()
    assert result['pareto_count']==3
    assert result['pareto_point_count']==2


def test_snapshot_changes_cannot_mix_old_result_with_new_quantities():
    from metaforge.services.supply_validation import assert_snapshot_current
    snapshot=dict(orders=[dict(order_id='A',customer_id='C',window_start='2026-12-01T08:00+08:00',window_end='2026-12-02T08:00+08:00',items=[dict(product_id='1',quantity=80)])],
        parameters=dict(products=[dict(product_id='1',takt_minutes=48,production_cost=120,pallet=1.5)],vehicles=[dict(vehicle_id='V',capacity=120,fixed_cost=1000,variable_cost=10)]))
    orders=[dict(order_id='A',customer_id='C',order_time_start='2026-12-01T08:00+08:00',order_time_end='2026-12-02T08:00+08:00')]
    items=[dict(order_id='A',product_id='1',quantity=80)]
    products=[dict(product_id='1',takt=.8,pc=120,pallet=1.5)]
    vehicles=[dict(vehicle_id='V',capacity=120,constcost=1000,varcost=10)]
    assert_snapshot_current(snapshot,orders,items,products,vehicles)
    items[0]['quantity']=100
    with pytest.raises(ValueError,match='重新计算'):assert_snapshot_current(snapshot,orders,items,products,vehicles)
    items[0]['quantity']=80
    vehicles[0]['available_at']='2026-12-03T08:00+08:00'
    with pytest.raises(ValueError,match='重新计算'):assert_snapshot_current(snapshot,orders,items,products,vehicles)


def test_batch_api_rejects_overload_without_starting_worker(monkeypatch):
    page=native(monkeypatch,'views.schedulePage')
    from flask import Flask
    app=Flask(__name__)
    tables=dict(productinf=[dict(product_id='3',product_name='520L',takt=1.2,pc=200,pallet=1.5)],
        vehicleinf=[dict(vehicle_id='6',capacity=120,constcost=1000,varcost=10)],
        orderinfo=[dict(order_id='A',customer_id='C',order_time_start='2026-12-01T08:00+08:00',order_time_end='2026-12-12T08:00+08:00')],
        order_items=[dict(order_id='A',product_id='3',quantity=100)])
    monkeypatch.setattr(page.db,'fetch_all',lambda collection,*args:copy.deepcopy(tables[collection]))
    with app.test_request_context(json={'order_ids':['A'],'schedule_start':'2026-11-30T08:00+08:00'}):
        response,status=page.batch_process_orders()
    assert status==400
    assert response.get_json()['error_code']=='invalid_solver_input'
    assert '150' in response.get_json()['message']


@pytest.mark.parametrize('flow_enabled',[True,False])
def test_valid_batch_submission_freezes_bom_and_queues_worker(monkeypatch,tmp_path,flow_enabled):
    from flask import Flask
    from inspect import getclosurevars
    from metaforge.services import order_flow,product_bom,supply_params
    page=native(monkeypatch,'views.schedulePage')
    tables=dict(productinf=[dict(product_id='1',product_name='320L',takt=.1,pc=120,pallet=1)],
        vehicleinf=[dict(vehicle_id='1',capacity=20,constcost=100,varcost=1)],
        orderinfo=[dict(order_id='A',customer_id='C',delivery_time_type='datetime',order_time_start='2026-12-02T08:00+08:00',order_time_end='2026-12-03T08:00+08:00')],
        order_items=[dict(order_id='A',product_id='1',quantity=5)],
        customerinfo=[dict(customer_id='C',customer_name='客户')])
    monkeypatch.setattr(page.db,'fetch_all',lambda collection,*args:copy.deepcopy(tables[collection]))
    monkeypatch.setattr(page,'_get_or_migrate_travel_matrix',lambda:(tables['customerinfo'],dict(customer_ids=['C'],factory_to=[[1,1,1]],retail_to=[[[0,0,0]]])))
    monkeypatch.setattr(page,'__file__',str(tmp_path/'Scheduletool'/'views'/'schedulePage.py'))
    monkeypatch.setattr(page,'_kdcea_state',dict(status='idle',thread=None,generation=0))
    monkeypatch.setattr(order_flow,'enabled',lambda:flow_enabled)
    foundation=object();calls=[]
    monkeypatch.setattr(order_flow,'service',lambda:foundation)
    def freeze(service,pids):
        assert service is foundation and pids==['1'];calls.append(pids)
        return {'1':dict(revision=17)}
    monkeypatch.setattr(product_bom,'freeze',freeze)
    monkeypatch.setattr(supply_params,'get_solver_settings',lambda:dict(seed=42,max_iteration=2,population_num=50))
    queued=[]
    class Thread:
        def __init__(self,*,target,args,daemon):self.target=target;self.args=args
        def start(self):queued.append(self)
        def is_alive(self):return False
    monkeypatch.setattr(page,'threading',SimpleNamespace(Thread=Thread))
    app=Flask(__name__);app.register_blueprint(page.schePage)
    with app.test_client() as client:
        response=client.post('/schedulePage/orders/batch_process',json={'order_ids':['A'],'schedule_start':'2026-12-01T08:00+08:00'})
    assert response.status_code==200,response.get_json()
    assert response.get_json()['success'] is True and len(queued)==1
    frozen=getclosurevars(queued[0].target).nonlocals['frozen_inputs']
    assert frozen.get('product_boms')==({'1':dict(revision=17)} if flow_enabled else None)
    assert bool(calls)==flow_enabled
    assert (tmp_path/'Scheduletool'/'result'/'excel'/'retailsneed.xlsx').is_file()


def test_single_order_mutation_uses_actual_sparse_vehicle_indices(monkeypatch):
    op3=native(monkeypatch,'OP3').OP3
    result=op3(np.array([2]),np.array([[2],[2],[4]]),[np.array([2,4])],1)
    assert result.tolist()==[4]
    op4=native(monkeypatch,'OP4').OP4
    assert op4(np.array([2]),np.array([[2]]),[np.array([2])],1).flatten().tolist()==[2]


def test_elite_front_truncates_using_only_front_indices(monkeypatch):
    module=native(monkeypatch,'fuxian')
    # The second front has larger crowding values: sorting the entire matrix
    # and indexing the first front used to crash once the archive exceeded 900.
    ranked=np.array([[i,100,0,1,i] for i in range(902)]+[[1000,200,1,2,9999]],dtype=float)
    elite=module._elite_front(ranked,2,1,900)
    assert len(elite)==900
    assert 1000 not in elite[:,0]
    assert elite[0,0]==901
