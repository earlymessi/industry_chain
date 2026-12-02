import pytest

from metaforge.services.staff_load import staffing_analysis
from metaforge.services.staff_dispatch import build_staff_dispatch_preview, build_staff_snapshot


def operator(active=True):
    return dict(id=1,name='操作员',role='操作员',skills=['数控'],is_active=active)


def test_shortage_intervals_match_dispatch_at_peak():
    tasks=[dict(machine_id=0,start=0,end=2),dict(machine_id=1,start=1,end=3)]
    result=staffing_analysis(tasks,[operator()])
    assert result['stats']['max_peak']==2
    assert result['stats']['skilled_active']==1
    assert result['stats']['peak_shortage']==1
    assert result['stats']['shortage_minutes']==60
    assert result['stats']['shortage_person_minutes']==60
    assert result['stats']['total_hours']==4
    assert [(s['time'],s['end']) for s in result['shortages']]==[(1,2)]
    preview=build_staff_dispatch_preview(tasks,[operator()],[],result['stats']['peak_time'])
    assert preview['stats']['shortage']==result['stats']['peak_shortage']


def test_zero_operators_still_reports_all_shortages():
    tasks=[dict(machine_id=i,start=1,end=2) for i in range(3)]
    result=staffing_analysis(tasks,[operator(False)])
    assert result['stats']['skilled_active']==0
    assert result['stats']['peak_shortage']==3
    assert result['stats']['shortage_person_minutes']==180
    assert result['shortages'][0]['time']==1


def test_sequential_subminute_tasks_do_not_create_fake_parallel_demand():
    result=staffing_analysis([dict(machine_id=0,start=0,end=.005),dict(machine_id=1,start=.005,end=.01)], [operator()])
    assert result['stats']['max_peak']==1
    assert result['stats']['peak_shortage']==0
    assert result['shortages']==[]
    assert result['timeline'][0]['count']==1


def test_overlapping_rows_on_one_machine_count_one_operator():
    result=staffing_analysis([dict(machine_id=0,start=0,end=2),dict(machine_id=0,start=1,end=3)],[operator()])
    assert result['stats']['max_peak']==1
    assert result['stats']['total_hours']==3


def test_no_layout_does_not_break_headcount_or_invent_twin_position():
    tasks=[dict(machine_id=42,start=0,end=1)]
    result=build_staff_dispatch_preview(tasks,[operator()],[],.5)
    assert result['stats']['assigned']==1 and result['stats']['shortage']==0
    assert result['assignments'][0]['position_known'] is False
    assert result['assignments'][0]['x'] is None
    assert build_staff_snapshot([operator()],[],tasks,.5)==[]


@pytest.mark.parametrize('start,end',[(1,0),(-1,2),(0,float('inf')),(0,float('nan'))])
def test_invalid_times_are_rejected(start,end):
    with pytest.raises(ValueError):staffing_analysis([dict(machine_id=0,start=start,end=end)],[])
