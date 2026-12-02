"""Report actual objective diversity, including genuinely single-point results."""
from __future__ import annotations

import math


def unique_points(points):
    result = []
    for point in points:
        p = tuple(map(float, point[:2]))
        if not all(math.isfinite(v) for v in p):
            continue
        if not any(all(math.isclose(a, b, rel_tol=0, abs_tol=1e-7) for a, b in zip(p, q)) for q in result):
            result.append(p)
    return sorted(result)


def make_report(points, base1, base2, chosen, cfg=None):
    points = unique_points(points)
    compared = unique_points([base1, base2, chosen])
    count = len(points)
    cfg = cfg or {}
    calendar = bool(cfg.get('CALENDAR_MULTI_TRIP'))
    structural = not calendar and int(cfg.get('T', 0)) == 1 and int(cfg.get('N_DEPOTS', 0)) == 1
    message = ''
    if count == 1:
        message = '本次搜索仅得到1个非支配目标点，尚未形成多点前沿。'
        if structural:
            message += '单配送中心、单调度期且路线固定，更换同规格车辆编号不会改变成本和负荷方差。'
        elif len(compared) == 1:
            message += '三种策略的目标值相同。'
        if calendar:
            message += '当前费用和时间窗下未搜索到其他成本与负荷权衡。'
    elif calendar and count>1:
        message = '少用车降低启用成本，多车分担降低负荷差异；所有方案均检查装车、交期和返场约束。'
    return {'points': points, 'point_count': count, 'single_point': count == 1,
            'comparison_coincident': len(compared) == 1,
            'title': '代表性运行 · 单一非支配解' if count == 1 else '代表性运行 · 帕累托前沿',
            'message': message, 'base1': list(base1), 'base2': list(base2), 'chosen': list(chosen)}


def legacy_report(rows, cfg=None):
    """Old CSVs retain selected strategies only, not the full Pareto archive."""
    stage2 = [r for r in rows if r.get('scheme') == 'Stage2_Balanced']
    if not stage2:
        return None
    mean = sum(float(r['total_cost']) for r in stage2) / len(stage2)
    chosen = min(stage2, key=lambda r: abs(float(r['total_cost']) - mean))
    compared = [r for r in rows if r.get('run_id') == chosen.get('run_id')]
    points = unique_points([(r['total_cost'], r['var_worktime']) for r in compared])
    if len(points) != 1 or not {'Baseline1', 'Baseline2', 'Stage2_Balanced'} <= {r.get('scheme') for r in compared}:
        return {'point_count': None, 'title': '代表性运行 · 帕累托前沿', 'message': ''}
    message = '三种策略的成本和负荷方差相同，图中标记重合。'
    if int((cfg or {}).get('T', 0)) == 1 and int((cfg or {}).get('N_DEPOTS', 0)) == 1:
        message += '当前单配送中心、固定路线，更换车辆编号不改变目标值。'
    return {'point_count': None, 'comparison_coincident': True, 'title': '代表性运行 · 目标值重合',
            'message': message + '历史结果未保存完整前沿，重新计算后可查看实际非支配解数量。'}
