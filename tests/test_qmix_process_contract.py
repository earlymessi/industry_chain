import copy
import json
from pathlib import Path
import subprocess
import sys
import pytest
from metaforge.operations.sources import fingerprint
from metaforge.services.qmix_process import validate


def contract():
    value=dict(schema='qmix-native-v1',processes=[dict(id=5,name='任务5',workstations=[0,1],predecessors=[]),
        dict(id=4,name='任务4',workstations=[0,1],predecessors=[5])],shared_resources={})
    return {**value,'version':fingerprint(value)}


def test_qmix_multi_capability_station_is_valid_with_explicit_process_ids():
    rows=[[0,2,0,0,5],[2,6,0,0,4]]
    assert [r['process'] for r in validate(rows,1,contract())]==[5,4]
    with pytest.raises(ValueError,match='不完整'):validate(rows,2,contract())
    with pytest.raises(ValueError,match='前置'):validate([[0,2,0,0,5],[1,6,1,0,4]],1,contract())
    with pytest.raises(ValueError,match='明确'):validate([[0,2,0,0]],1,contract())


def test_qmix_contract_cannot_be_silently_renamed_or_tampered():
    changed=contract();changed['processes'][0]['name']='其他工艺'
    with pytest.raises(ValueError,match='快照'):validate([],1,changed)


def test_native_environment_records_all_ten_products_with_fractional_times():
    root=Path(__file__).resolve().parents[1]
    script="""
import json,sys
sys.path.insert(0,sys.argv[1])
sys.path.insert(0,sys.argv[2])
from environment import ScheduleEnv
from metaforge.services.qmix_process import snapshot,validate
env=ScheduleEnv(10);env.seed(2);env.reset();profile=snapshot(env)
assert env.get_avail_agent_actions(9)[19]==0
for step in range(500):
 actions=[]
 for i in range(10):
  mask=env.get_avail_agent_actions(i)
  action=next(j for j,v in enumerate(mask) if v)
  if action<18:env.has_chosen_action(action,i)
  actions.append(action)
 _,done,info=env.step(actions)
 if done:break
assert done
rows=info['episodes_situation']
assert len(rows)==90 and {r[3] for r in rows}==set(range(10))
assert all(len(r)==5 for r in rows)
assert any(abs(r[1]-round(r[1]))>1e-6 for r in rows)
validate(rows,10,profile)
print(json.dumps({'products':10,'operations':len(rows),'steps':step+1}))
"""
    result=subprocess.run([sys.executable,'-c',script,str(root/'MASA-QMIX'),str(root/'src')],capture_output=True,text=True,timeout=45)
    assert result.returncode==0,result.stdout+'\n'+result.stderr
    assert json.loads(result.stdout.strip().splitlines()[-1])['operations']==90
