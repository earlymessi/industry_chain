"""Calendar vehicle assignment: feasible multi-trip reuse versus fleet mobilization.

Routes are produced by the existing first stage. This second stage enumerates
vehicle assignments in a fixed release/deadline order; for larger searches it
uses a bounded, diverse beam. It never treats a late route as a cheap solution.
"""
from __future__ import annotations

from dataclasses import dataclass
import math


@dataclass(frozen=True)
class State:
    available: tuple
    loads: tuple
    used: frozenset
    assignments: tuple
    stats: tuple
    trip_cost: float = 0.0


def variance(loads):
    mean = sum(loads) / len(loads)
    return sum((v - mean) ** 2 for v in loads) / len(loads)


def objective(state, fee):
    return state.trip_cost + len(state.used) * fee, variance(state.loads)


def _fleet(cfg):
    k = int(cfg['K_VEHICLES'])
    saved = cfg.get('CALENDAR_VEHICLES') or []
    if saved and len(saved) != k:
        raise ValueError('车辆快照数量与车队不一致，请重新关联订单计划')
    fleet = [dict(capacity=float(saved[i]['capacity']) if saved else float(cfg['VEHICLE_CAP']),
                  available_min=float(saved[i].get('available_min', 0)) if saved else 0.0) for i in range(k)]
    if not k or any(not math.isfinite(v['capacity']) or v['capacity'] <= 0 or
                    not math.isfinite(v['available_min']) or v['available_min'] < 0 for v in fleet):
        raise ValueError('车辆容量及可用时间无效')
    return fleet


def _prepare_routes(instance, days_routes, cfg):
    from zhenjie.shili_run2 import route_cost_and_stats
    if len(days_routes) != 1 or len(instance['depots']) != 1:
        raise ValueError('连续日历多趟调度需要单配送中心与一条连续时间轴')
    customers = instance['customers_days_active'][0]
    mats = instance['mats_days'][0]
    def stats(seq):
        return route_cost_and_stats(0, 0, seq, instance['depots'], customers,
            mats['dist_dc_km'], mats['dist_cc_km'], mats['dist_cd_km'],
            mats['time_dc_min'], mats['time_cc_min'], mats['time_cd_min'], cfg)[1]
    routes = []
    for route in days_routes[0]:
        st = stats(route['route'])
        # The original PSO uses soft penalties. Repair a penalized composite route
        # into separate trips; the hard calendar checks still reject bad singletons.
        sequences = [[cid] for cid in route['route']] if any(st[key] > 1e-7 for key in
                    ('tw_late_min', 'depot_late_min', 'cap_excess')) else [route['route']]
        routes.extend({'start': 0, 'end': 0, 'route': seq, **stats(seq)} for seq in sequences)
    seen = [cid for route in routes for cid in route['route']]
    if sorted(seen) != list(range(len(customers))):
        raise ValueError('配送路线存在遗漏或重复客户，未发布')
    routes.sort(key=lambda r: (max(customers[c].depart_not_before for c in r['route']),
                              min(customers[c].tw[1] for c in r['route']), tuple(r['route'])))
    return routes


def _extend(state, route, vehicle, fleet, instance, cfg):
    from zhenjie.shili_run2 import route_cost_and_stats
    loading = float(cfg.get('CALENDAR_LOADING_MINUTES', 10))
    earliest = max(state.available[vehicle], fleet[vehicle]['available_min']) + loading
    mats = instance['mats_days'][0]
    cost, st = route_cost_and_stats(0, 0, route['route'], instance['depots'],
        instance['customers_days_active'][0], mats['dist_dc_km'], mats['dist_cc_km'], mats['dist_cd_km'],
        mats['time_dc_min'], mats['time_cc_min'], mats['time_cd_min'],
        {**cfg, 'VEHICLE_CAP': fleet[vehicle]['capacity']}, return_timeline=True, departure_not_before=earliest)
    if any(st[key] > 1e-7 for key in ('tw_late_min', 'depot_late_min', 'cap_excess')):
        return None
    st['loading_start_min'] = st['start_time_min'] - loading
    st['loading_time_min'] = loading
    st['worktime_min'] += loading
    available, loads = list(state.available), list(state.loads)
    available[vehicle] = st['back_time']; loads[vehicle] += st['worktime_min']
    return State(tuple(available), tuple(loads), state.used | {vehicle}, state.assignments + (vehicle,),
                 state.stats + (st,), state.trip_cost + cost)


def _choices(state, route, fleet, instance, cfg):
    # Identical, unused or identically occupied vehicles are interchangeable.
    seen = set()
    for vid, spec in enumerate(fleet):
        signature = (spec['capacity'], spec['available_min'], state.available[vid], state.loads[vid], vid in state.used)
        if signature in seen: continue
        seen.add(signature)
        candidate = _extend(state, route, vid, fleet, instance, cfg)
        if candidate is not None:
            yield candidate


