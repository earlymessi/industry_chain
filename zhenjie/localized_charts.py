"""Localized display-only plots; scheduling records and historical files stay intact."""
from functools import lru_cache
from io import BytesIO
import json
import math
from pathlib import Path

from matplotlib.figure import Figure
from matplotlib.backends.backend_agg import FigureCanvasAgg
from matplotlib.font_manager import FontProperties,findfont
from matplotlib.text import Text

CALENDAR_LABELS={'Baseline1':'成本优先贪心分配','Baseline2':'负荷均衡优先贪心分配',
                 'Stage2_Balanced':'连续日历多目标帕累托折中解'}
LEGACY_LABELS={'Baseline1':'隔夜调度基线','Baseline2':'无隔夜调度基线','Stage2_Balanced':'MO-ALNS 多目标均衡解'}


def labels(calendar=True):return CALENDAR_LABELS if calendar else LEGACY_LABELS


@lru_cache(maxsize=1)
def _font():
    for family in ('Microsoft YaHei','SimHei','Noto Sans CJK SC','WenQuanYi Micro Hei'):
        try:return findfont(FontProperties(family=family),fallback_to_default=False)
        except ValueError:pass
    return findfont(FontProperties(family='DejaVu Sans'))


def _png(figure):
    for text in figure.findobj(match=Text):
        text.set_fontproperties(FontProperties(fname=_font(),size=text.get_fontsize()))
    figure.tight_layout()
    output=BytesIO();FigureCanvasAgg(figure).print_png(output)
    return output.getvalue()


def pareto_png(points,base1,base2,chosen,*,calendar=True):
    names=labels(calendar);figure=Figure(figsize=(8,6),dpi=160);ax=figure.subplots()
    points=sorted(set(tuple(p) for p in points))
    ax.plot([p[0] for p in points],[p[1] for p in points],'-o',label=f'非支配方案（{len(points)}）',alpha=.75)
    compared=[(names['Baseline1'],base1),(names['Baseline2'],base2),(names['Stage2_Balanced'],chosen)]
    groups=[]
    for name,point in compared:
        match=next((g for g in groups if all(math.isclose(a,b,rel_tol=0,abs_tol=1e-7) for a,b in zip(g[0],point))),None)
        if match:match[1].append(name)
        else:groups.append([point,[name]])
    xmid=(max(p[0] for p in points)+min(p[0] for p in points))/2
    ymid=(max(p[1] for p in points)+min(p[1] for p in points))/2
    for point,names_at_point in groups:
        label=' / '.join(names_at_point)
        ax.scatter([point[0]],[point[1]],marker='D' if names['Stage2_Balanced'] in names_at_point else 'X',s=100,label=label)
        ax.annotate(f'成本 {point[0]:,.2f}\n方差 {point[1]:,.2f}',point,
            xytext=(-9 if point[0]>xmid else 9,-12 if point[1]>ymid else 9),textcoords='offset points',
            ha='right' if point[0]>xmid else 'left',va='top' if point[1]>ymid else 'bottom',fontsize=9)
    ax.set(title='代表性运行 · 帕累托前沿' if len(points)>1 else '代表性运行 · 单一非支配解',
           xlabel='总成本（元）',ylabel='车辆负荷方差（分钟²）')
    ax.grid(alpha=.3);ax.legend(fontsize=9)
    return _png(figure)


def worktime_png(worktimes,*,calendar=True):
    figure=Figure(figsize=(10,8),dpi=160);axes=figure.subplots(3,1,sharex=True)
    for ax,key in zip(axes,('Baseline1','Baseline2','Stage2_Balanced')):
        values=worktimes[key]
        ax.bar(range(1,len(values)+1),values)
        ax.set(title=labels(calendar)[key],ylabel='负荷（分钟）')
        ax.set_xticks(range(1,len(values)+1));ax.grid(axis='y',alpha=.3)
    axes[-1].set_xlabel('车辆编号')
    return _png(figure)


def _worktimes(report):
    if report.get('vehicle_worktimes'):return report['vehicle_worktimes']
    result={}
    for key,objective in [('Baseline1',report.get('base1')),('Baseline2',report.get('base2')),('Stage2_Balanced',report.get('chosen'))]:
        if not objective:return None
        solution=next((s for s in report.get('solutions',[]) if abs(s['total_cost']-objective[0])<1e-5 and abs(s['var_worktime']-objective[1])<1e-5),None)
        if not solution:return None
        values=[0.0]*len(solution['vehicle_trips'])
        for route in solution['routes']:
            values[route['vehicle_id']-1]+=route['end_time_min']-route['loading_start_min']
        mean=sum(values)/len(values)
        if abs(sum((v-mean)**2 for v in values)/len(values)-objective[1])>1e-3:return None
        result[key]=values
    return result


@lru_cache(maxsize=24)
def _cached_chart(name,raw):
    report=json.loads(raw);calendar=report.get('model')=='calendar_multi_trip'
    if name=='representative_pareto_front.png' and report.get('points'):
        return pareto_png(report['points'],report['base1'],report['base2'],report['chosen'],calendar=calendar)
    if name=='representative_vehicle_worktime_hist.png':
        worktimes=_worktimes(report)
        if worktimes:return worktime_png(worktimes,calendar=calendar)
    return None


def chart_for_snapshot(root,name):
    if name not in {'representative_pareto_front.png','representative_vehicle_worktime_hist.png'}:return None
    path=Path(root)/'representative_pareto_front.json'
    if not path.is_file():return None
    try:return _cached_chart(name,path.read_text(encoding='utf-8'))
    except (OSError,ValueError,KeyError,TypeError,IndexError,ZeroDivisionError):return None
