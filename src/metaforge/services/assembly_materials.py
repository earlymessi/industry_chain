"""Order BOM demand and editable planned supply, without changing demand quantities."""
import copy
from datetime import datetime, timedelta, timezone
from decimal import Decimal

from metaforge.data_foundation.repository import bson_value, json_value
from metaforge.data_foundation.workflow import dec


def composition(f,program):
    from .order_stages import snapshots
    sites={r['_id']:r for r in f.db.df_sites.find({'dataset_id':program['dataset_id']})}
    rows=[]
    for snapshot in snapshots(f,program):
        mats={m['_id']:m for m in snapshot['materials']};produced={}
        key=snapshot['chain']['published'].get('production')
        if key:
            plan=f.workflow.revision_plan(program['dataset_id'],key)
            tasks={t['id']:t for t in plan['tasks']}
            for slot in plan['schedule']:
                task=tasks[slot['task_id']]
                if task['kind']=='production':
                    wid=task['source_ref']['business_id'];produced[wid]=max(produced.get(wid,0),slot['end_at'])
        for kind,items in [('make',snapshot['work_orders']),('buy',snapshot['purchase_orders'])]:
            for item in items:
                batch=next(b for b in snapshot['assembly_batches'] if b['_id']==item['batch_id'])
                bom=next(b for b in batch['bom_snapshot']['lines'] if b['id']==item['bom_line_id'])
                mat=mats[item['material_id']];transport=item['transport'];offer=program.get('supply_offers',{}).get(item['_id'],{})
                duration=sum(float(transport.get(k,0)) for k in ('loading_seconds','travel_seconds','unloading_seconds'))
                ready=max(transport['ready_at'].timestamp(),produced.get(item['_id'],0))
                arrival=datetime.fromtimestamp(ready+duration,timezone.utc) if kind=='buy' or item['_id'] in produced else None
                available=float(dec(offer.get('quantity',item['quantity'])))
                rows.append(dict(id=item['_id'],chain_id=item['chain_id'],product=mats[batch['product_id']]['name'],
                    part_name=mat['name'],batch_id=batch['_id'],
                    batch_name=f"第{program['chain_ids'].index(item['chain_id'])+1}批"+
                        (f" / 生产批{item['lot_index']}/{item['lot_count']}" if item.get('lot_index') else ''),
                    code=mat['code'],name=item['name'] if kind=='make' else mat['name'],kind=kind,per_unit=float(dec(bom['per_unit'])),quantity=float(dec(item['quantity'])),
                    uom=item['uom'],discrete=mat['discrete'],site_id=item['site_id'],site=sites[item['site_id']]['name'],available_quantity=available,
                    arrival_at=arrival.isoformat() if arrival else None,shortage=max(0,float(dec(item['quantity']))-available),
                    production_scheduled=item['_id'] in produced,planned=True))
    return dict(program_id=program['_id'],revision=program['revision'],plan_name=program.get('history_name') or program['name'],
        units=program['total_units'],parts=rows,suppliers=[dict(id=s['_id'],name=s['name']) for s in sites.values() if s['kind']=='supplier' and program.get('inbound_by_site',{}).get(s['_id'])],
        status='shortage' if any(r['shortage']>1e-8 for r in rows) else 'scheduled' if program.get('assembly_record_id') else 'planned')


def save_composition(f,program,parts):
    from . import order_flow as flow
    from .order_stages import snapshots,clear_downstream,project
    from metaforge.data_foundation.domain import ChainCommand
    original=composition(f,program);by_id={r['id']:r for r in original['parts']}
    if not isinstance(parts,list) or any(not isinstance(p,dict) for p in parts) or len(parts)!=len(by_id) or {p.get('id') for p in parts}!=set(by_id):raise ValueError('请完整保留订单部件需求，增删部件请在产品BOM中维护并重新生成需求')
    offers={};updates={};suppliers={s['id'] for s in original['suppliers']}
    for part in parts:
        current=by_id[part['id']]
        try:qty=Decimal(str(part['available_quantity']))
        except Exception:raise ValueError('可供数量须为非负数') from None
        if not qty.is_finite() or qty<0 or qty>Decimal('1000000'):raise ValueError('可供数量须为0至1000000的有限数值')
        if current['discrete'] and qty%1:raise ValueError('按件计量的可供数量须为整数')
        site=part.get('site_id',current['site_id'])
        if current['kind']=='make' and (site!=current['site_id'] or qty>Decimal(str(current['quantity']))):raise ValueError('自制件来源与最大供给量由生产计划确定')
        if current['kind']=='buy' and site not in suppliers:raise ValueError('请选择已登记的供应商')
        arrival=part.get('arrival_at')
        if current['kind']=='buy':
            from .order_dates import absolute_date
            arrival=absolute_date(arrival)
            updates[part['id']]=(site,arrival)
        offers[part['id']]={'quantity':str(qty),'site_id':site}
    rows=snapshots(f,program)
    cmd=flow.command(f,program['dataset_id'],rows[0]['chain']['_id'],ChainCommand)
    def mutation(session,now):
        first=None
        for snapshot in rows:
            cmd_for_chain=cmd.model_copy(update={'chain_id':snapshot['chain']['_id'],'expected_revision':snapshot['chain']['revision']})
            chain=f.workflow.require_chain(cmd_for_chain,session)
            if f.workflow.snapshot(program['dataset_id'],chain['_id'],session)['source_hash']!=snapshot['source_hash']:raise ValueError('保存期间上游计划变化，请重新加载')
            for po in snapshot['purchase_orders']:
                site,arrival=updates[po['_id']];transport=copy.deepcopy(po['transport'])
                options=program['inbound_by_site'].get(site,[])
                vehicles=[f.db.df_resources.find_one({'_id':rid},session=session) for rid in options]
                valid=[r for r in vehicles if r and dec(r['capacity'])>=dec(po['quantity'])]
                vehicle=next((r for r in valid if r['_id']==transport['vehicle_id']),None)
                if vehicle is None and valid:vehicle=valid[program['chain_ids'].index(chain['_id'])%len(valid)]
                if not vehicle:raise ValueError('该供应商缺少足够容量的入厂车辆，请先配置运输资源')
                seconds=sum(float(transport.get(k,0)) for k in ('loading_seconds','travel_seconds','unloading_seconds'))
                ready=arrival-timedelta(seconds=seconds)
                if ready<snapshot['chain']['start_at']:raise ValueError('预计到货过早，无法满足计划起点及运输用时')
                transport.update(ready_at=ready,ship_at=ready,vehicle_id=vehicle['_id'])
                f.db.df_purchase_orders.update_one({'_id':po['_id']},{'$set':bson_value(dict(site_id=site,transport=transport,updated_at=now)),'$inc':{'revision':1}},session=session)
            touched=f.workflow.touch(chain,session,now,published={k:v for k,v in chain['published'].items() if k=='production'},latest_baseline_id=None)
            if first is None:first=touched
        return first
    f._execute(cmd,'order_flow','assembly.supply_configured',mutation)
    program['supply_offers']=offers;clear_downstream(program,'production');project(f,program)
    return composition(f,program)


def check_supply(f,program):
    missing=[p for p in composition(f,program)['parts'] if p['shortage']>1e-8]
    if missing:raise ValueError('来料供给不足：'+'；'.join(f"{r['name']}缺{r['shortage']:g}{r['uom']}" for r in missing[:5]))
