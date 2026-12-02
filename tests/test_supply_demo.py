import pytest

from metaforge.services.supply_demo import reserved_fleet, correct_seed_travel
from metaforge.services.vehicle_availability import available_hours, available_at


def test_fleet_release_dates_preserve_capacity_and_support_hired_vehicles():
    original=[dict(vehicle_id=str(i),capacity=120) for i in range(6)]
    rows=reserved_fleet(original,'2026-11-26T08:00+08:00')
    assert [row['capacity'] for row in rows]==[120]*6
    assert [available_hours(row,'2026-11-26T08:00+08:00') for row in rows]==[432,408,384,360,0,0]
    assert 'available_at' not in original[0]
    assert available_hours({},'2026-11-26T08:00+08:00')==0
    assert available_hours({'available_at':'2026-11-25T08:00+08:00'},'2026-11-26T08:00+08:00')==0
    with pytest.raises(ValueError):
        available_at('invalid')


def test_example_travel_repair_converts_once_and_rejects_unknown_units():
    original=dict(factory_to=[[0,0,0],[80,100,125]],retail_to=[[[0,0,0]]])
    result=correct_seed_travel(original)
    assert result['factory_to'][1][1]==pytest.approx(100/60)
    assert correct_seed_travel(result)==result
    assert original['factory_to'][1][1]==100
    with pytest.raises(ValueError,match='拒绝猜测'):
        correct_seed_travel(dict(factory_to=[[1,2,3]],retail_to=[]))
