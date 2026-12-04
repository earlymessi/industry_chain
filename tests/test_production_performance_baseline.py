import copy

import pytest

from metaforge.problems.jobshop import Job, JobShopProblem, Task
from metaforge.utils.compare_solvers import benchmark_comparison, compare_solvers


def test_regression_is_not_clipped_or_changed_to_a_win():
    assert benchmark_comparison(125,100)=={'benchmark_score':80,'improvement_pct':-25}
    assert benchmark_comparison(75,100)['improvement_pct']==25
    for current,base in [(0,0),(1,0),(None,1),(float('inf'),1),(-1,1)]:
        assert benchmark_comparison(current,base)['benchmark_score'] is None


def test_baseline_uses_same_constraints_without_changing_requested_solvers_or_input(monkeypatch,tmp_path):
    monkeypatch.setenv('METAFORGE_PERFORMANCE_DIR',str(tmp_path))
    jobs=[Job([Task(0,3,id=0),Task(1,2,id=1)],id=0),
          Job([Task(1,2,id=0),Task(0,1,id=1)],id=1)]
    problem=JobShopProblem(jobs,instance_name='baseline')
    before=copy.deepcopy([(t.duration,t.machine_id) for j in jobs for t in j.tasks])
    results=compare_solvers(['spt','lpt'],problem,weights={'makespan':1},random_seed=42,include_benchmark=True)
    assert set(results)=={'spt','lpt'}
    for entry in results.values():
        assert not entry.get('error')
        base=entry['benchmark']
        assert base['id']=='fcfs' and base['runtime_sec']>=0
        assert entry['benchmark_score']==pytest.approx(100*base['score']/entry['score'])
        assert entry['best_score']==entry['metrics']['makespan']
        for mid in [0,1]:
            slots=sorted((s['start'],s['end']) for s in entry['gantt_data'] if s['machine_id']==mid)
            assert all(a[1]<=b[0] for a,b in zip(slots,slots[1:]))
    assert before==[(t.duration,t.machine_id) for j in jobs for t in j.tasks]