def _beam(states, fee, width):
    """Preserve each used-fleet size plus objective extremes, not only low cost."""
    buckets = {}
    for state in states:
        buckets.setdefault(len(state.used), []).append(state)
    kept = []
    quota = max(2, width // max(1, len(buckets)))
    for bucket in buckets.values():
        # Future feasibility depends on availability, not just current objectives.
        orders = [sorted(bucket, key=lambda s: (objective(s, fee)[1], sum(s.available))),
                  sorted(bucket, key=lambda s: (objective(s, fee)[0], max(s.available))),
                  sorted(bucket, key=lambda s: (max(s.available), objective(s, fee)[1]))]
        selected = set()
        for i in range(quota):
            order = orders[i % len(orders)]
            for state in order:
                key = state.assignments
                if key not in selected:
                    kept.append(state); selected.add(key); break
    return kept[:width]


def _front(states, fee):
    # Sorting makes this an O(n log n) exact nondominance filter in two objectives.
    ordered = sorted(states, key=lambda s: objective(s, fee))
    front, best_var = [], float('inf')
    for state in ordered:
        if objective(state, fee)[1] < best_var - 1e-7:
            front.append(state); best_var = objective(state, fee)[1]
    return front


def _greedy(initial, routes, fleet, instance, cfg, fee, balanced):
    state = initial
    for route in routes:
        candidates = list(_choices(state, route, fleet, instance, cfg))
        if not candidates: return None
        state = min(candidates, key=lambda s: objective(s, fee)[::-1] if balanced else objective(s, fee))
    return state


def validate_state(state, routes, fleet, instance, cfg):
    """Replay every reported route; check occupancy including loading independently."""
    from zhenjie.shili_run2 import route_cost_and_stats
    customers = instance['customers_days_active'][0]; mats = instance['mats_days'][0]
    loading = float(cfg.get('CALENDAR_LOADING_MINUTES', 10))
    intervals = [[] for _ in fleet]; loads = [0.0] * len(fleet); cost = 0.0
    if len(state.assignments) != len(routes) or len(state.stats) != len(routes):
        raise ValueError('车辆分配未覆盖所有路线')
    for route, vid, st in zip(routes, state.assignments, state.stats):
        if not 0 <= vid < len(fleet): raise ValueError('路线车辆不存在')
        start = st['start_time_min']; load_start = start - loading
        if load_start < fleet[vid]['available_min'] - 1e-7:
            raise ValueError('车辆在可用时间之前装车')
        recost, replay = route_cost_and_stats(0, 0, route['route'], instance['depots'], customers,
            mats['dist_dc_km'], mats['dist_cc_km'], mats['dist_cd_km'], mats['time_dc_min'], mats['time_cc_min'], mats['time_cd_min'],
            {**cfg, 'VEHICLE_CAP': fleet[vid]['capacity']}, return_timeline=True, departure_not_before=start)
        if any(replay[k] > 1e-7 for k in ('tw_late_min', 'depot_late_min', 'cap_excess')):
            raise ValueError('候选方案违反容量、交期或返场限制')
        if not math.isclose(replay['back_time'], st['back_time'], rel_tol=0, abs_tol=1e-7):
            raise ValueError('候选方案返场时刻与独立复算不一致')
        if replay['timeline'] != st['timeline']:
            raise ValueError('候选路线时间轴与独立复算不一致')
        intervals[vid].append((load_start, st['back_time']))
        loads[vid] += replay['worktime_min'] + loading; cost += recost
    for bookings in intervals:
        ordered = sorted(bookings)
        if any(a[1] > b[0] + 1e-7 for a, b in zip(ordered, ordered[1:])):
            raise ValueError('同一车辆的装车、配送或返场时间重叠')
    if any(not math.isclose(a, b, rel_tol=0, abs_tol=1e-6) for a, b in zip(loads, state.loads)) or not math.isclose(cost, state.trip_cost, rel_tol=0, abs_tol=1e-6):
        raise ValueError('候选方案费用或负荷与独立复算不一致')
    if state.used != frozenset(state.assignments): raise ValueError('启用车辆计数不一致')


def _summary(state, scheme, cfg):
    def total(key): return sum(s[key] for s in state.stats)
    activation = len(state.used) * float(cfg['VEHICLE_ACTIVATION_COST'])
    return dict(scheme=scheme, total_routes=len(state.stats), used_vehicles=len(state.used),
        total_dist_km=total('dist_km'), total_cost=state.trip_cost + activation,
        route_operating_cost=state.trip_cost + activation, dispatch_cost=0.0,
        activation_cost=activation, trip_fixed_cost=total('fixed_cost'), fixed_cost=total('fixed_cost') + activation,
        dist_cost=total('dist_cost'), penalty_cost=total('penalty_cost'),
        tw_late_min=total('tw_late_min'), depot_late_min=total('depot_late_min'), cap_excess=total('cap_excess'),
        tw_late_cost=total('tw_late_cost'), depot_late_cost=total('depot_late_cost'), capacity_cost=total('capacity_cost'),
        mean_worktime_min=sum(state.loads) / len(state.loads), var_worktime=variance(state.loads),
        max_worktime_min=max(state.loads), min_worktime_min=min(state.loads), Ak=list(state.loads))


def run_calendar_experiment(instance, days_routes, cfg, run_id, should_stop=None):
    from zhenjie.shili_run2 import ExperimentCancelled, pick_balanced_pareto
    fee = float(cfg['VEHICLE_ACTIVATION_COST']); loading = float(cfg.get('CALENDAR_LOADING_MINUTES', 10))
    if not math.isfinite(fee) or fee < 0 or not math.isfinite(loading) or loading < 0:
        raise ValueError('车辆启用费和装车时间必须为非负有限数')
    fleet = _fleet(cfg); routes = _prepare_routes(instance, days_routes, cfg)
    initial = State(tuple(v['available_min'] for v in fleet), (0.0,) * len(fleet), frozenset(), (), ())
    states, exhaustive, examined = [initial], True, 0
    limit = max(2, int(cfg.get('CALENDAR_MAX_STATES', 20000)))
    width = min(limit, max(2, int(cfg.get('CALENDAR_BEAM_WIDTH', 256))))
    for route in routes:
        expanded = []
        for state in states:
            if should_stop and should_stop(): raise ExperimentCancelled('连续日历车辆调度已停止')
            children = list(_choices(state, route, fleet, instance, cfg)); examined += len(children)
            expanded.extend(children)
            if len(expanded) > limit:
                exhaustive = False; expanded = _beam(expanded, fee, width)
        if not expanded:
            raise ValueError('当前车队无法在订单时间窗内完成装车、配送和返场，请增加运力或调整上游时间预算')
        states = expanded if exhaustive else _beam(expanded, fee, width)
    b1 = _greedy(initial, routes, fleet, instance, cfg, fee, False)
    b2 = _greedy(initial, routes, fleet, instance, cfg, fee, True)
    candidates = states + [s for s in (b1, b2) if s is not None]
    front = _front(candidates, fee)
    if not front: raise ValueError('未得到通过硬约束检查的配送方案')
    # Failed greedy heuristics fall back to complete feasible candidates; never
    # report a partial, late or overloaded baseline as if it were valid.
    b1 = b1 or min(front, key=lambda s: objective(s, fee))
    b2 = b2 or min(front, key=lambda s: objective(s, fee)[::-1])
    archive = [(objective(s, fee)[0], objective(s, fee)[1], [list(s.assignments)], [[0] * len(routes)],
                [objective(s, fee)[0]], list(s.loads)) for s in front]
    chosen_tuple = pick_balanced_pareto(archive)
    chosen = next(s for s in front if objective(s, fee) == chosen_tuple[:2])
    for state in front + [b1, b2]: validate_state(state, routes, fleet, instance, cfg)
    details = []
    for state in front:
        cost, var = objective(state, fee)
        details.append(dict(total_cost=cost, var_worktime=var, used_vehicles=len(state.used),
            activation_cost=len(state.used) * fee, trip_cost=state.trip_cost,
            vehicle_trips=[state.assignments.count(i) for i in range(len(fleet))],
            chosen=state is chosen, routes=[dict(route_id=i, vehicle_id=v + 1, start_time_min=st['start_time_min'],
                loading_start_min=st['loading_start_min'], end_time_min=st['back_time'])
                for i, (v, st) in enumerate(zip(state.assignments, state.stats))]))
    def baseline(state, name):
        summary = _summary(state, name, cfg)
        return dict(cost=summary['total_cost'], var_worktime=summary['var_worktime'], Ak=list(state.loads), summary=summary,
                    route_to_vehicle=[list(state.assignments)], end_choice=[[0] * len(routes)])
    summary = _summary(chosen, 'Stage2_Balanced', cfg)
    return {**instance, 'run_id': run_id, 'run_seed': int(cfg['SEED']) + 10000 * run_id,
        'days_routes': [routes], 'init_locs': [0] * len(fleet),
        'baseline1': baseline(b1, 'Baseline1'), 'baseline2': baseline(b2, 'Baseline2'),
        'stage2': dict(pareto_points=[objective(s, fee) for s in front], pareto_archive=archive,
            balanced_cost=summary['total_cost'], balanced_var=summary['var_worktime'], balanced_Ak=list(chosen.loads),
            balanced_rtov=[list(chosen.assignments)], balanced_end=[[0] * len(routes)], route_stats=[list(chosen.stats)], summary=summary,
            calendar_report=dict(model='calendar_multi_trip', activation_fee_per_vehicle=fee,
                cost_formula='总成本 = 行驶费 + 每趟发车费 + 启用车辆数 × 车辆启用费（本计划一次）',
                workload_formula='负荷 = 装车 + 行驶 + 等待 + 客户服务；方差按全部可用车队计算',
                search_mode='exact_fixed_route_order' if exhaustive else 'bounded_beam',
                search_note='给定首阶段路线及发车先后顺序，枚举可行车辆分配' if exhaustive else '大规模使用限宽搜索，不承诺全局最优',
                examined_assignments=examined, validated=True, solutions=details))}
