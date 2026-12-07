"""Execution changes keep complete schedules, budgets and explicit device control."""
from concurrent.futures import ThreadPoolExecutor
from collections import Counter

import pytest
import torch

from metaforge.solvers import torch_runtime as runtime
from metaforge.problems.jobshop import Job,JobShopProblem,Task
from metaforge.utils.compare_solvers import compare_solvers,run_single_solver
from metaforge.utils.solver_registry import instantiate_solver


def problem():
    return JobShopProblem([
        Job([Task(0,2,id=0),Task(1,3,id=1)],id=0),
        Job([Task(1,1,id=0),Task(0,4,id=1)],id=1)],instance_name='execution-policy')


def test_cpu_default_does_not_follow_cuda_availability(monkeypatch):
    monkeypatch.delenv('METAFORGE_RL_DEVICE',raising=False)
    monkeypatch.setattr(torch.cuda,'is_available',lambda:True)
    for solver in ['dqn-naive','dqn-replay','neuroevo','ppo']:
        assert instantiate_solver(solver,problem()).device.type=='cpu'


def test_thread_setting_is_once_per_process_even_with_concurrent_requests(monkeypatch):
    calls=[]
    monkeypatch.setattr(runtime,'_configured_pid',None)
    monkeypatch.setenv('METAFORGE_TORCH_THREADS','2')
    monkeypatch.setattr(torch,'set_num_threads',lambda n:calls.append(n))
    with ThreadPoolExecutor(max_workers=4) as pool:
        list(pool.map(lambda _:runtime.configure_torch_runtime(),range(12)))
    assert calls==[2]


def test_explicit_unavailable_gpu_reports_error_and_invalid_config_is_rejected(monkeypatch):
    monkeypatch.setattr(torch.cuda,'is_available',lambda:False)
    assert runtime.scheduling_device('auto').type=='cpu'
    with pytest.raises(ValueError,match='CUDA'):runtime.scheduling_device('cuda')
    with pytest.raises(ValueError,match='仅支持'):runtime.scheduling_device('wrong')
    monkeypatch.setattr(runtime,'_configured_pid',None)
    monkeypatch.setenv('METAFORGE_TORCH_THREADS','0')
    with pytest.raises(ValueError,match='正整数'):runtime.configure_torch_runtime()


@pytest.mark.parametrize('solver,params',[
    ('dqn-naive',{'episodes':2}),('dqn-replay',{'episodes':2}),
    ('neuroevo',{'pop_size':4,'generations':2}),('ppo',{'episodes':3})])
def test_neural_results_keep_precedence_machine_exclusivity_and_training_budget(solver,params):
    result=run_single_solver(solver,problem(),random_seed=42,solver_params={'device':'cpu',**params})
    execution=result.meta['execution']
    assert execution['device']=='cpu'
    for key,value in params.items():assert execution[key]==value
    assert Counter(result.sequence)==Counter({0:2,1:2})
    assert len(result.gantt_data)==4
    for machine in [0,1]:
        slots=sorted((r['start'],r['end']) for r in result.gantt_data if r['machine_id']==machine)
        assert all(a[1]<=b[0] for a,b in zip(slots,slots[1:]))
    for job in [0,1]:
        slots=sorted((r['operation_id'],r['start'],r['end']) for r in result.gantt_data if r['job_id']==job)
        assert slots[0][2]<=slots[1][1]


def test_progress_reaches_completion_when_one_solver_fails(monkeypatch):
    from metaforge.utils import compare_solvers as module
    original=module.run_single_solver
    def run(name,*args,**kwargs):
        if name=='lpt':raise ValueError('fixture failure')
        return original(name,*args,**kwargs)
    monkeypatch.setattr(module,'run_single_solver',run)
    updates=[]
    results=compare_solvers(['spt','lpt'],problem(),on_progress=updates.append)
    assert results['lpt']['error']=='fixture failure'
    assert updates[-1]=={'completed_solvers':2,'total_solvers':2,'current_solver':None}
    assert updates[0]['current_solver']
