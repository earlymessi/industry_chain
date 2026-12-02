from dataclasses import replace
import copy
import json

import numpy as np
import pandas as pd
import pytest

from zhenjie import shili_run2 as engine
from zhenjie.calendar_dispatch import run_calendar_experiment, validate_state, _fleet, State


def case(n=4, k=4):
    customers = [engine.Customer(i, i+1, 121+i*.01, 31, 10, 0, (0, 10000),
        load_units=10, depart_not_before=10+i*100, return_not_after=90+i*100) for i in range(n)]
    instance = dict(depots=[engine.Depot(0, 121, 31, (0, 10000))],
        customers_days_active=[customers], customers_days_all=[pd.DataFrame([dict(cust_id=c.cust_id, lon=c.lon, lat=c.lat,
            demand=c.demand, service=c.service, tw_start=c.tw[0], tw_end=c.tw[1]) for c in customers])],
        dd_km=np.zeros((1,1)), mats_days=[dict(dist_dc_km=np.full((1,n),10.),dist_cd_km=np.full((n,1),10.),
            dist_cc_km=np.zeros((n,n)),time_dc_min=np.full((1,n),10.),time_cd_min=np.full((n,1),10.),time_cc_min=np.zeros((n,n)))])
    routes = [[{'start':0,'end':0,'route':[i]} for i in range(n)]]
    cfg={**engine.CFG,'T':1,'N_DEPOTS':1,'K_VEHICLES':k,'VEHICLE_CAP':20,'VEHICLE_ACTIVATION_COST':100,
         'CALENDAR_MULTI_TRIP':True,'NETWORK_MODE':'simulation','N_RUNS':1}
    return instance,routes,cfg


def test_four_real_tradeoffs_have_exact_costs_and_independently_known_loads():
    instance,routes,cfg=case()
    result=run_calendar_experiment(instance,routes,cfg,0)
    report=result['stage2']['calendar_report']
    assert report['search_mode']=='exact_fixed_route_order' and report['validated']
    points=report['solutions']
    assert [p['used_vehicles'] for p in points]==[1,2,3,4]
    assert [p['total_cost'] for p in points]==[1700,1800,1900,2000]
    assert [p['var_worktime'] for p in points]==[2700,900,450,0]
    assert [sorted(p['vehicle_trips']) for p in points]==[[0,0,0,4],[0,0,2,2],[0,1,1,2],[1,1,1,1]]
    assert sum(p['chosen'] for p in points)==1
    summary=result['stage2']['summary']
    assert summary['total_cost']==summary['activation_cost']+summary['trip_fixed_cost']+summary['dist_cost']


def test_zero_mobilization_fee_honestly_can_collapse_to_one_point():
    instance,routes,cfg=case();cfg['VEHICLE_ACTIVATION_COST']=0
    result=run_calendar_experiment(instance,routes,cfg,0)
    assert result['stage2']['pareto_points']==[(1600.,0.)]


def test_more_trips_than_vehicles_are_allowed_without_overlap():
    instance,routes,cfg=case(k=1)
    result=run_calendar_experiment(instance,routes,cfg,0)
    assert result['stage2']['balanced_rtov']==[[0,0,0,0]]
    timeline,seq=engine.export_stage2_vehicle_timeline('Stage2_Balanced',result['days_routes'],instance['depots'],
        instance['customers_days_active'],instance['mats_days'],cfg,[0],result['stage2']['balanced_rtov'],
        result['stage2']['balanced_end'],route_stats=result['stage2']['route_stats'])
    assert seq.start_time_min.tolist()==[10,110,210,310]
    assert len(timeline)==12 and len(seq)==4


def test_vehicle_loading_occupancy_cannot_overlap_previous_return():
    instance,routes,cfg=case(n=2,k=2)
    first,second=instance['customers_days_active'][0]
    first.return_not_after=30
    second.depart_not_before=35;second.tw=(0,45);second.return_not_after=55
    result=run_calendar_experiment(instance,routes,cfg,0)
    assert all(p['used_vehicles']==2 for p in result['stage2']['calendar_report']['solutions'])
    cfg['K_VEHICLES']=1
    with pytest.raises(ValueError,match='装车、配送和返场'):
        run_calendar_experiment(instance,routes,cfg,0)


def test_conflict_can_delay_departure_within_order_window_and_export_actual_time():
    instance,routes,cfg=case(n=2,k=1)
    second=instance['customers_days_active'][0][1]
    second.depart_not_before=25;second.return_not_after=100
    result=run_calendar_experiment(instance,routes,cfg,0)
    stats=result['stage2']['route_stats'][0]
    assert stats[0]['back_time']==30 and stats[1]['loading_start_min']==30
    assert stats[1]['start_time_min']==40


def test_vehicle_release_and_individual_capacity_are_hard_constraints():
    instance,routes,cfg=case(n=1,k=2)
    cfg['CALENDAR_VEHICLES']=[{'capacity':5,'available_min':0},{'capacity':20,'available_min':20}]
    result=run_calendar_experiment(instance,routes,cfg,0)
    assert result['stage2']['balanced_rtov']==[[1]]
    assert result['stage2']['route_stats'][0][0]['loading_start_min']==20
    cfg['CALENDAR_VEHICLES'][1]['available_min']=1000
    with pytest.raises(ValueError):run_calendar_experiment(instance,routes,cfg,0)


