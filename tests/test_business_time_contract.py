from datetime import datetime, timezone, timedelta
import pytest
from metaforge.services.business_time import default_plan_origin, aware_origin, hour_tick_label, hour_range_label

def test_bson_naive_plan_anchor_is_utc_not_beijing_wall_time():
    from metaforge.services.business_time import plan_time_document, BEIJING
    original={'time_origin_at':datetime(2026,11,27,0,30),'created_at':datetime(2026,11,27,8,30)}
    result=plan_time_document(original)
    assert result['time_origin_at'].astimezone(BEIJING).hour==8
    assert result['created_at']==original['created_at']
    assert original['time_origin_at'].tzinfo is None

def test_default_calendar_origin_is_explicit_beijing_eight_oclock():
    origin=default_plan_origin()
    assert origin.tzinfo is not None
    assert origin.astimezone(timezone(timedelta(hours=8))).hour==8
    assert origin.minute==0

def test_calendar_anchor_normalizes_offsets_and_rejects_ambiguous_dates():
    assert aware_origin(datetime.fromisoformat('2026-11-27T08:00:00+08:00'))==datetime(2026,11,27,tzinfo=timezone.utc)
    with pytest.raises(ValueError):aware_origin(datetime(2026,11,27,8))

def test_numpy_plot_ticks_keep_the_saved_calendar_across_midnight():
    import numpy as np
    origin=datetime(2026,11,26,tzinfo=timezone.utc)
    assert hour_tick_label(np.int32(24),origin)=='11-27\n08:00'
    assert hour_tick_label(np.float64(18.7),origin)=='11-27\n02:42'

def test_fuzzy_arrival_annotations_use_dates_for_all_three_time_estimates():
    origin=datetime(2026,11,26,tzinfo=timezone.utc)
    assert hour_range_label((30,31,32),origin)=='11-27\n14:00/15:00/16:00'
    assert hour_range_label((15,16,17),origin)=='11-26 23:00\n11-27 00:00\n11-27 01:00'
