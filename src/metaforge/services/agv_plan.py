"""Read-only AGV planning. Incoming transfer occupies the receiving operation."""
from collections import defaultdict
import math


def plan_transfers(schedule, routes, fleet):
    travel = {(int(r['from_machine']), int(r['to_machine'])): float(r['travel_minutes']) / 60 for r in routes}
    jobs = defaultdict(list)
    for row in schedule:
        jobs[row.get('job_id', row.get('job_name'))].append(row)
    tasks = []
    for jid, ops in jobs.items():
        ops.sort(key=lambda r: (float(r['start']), float(r['end'])))
        for index, (previous, current) in enumerate(zip(ops, ops[1:])):
            src, dst = int(previous['machine_id']), int(current['machine_id'])
            if src == dst:
                continue
            budget = float(current.get('agv_time') or 0)
            duration = travel.get((src, dst), budget if budget > 0 else None)
            tasks.append(dict(id=f'{jid}:{index}', job_name=current.get('job_name', str(jid)),
                from_machine=src, to_machine=dst, pickup_time=max(float(previous['end']), float(current['start'])),
                delivery_deadline=float(current['start']) + budget, travel_time=duration,
                reserved_agv_time=budget, route_missing=duration is None))
    tasks.sort(key=lambda t: (t['pickup_time'], t['id']))
    state = {int(v['agv_id']): dict(location=None, free_at=0) for v in fleet}
    for task in tasks:
        candidates = []
        for agv, position in state.items():
            location = position['location']
            empty = 0 if location is None or location == task['from_machine'] else travel.get((location, task['from_machine']))
            if empty is not None:
                candidates.append((max(position['free_at'] + empty, task['pickup_time']), agv))
        if task['route_missing'] or not candidates:
            task.update(assigned_agv=None, arrival_time=None, planned_pickup=None, conflict=True,
                        reason='未配置路线时间' if task['route_missing'] else '缺少可用AGV或空驶路线')
            continue
        start, selected = min(candidates)
        finish = start + task['travel_time']
        conflict = finish > task['delivery_deadline'] + 1e-8
        task.update(assigned_agv=selected, planned_pickup=start, arrival_time=finish, conflict=conflict,
                    reason='转运超出工序预留时间，请重新排产' if conflict else '计划可衔接')
        state[selected].update(location=task['to_machine'], free_at=finish)
    return dict(tasks=tasks, fleet=[dict(agv_id=k, **v) for k, v in state.items()],
                task_count=len(tasks), conflict_count=sum(t['conflict'] for t in tasks),
                total_travel_minutes=sum((t['travel_time'] or 0) * 60 for t in tasks))