def test_invalid_soft_penalty_composite_is_split_without_losing_customers():
    instance,routes,cfg=case(n=2,k=1)
    # Combined demand exceeds capacity, but two separated trips are feasible.
    cfg['VEHICLE_CAP']=10;routes=[[{'start':0,'end':0,'route':[0,1]}]]
    result=run_calendar_experiment(instance,routes,cfg,0)
    assert len(result['days_routes'][0])==2
    assert result['stage2']['summary']['cap_excess']==0


def test_independent_check_rejects_vehicle_overlap_even_with_valid_route_timings():
    instance,routes,cfg=case(n=2,k=2)
    second=instance['customers_days_active'][0][1];second.depart_not_before=10;second.return_not_after=30
    result=run_calendar_experiment(instance,routes,cfg,0)
    stats=tuple(result['stage2']['route_stats'][0])
    forged=State((30,0),(60,0),frozenset({0}),(0,0),stats,800.)
    with pytest.raises(ValueError,match='时间重叠'):
        validate_state(forged,result['days_routes'][0],_fleet(cfg),instance,cfg)


def test_bounded_search_is_not_reported_as_exhaustive():
    instance,routes,cfg=case(n=6)
    cfg.update(CALENDAR_MAX_STATES=4,CALENDAR_BEAM_WIDTH=4)
    result=run_calendar_experiment(instance,routes,cfg,0)
    assert result['stage2']['calendar_report']['search_mode']=='bounded_beam'
    assert result['stage2']['calendar_report']['validated']


def test_calendar_search_can_be_stopped():
    instance,routes,cfg=case()
    with pytest.raises(engine.ExperimentCancelled):
        run_calendar_experiment(instance,routes,cfg,0,should_stop=lambda:True)


@pytest.mark.parametrize('fee',[-1,'bad','nan','inf'])
def test_api_rejects_invalid_mobilization_fee_before_starting_worker(monkeypatch,fee):
    from zhenjie import app as vrp
    from metaforge.services import order_flow
    monkeypatch.setattr(order_flow,'current',lambda:None)
    response=vrp.app.test_client().post('/api/run',json={'n_runs':1,'vehicle_activation_cost':fee})
    assert response.status_code==400 and '启用费' in response.json['error']


def test_api_passes_editable_fee_and_calendar_search_budget_to_worker(monkeypatch):
    from zhenjie import app as vrp
    from metaforge.services import order_flow
    captured={}
    class Thread:
        def __init__(self,**kwargs):captured.update(kwargs)
        def start(self):pass
    monkeypatch.setattr(order_flow,'current',lambda:None)
    monkeypatch.setattr(vrp,'_job',{'status':'idle'})
    monkeypatch.setattr(vrp.threading,'Thread',Thread)
    monkeypatch.setattr(vrp,'_force_shared_fleet',lambda overrides:{**overrides,'K_VEHICLES':4,'VEHICLE_CAP':20})
    response=vrp.app.test_client().post('/api/run',json={'n_runs':1,'vehicle_activation_cost':250.5,'calendar_max_states':5000})
    assert response.status_code==200
    assert captured['args'][1]['VEHICLE_ACTIVATION_COST']==250.5
    assert captured['args'][1]['CALENDAR_MAX_STATES']==5000


def test_single_point_calendar_report_does_not_claim_vehicle_reuse_is_impossible():
    from zhenjie.pareto_report import make_report
    report=make_report([(10,20)],(10,20),(10,20),(10,20),{'T':1,'N_DEPOTS':1,'CALENDAR_MULTI_TRIP':True})
    assert '更换同规格车辆编号' not in report['message']
    assert '当前费用和时间窗' in report['message']


def test_new_pipeline_publishes_real_front_and_keeps_every_trip_on_map(tmp_path):
    instance,routes,cfg=case(k=1)
    # Full pipeline with actual PSO, exports and plots. Only output under tmp_path.
    cfg.update(N_PARTICLES=3,N_ITERS=2,DEPOT_COORDS=[(121,31)],DEPOT_TW=(0,10000),WORK_MINUTES=10000)
    frame=instance['customers_days_all'][0].copy()
    frame['depart_not_before']=[10,110,210,310]
    frame['return_not_after_min']=[90,190,290,390]
    frame['load_units']=10
    for key in ['CSV_PATTERN','RUN_RESULTS_CSV','RUN_SUMMARY_CSV','BEST_RUN_SUMMARY_CSV','ALNS_IMPROV_PER_RUN_CSV',
        'ALNS_IMPROV_SUMMARY_CSV','REP_PARETO_PNG','REP_PARETO_JSON','REP_WORKTIME_PNG','MAP_OUT_HTML',
        'BEST_STAGE2_TIMELINE_CSV','BEST_STAGE2_ROUTE_SEQ_CSV']:
        cfg[key]=str(tmp_path/engine.CFG[key])
    cfg['VEHICLE_CAP']=10
    result=engine.run_pipeline(cfg_overrides=cfg,day_frames=[frame])
    report=json.loads((tmp_path/'representative_pareto_front.json').read_text(encoding='utf-8'))
    assert report['model']=='calendar_multi_trip' and report['validated']
    assert report['solutions'][0]['vehicle_trips']==[4]
    html=(tmp_path/'best_stage2_routes_map.html').read_text(encoding='utf-8')
    assert html.count('L.polyline(')==4
    seq=pd.read_csv(tmp_path/engine.CFG['BEST_STAGE2_ROUTE_SEQ_CSV'])
    assert len(seq)==4 and seq.vehicle_id.tolist()==[1,1,1,1]
    assert result['pareto_report']==report
