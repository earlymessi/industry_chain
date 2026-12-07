import copy
import random
import time

import numpy as np

from metaforge.metaforge_runner import run_solver
from metaforge.utils.metrics import (
    compute_bottleneck_report,
    compute_composite_score,
    compute_schedule_metrics,
)
from metaforge.utils.solve_result import SolveResult, normalize_solver_output
from metaforge.utils.solver_registry import get_solver_spec, resolve_solver_id
from metaforge.services.performance import measure


def benchmark_comparison(objective, baseline):
    """No clipping: regression remains negative, and zero/invalid targets are explicit."""
    import math
    if objective is None or baseline is None:
        return {"benchmark_score": None, "improvement_pct": None}
    current, base = float(objective), float(baseline)
    if not all(math.isfinite(v) and v > 0 for v in (current, base)):
        return {"benchmark_score": None, "improvement_pct": None}
    return {"benchmark_score": 100 * base / current,
            "improvement_pct": 100 * (base - current) / base}


def run_single_solver(
    solver_name: str,
    problem,
    *,
    weights=None,
    resource_config=None,
    random_seed=None,
    solver_params=None,
    dynamic_events=None,
    benchmark=None,
) -> SolveResult:
    """运行单个求解器并返回规范化的 SolveResult。"""
    if random_seed is not None:
        random.seed(int(random_seed))
        np.random.seed(int(random_seed))

    solver_id = resolve_solver_id(solver_name)
    spec = get_solver_spec(solver_id)
    if random_seed is not None and spec.family=='rl':
        import torch
        torch.manual_seed(int(random_seed))
    display_name = spec.name_zh or spec.name_en

    problem_copy = copy.deepcopy(problem)
    events_copy = copy.deepcopy(dynamic_events) if dynamic_events else None

    with measure('production.solve', metadata={'solver':solver_id, 'jobs':len(problem_copy.jobs),
                 'operations':sum(len(j.tasks) for j in problem_copy.jobs), 'seed':random_seed}) as observation:
        output = run_solver(
            solver_id, problem_copy, dynamic_events=events_copy, weights=weights,
            resource_config=resource_config, solver_params=solver_params,
        )
        gantt_data = output.get("gantt_data", []) if isinstance(output, dict) else []
        metrics = compute_schedule_metrics(gantt_data, problem_copy, resource_config=resource_config)
        composite = float(compute_composite_score(metrics, weights=weights))
        result = normalize_solver_output(
            output, solver_id=solver_id, display_name=display_name,
            optimization_mode=spec.optimization_mode, metrics=metrics, composite_score=composite,
        )
        # Rule solvers may return a weighted objective as best_score; makespan is
        # always taken from the decoded schedule, not that weighted value.
        result.makespan = float(metrics.get('makespan', result.makespan))
        result.meta["bottleneck_report"] = compute_bottleneck_report(gantt_data, problem_copy)
        if not gantt_data or result.meta.get('error'):
            observation['status']='error'
        if benchmark and gantt_data:
            result.meta['benchmark']=benchmark
            result.meta.update(benchmark_comparison(composite, benchmark.get('score')))
        observation['metadata'].update(score=composite, makespan=result.makespan,
            benchmark_score=result.meta.get('benchmark_score'), improvement_pct=result.meta.get('improvement_pct'),
            baseline_objective=(benchmark or {}).get('score'))
        params={**spec.default_params, **(solver_params or {})}
        execution=(output or {}).get('execution',{}) if isinstance(output,dict) else {}
        observation['metadata'].update(device=execution.get('device'),cpu_threads=execution.get('cpu_threads'),
                                       training_episodes=execution.get('training_episodes'))
        observation['metadata'].update(iterations=params.get('max_iterations',params.get('iterations',params.get('generations',params.get('episodes')))),
                                       population=params.get('population_size',params.get('num_ants',params.get('pop_size'))))
        if observation['metadata']['iterations'] is None:
            observation['metadata']['iterations']=execution.get('generations',execution.get('episodes'))
        if observation['metadata']['population'] is None:observation['metadata']['population']=execution.get('pop_size')
    result.meta['solver_runtime_sec']=result.runtime_sec
    result.runtime_sec=round(observation['duration_sec'],6)
    return result


def compare_solvers(
    solver_names,
    problem,
    track_schedule=True,
    dynamic_events=None,
    *,
    weights=None,
    resource_config=None,
    random_seed=None,
    solver_params=None,
    include_benchmark=False,
    on_progress=None,
):
    """
    运行多个算法，返回 JSON 友好的字典（键为 solver_id）。
    """
    del track_schedule

    if random_seed is not None:
        random.seed(int(random_seed))
        np.random.seed(int(random_seed))

    results = {}
    instance_name = getattr(problem, "instance_name", "Unknown Instance")
    print(f"Server: Starting comparison on {instance_name}...")

    params_by_solver = solver_params or {}
    benchmark = None
    baseline_result = None
    if include_benchmark:
        try:
            baseline_result = run_single_solver('fcfs',problem,weights=weights,
                resource_config=resource_config,random_seed=random_seed)
            if baseline_result.gantt_data:
                benchmark={'id':'fcfs','name':baseline_result.name,'score':baseline_result.composite_score,
                           'best_score':baseline_result.makespan,'runtime_sec':baseline_result.runtime_sec,
                           'metrics':baseline_result.metrics}
        except Exception:
            # The baseline is observational; a failure must not suppress the requested solvers.
            benchmark = None

    solver_names=list(solver_names)
    def progress(completed,current=None):
        if on_progress:
            # Progress is observational; a disconnected consumer cannot abort solving.
            try:on_progress({'completed_solvers':completed,'total_solvers':len(solver_names),
                             'current_solver':current})
            except Exception:pass
    for index,name in enumerate(solver_names):
        solver_id = resolve_solver_id(name)
        spec = get_solver_spec(solver_id)
        display_name = spec.name_zh or spec.name_en
        print(f"Server: Running {display_name} ({solver_id})...")
        progress(index,display_name)

        per_solver_params = params_by_solver.get(solver_id) or params_by_solver.get(name)

        try:
            sr = run_single_solver(
                solver_id,
                problem,
                weights=weights,
                resource_config=resource_config,
                random_seed=random_seed,
                solver_params=per_solver_params,
                dynamic_events=dynamic_events,
                benchmark=benchmark,
            )
            entry = sr.to_api_dict()
            entry["bottleneck_report"] = sr.meta.get("bottleneck_report", {})
            entry["supports_weights_in_search"] = spec.supports_weights_in_search
            entry["family"] = spec.family
            entry['benchmark']=sr.meta.get('benchmark')
            entry.update(benchmark_comparison(entry.get('score') if entry.get('gantt_data') else None,
                                              (benchmark or {}).get('score')))
            results[solver_id] = entry
        except Exception as e:
            print(f"Error running {solver_id}: {e}")
            results[solver_id] = {
                "id": solver_id,
                "name": f"{display_name} (Error)",
                "best_score": 0,
                "score": 0,
                "runtime_sec": 0,
                "history": [],
                "gantt_data": [],
                "metrics": {},
                "optimization_mode": spec.optimization_mode,
                "family": spec.family,
                "error": str(e),
            }
        progress(index+1)

    return results
