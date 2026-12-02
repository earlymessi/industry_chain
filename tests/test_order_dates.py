from datetime import datetime, timezone

import pytest

from metaforge.services.order_dates import absolute_date, delivery_window, migrate_window
from scripts.migrate_order_dates import changes_for


@pytest.mark.parametrize('value', [30, '30', -1, '', '2026-02-30T08:00', '2026-11-27'])
def test_public_order_window_rejects_relative_or_invalid_dates(value):
    with pytest.raises(ValueError):
        delivery_window(value, '2026-11-28T08:00')


def test_window_normalizes_timezone_and_preserves_minute_precision():
    assert delivery_window('2026-11-26T23:35Z', '2026-11-27T09:10') == (
        '2026-11-27T07:35+08:00', '2026-11-27T09:10+08:00')
    with pytest.raises(ValueError):
        delivery_window('2026-11-27T09:10', '2026-11-26T23:35Z')


def test_old_hours_migrate_across_days_using_saved_plan_origin():
    old = dict(order_id='1001', order_time_start=30, order_time_end=34, delivery_time_type='numeric')
    programs = [dict(_id='p1', orders=[dict(order_id='1001')], origin_at=datetime(2026, 11, 26))]
    values = changes_for(old, programs, 'p1')
    assert values['order_time_start'] == '2026-11-27T14:00+08:00'
    assert values['order_time_end'] == '2026-11-27T18:00+08:00'
    assert values['absolute_delivery_migration']['basis'] == 'saved_program:p1'
    assert changes_for({**old, **values}, programs, 'p1') is None
    assert (absolute_date(values['order_time_end']) - absolute_date(programs[0]['origin_at'].replace(tzinfo=timezone.utc))).total_seconds() == 34 * 3600


def test_unscheduled_migration_uses_creation_day_not_current_day():
    old = dict(order_id='new', order_time_start=20, order_time_end=30,
               delivery_time_type='numeric', created_at=datetime(2026, 11, 26, 23, 31))
    values = changes_for(old, [], None)
    assert values['order_time_start'] == '2026-11-27T04:00+08:00'
    assert values['order_time_end'] == '2026-11-27T14:00+08:00'
    assert 'creation_day' in values['absolute_delivery_migration']['basis']
    aware = {**old, 'created_at': old['created_at'].replace(tzinfo=timezone.utc)}
    assert changes_for(aware, [], None)['order_time_start'] == values['order_time_start']
    old.pop('created_at')
    with pytest.raises(ValueError):
        changes_for(old, [], None)


def test_invalid_historical_window_cannot_be_migrated():
    for start, end in [(30, 20), (float('nan'), 20), (-1, 20)]:
        with pytest.raises(ValueError):
            migrate_window(dict(order_time_start=start, order_time_end=end), '2026-11-26T08:00')
