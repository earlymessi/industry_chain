import asyncio,copy
from datetime import datetime,timedelta,timezone
import pytest
from metaforge.services.production_execution import ACTIVE_ID,resume_execution,change_execution_speed,compute_sim_time

class Collection:
    def __init__(self,doc):self.doc=copy.deepcopy(doc)
    async def find_one(self,q):return copy.deepcopy(self.doc)
    async def replace_one(self,q,doc,upsert=False):self.doc=copy.deepcopy(doc)

def paused():
    now=datetime.now(timezone.utc)
    return dict(_id=ACTIVE_ID,status='paused',plan_id='one',sim_time=2,sim_time_frozen=2,makespan=10,sim_speed=60,
        started_at_wall=(now-timedelta(seconds=130)).isoformat(),paused_at_wall=(now-timedelta(seconds=10)).isoformat(),paused_accum_sec=0)

def test_resume_keeps_elapsed_simulation_and_does_not_restart():
    original=paused();coll=Collection(original)
    result=asyncio.run(resume_execution(coll))
    assert 2-1e-9<=result['sim_time']<2.01
    assert result['started_at_wall']==original['started_at_wall']

def test_speed_change_preserves_paused_clock_and_continues_at_new_rate():
    coll=Collection(paused())
    result=asyncio.run(change_execution_speed(coll,300))
    assert result['sim_time']==2 and result['sim_time_frozen']==2
    resumed=asyncio.run(resume_execution(coll))
    assert 2-1e-9<=resumed['sim_time']<2.01
    start=datetime.now(timezone.utc)-timedelta(seconds=24+1)
    value=compute_sim_time(started_at_wall=start.isoformat(),sim_speed=300,makespan=10,status='running')
    assert value==pytest.approx(2+300/3600,abs=.01)
    with pytest.raises(ValueError):asyncio.run(change_execution_speed(coll,0))
