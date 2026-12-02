import pytest
from metaforge.services.agv_plan import plan_transfers
from metaforge.utils.problem_builder import build_problem_from_custom_jobs, resolve_task_duration


def test_manual_duration_survives_saved_process_parameters_and_parameter_edit_recalculates():
    task=dict(machine_id=0,duration=2,setup_time=.5,unit_time=.1,quantity=10,agv_time=.25,duration_input_mode='manual')
    problem,_,_=build_problem_from_custom_jobs([dict(name='工序时间编辑',quantity=10,tasks=[task])])
    assert problem.get_schedule([0])[0]['end']==pytest.approx(2)
    assert task['setup_time']==.5 and task['unit_time']==.1
    task['duration_input_mode']='parameters'
    problem,_,_=build_problem_from_custom_jobs([dict(name='工艺参数编辑',quantity=10,tasks=[task])])
    assert problem.get_schedule([0])[0]['end']==pytest.approx(1.75)


def test_agv_allowance_is_included_once_and_survives_gantt():
    job=dict(name='工单',quantity=10,tasks=[dict(machine_id=0,duration=1),
        dict(machine_id=1,duration=2,setup_time=0,unit_time=.1,agv_time=1/6)])
    problem,_,_=build_problem_from_custom_jobs([job])
    rows=problem.get_schedule([0,0])
    assert rows[-1]['end']==pytest.approx(2+1/6)
    assert rows[-1]['agv_time']==pytest.approx(1/6)
    result=plan_transfers(rows,[dict(from_machine=0,to_machine=1,travel_minutes=10)],[dict(agv_id=1)])
    task=result['tasks'][0]
    assert task['arrival_time']-task['planned_pickup']==pytest.approx(1/6)
    assert task['arrival_time']==pytest.approx(task['delivery_deadline'])
    assert result['conflict_count']==0
    assert resolve_task_duration(dict(duration=1.5,agv_time=.25))==1.5


def test_unknown_routes_and_unreserved_time_are_explicit_conflicts():
    rows=[dict(job_id=0,machine_id=0,start=0,end=1),dict(job_id=0,machine_id=1,start=1,end=2)]
    missing=plan_transfers(rows,[],[dict(agv_id=1)])
    assert missing['conflict_count']==1 and missing['tasks'][0]['route_missing']
    known=plan_transfers(rows,[dict(from_machine=0,to_machine=1,travel_minutes=10)],[dict(agv_id=1)])
    assert known['conflict_count']==1
    assert known['tasks'][0]['arrival_time']>known['tasks'][0]['delivery_deadline']


def test_one_agv_cannot_overlap_two_transfers():
    rows=[]
    for job in range(2):
        rows += [dict(job_id=job,machine_id=0,start=0,end=1),dict(job_id=job,machine_id=1,start=1,end=2,agv_time=.25)]
    routes=[dict(from_machine=0,to_machine=1,travel_minutes=15),dict(from_machine=1,to_machine=0,travel_minutes=15)]
    one=plan_transfers(rows,routes,[dict(agv_id=1)])
    assert one['conflict_count']==1
    assert one['tasks'][1]['planned_pickup']>=one['tasks'][0]['arrival_time']+.25
    two=plan_transfers(rows,routes,[dict(agv_id=1),dict(agv_id=2)])
    assert two['conflict_count']==0


def test_negative_or_excessive_agv_time_is_rejected():
    for value in [-1,float('inf'),2]:
        with pytest.raises(ValueError):resolve_task_duration(dict(duration=1,agv_time=value))


def test_custom_prices_follow_beijing_plan_origin():
    from metaforge.utils.metrics import compute_schedule_metrics
    prices=[0.3]*24;prices[8]=2;prices[9]=4
    config=dict(machine_powers={'0':6},hourly_prices=prices,price_origin_at='2026-11-27T08:30+08:00')
    result=compute_schedule_metrics([dict(job_id=0,machine_id=0,start=0,end=1)],
        problem=type('P',(),{'jobs':[]})(),resource_config=config)
    assert result['energy_cost']==pytest.approx(18) # half-hour at each tariff


def test_staffing_total_is_not_rounded_to_whole_hours():
    from metaforge.services.staff_load import staffing_load
    timeline, stats=staffing_load([dict(machine_id=0,start=0,end=1),dict(machine_id=1,start=1,end=130/60)])
    assert stats['total_hours']*60==pytest.approx(130)
    assert stats['max_peak']==1
    assert len(timeline)==130
    from metaforge.services.staff_dispatch import machines_running_at
    running=machines_running_at([dict(machine_id=0,start=0,end=1),dict(machine_id=1,start=1,end=2)],1)
    assert [row['machine_id'] for row in running]==[1]
