import numpy as np
import pytest

from metaforge.services import supply_history as history


def inputs():
    return history.input_snapshot(
        [('1001', dict(customer_id='101', order_time_start='2026-11-27T14:00+08:00', order_time_end='2026-11-27T18:00+08:00'))],
        {'1001': [dict(product_id='1', quantity=5)]},
        [dict(product_id='1', product_name='冰箱', takt=1, pc=100, pallet=1)],
        [dict(vehicle_id='7', capacity=20, constcost=200, varcost=10)],
        [dict(customer_id='101', customer_name='客户甲')], [[.5, 1, 1.5], [0, 0, 0]],
        '2026-11-26T08:00+08:00', dict(seed=42, max_iteration=10, population_num=50))


def decoder(index):
    # One product and one batch, with triangular uncertain departure/return times.
    return (None, None, {'nodes': [[0]], 'vehicle': [0]}, None, None, None,
            np.array([[18.5 + index]]), np.array([[28.5 + index]]),
            {'start': [[28.5 + index] * 3], 'end': [[32 + index, 33 + index, 34 + index]]}, None)


def test_snapshot_freezes_dates_units_matrices_and_quantities():
    snapshot = inputs()
    assert snapshot['time_unit'] == 'minutes'
    assert snapshot['orders'][0]['window_end'] == '2026-11-27T18:00+08:00'
    assert snapshot['parameters']['products'][0]['takt_minutes'] == 60
    assert snapshot['parameters']['travel_minutes'][0] == [30, 60, 90]
    assert snapshot['parameters']['travel_customer_ids'] == ['101']
    solutions, selected = history.decoded_solutions(np.array([[100, .5, 100, 0], [200, 0, 0, 100]]), decoder, snapshot)
    assert selected == 2
    assert len(solutions) == 2
    first = solutions[0]
    assert first['penalty_minutes'] == 30
    assert first['timeline'][0]['start'] == 18.5 * 60
    assert first['batches'][0]['production_start_at'] == '2026-11-27T02:30:00+08:00'
    assert first['batches'][0]['return_at'] == '2026-11-27T18:00:00+08:00'
    assert first['batches'][0]['vehicle_id'] == '7'
    assert first['batches'][0]['order_ids'] == ['1001']


def test_empty_or_nonfinite_results_cannot_be_archived():
    with pytest.raises(ValueError):
        history.save(inputs(), [], 1)
    with pytest.raises(ValueError):
        history.fingerprint({'cost': float('nan')})
    for key in ['../other', 'a/b', '', '$invalid']:
        with pytest.raises(ValueError):
            history.detail(key)


def test_default_candidate_checks_vehicle_return_before_next_dispatch():
    overlap=[dict(vehicle_id='1',dispatch_start_h=10,return_end_h=50),dict(vehicle_id='1',dispatch_start_h=20,return_end_h=60)]
    separate=[overlap[0],{**overlap[1],'vehicle_id':'2'}]
    assert not history.vehicle_batches_compatible(overlap)
    assert history.vehicle_batches_compatible(separate)
    assert history.vehicle_batches_compatible([overlap[0],dict(vehicle_id='1',dispatch_start_h=50,return_end_h=70)])
    assert history.select_solution([[100,0],[200,0]],[{'batches':overlap},{'batches':separate}])==1


def test_snapshot_preserves_vehicle_availability():
    snapshot=history.input_snapshot(
        [('O',dict(customer_id='C',order_time_start='2026-12-01T08:00+08:00',order_time_end='2026-12-13T08:00+08:00'))],
        {'O':[dict(product_id='1',quantity=80)]},
        [dict(product_id='1',product_name='冰箱',takt=1,pc=100,pallet=1)],
        [dict(vehicle_id='V',vehicle_name='自有车',capacity=120,constcost=600,varcost=8,
              available_at='2026-12-10T08:00+08:00')],
        [],[[1,2,3],[0,0,0]],'2026-11-26T08:00+08:00',dict(seed=42))
    assert snapshot['parameters']['vehicles'][0]['available_at']=='2026-12-10T08:00+08:00'
