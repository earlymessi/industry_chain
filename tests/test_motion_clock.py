import asyncio
from datetime import datetime, timedelta, timezone
import pytest
from metaforge.services.motion_clock import elapsed_for_time, time_for_elapsed
from metaforge.services.production_execution import configure_motion_clock, resume_execution
from test_execution_animation_clock import Collection, paused


WINDOWS = [dict(start=.1, end=.11, seconds=8)]


def test_whole_mes_clock_slows_only_inside_motion_window():
    assert time_for_elapsed(1.2, 1, 300, WINDOWS) == pytest.approx(.1)
    assert time_for_elapsed(5.2, 1, 300, WINDOWS) == pytest.approx(.105)
    assert time_for_elapsed(9.2, 1, 300, WINDOWS) == pytest.approx(.11)
    assert time_for_elapsed(10.4, 1, 300, WINDOWS) == pytest.approx(.21)


def test_clock_mapping_is_invertible_with_overlapping_motion_windows():
    windows = WINDOWS + [dict(start=.105, end=.12, seconds=10)]
    for sim in (0, .05, .1, .103, .108, .115, .2):
        elapsed = elapsed_for_time(sim, 300, windows)
        assert time_for_elapsed(elapsed, 1, 300, windows) == pytest.approx(sim)


def test_enabling_and_disabling_motion_preserves_paused_progress():
    collection = Collection(paused())
    windows = [dict(start=1.9, end=2.1, seconds=8)]
    result = asyncio.run(configure_motion_clock(collection, windows))
    assert result['sim_time'] == 2
    assert result['motion_windows'] == windows
    resumed = asyncio.run(resume_execution(collection))
    assert 2-1e-9 <= resumed['sim_time'] < 2.01


def test_persistent_clock_advances_during_background_without_ui_timer():
    from metaforge.services.production_execution import compute_sim_time
    started = (datetime.now(timezone.utc) - timedelta(seconds=5.2)).isoformat()
    assert compute_sim_time(started_at_wall=started, sim_speed=300, makespan=1,
        status='running', motion_windows=WINDOWS) == pytest.approx(.105, abs=.001)
