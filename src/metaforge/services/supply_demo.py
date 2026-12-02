"""Explicit example-data repairs; never applied by ordinary calculation."""
from __future__ import annotations

import copy
from datetime import timedelta

from metaforge.services.order_dates import absolute_date

SCENARIO = 'fridge_reserved_fleet_v2'


def reserved_fleet(vehicles, origin):
    """Owned vehicles finish existing contracts; two hire vehicles are ready.

    Quantities, product parameters, capacities and delivery windows stay intact.
    Prices are example model parameters, not commercial transport quotations.
    """
    rows = sorted(copy.deepcopy(vehicles), key=lambda row: str(row['vehicle_id']))
    if len(rows) != 6:
        raise ValueError('本示例需要6辆车；不会自动覆盖其他规模车队')
    start = absolute_date(origin)
    for row, day, fixed, variable in zip(rows,
            [18,17,16,15,0,0], [600,650,750,850,1100,1300], [8,8,9,10,12,14]):
        row.update(constcost=fixed, varcost=variable, scenario=SCENARIO,
            available_at=(start+timedelta(days=day)).isoformat(timespec='minutes') if day else None,
            vehicle_name=f"{'自有' if day else '外协'}配送车{row['vehicle_id']}",
            availability_note='完成既定运输合同后可用' if day else '可即时调用的外协运力')
    return rows


def correct_seed_travel(matrix):
    """Repair only the known minute-valued example, without guessing other data."""
    result = copy.deepcopy(matrix)
    if result.get('time_unit') == 'hours':
        return result
    averages = [float(t[1]) for t in result['factory_to'] if t and float(t[1]) > 0]
    if not averages or any(not 45 <= value <= 180 for value in averages):
        raise ValueError('运输矩阵不符合旧示例的分钟数据，拒绝猜测单位')
    result['factory_to'] = [[float(value)/60 for value in triple] for triple in result['factory_to']]
    result['retail_to'] = [[[float(value)/60 for value in triple] for triple in row] for row in result['retail_to']]
    result.update(time_unit='hours', scenario=SCENARIO)
    return result
