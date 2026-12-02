"""One order flow used by the existing screens; identities and handovers are automatic."""
from __future__ import annotations
import copy
import json
import math
import threading
from datetime import datetime, timedelta, timezone
from io import BytesIO
from uuid import uuid4
from bson import ObjectId
from metaforge.data_foundation.models import DatasetCreate, MaterialCreate, SiteCreate, ResourceCreate
from metaforge.data_foundation.domain import RoutingCreate, BomCreate, OrderCreate, ChainCommand, SupplyUpdate, DeliveryConfigure, SolveCommand, PublishCommand
from metaforge.data_foundation.repository import bson_value, json_value
from metaforge.data_foundation.workflow import digest, uid, dec
from metaforge.data_foundation.artifacts import ArtifactStore, compact_validation
from metaforge.services.order_dates import absolute_date, delivery_window

LOCK = threading.RLock()
ZONE = timezone(timedelta(hours=8))


def service():
    from metaforge.data_foundation.runtime import configured
    return configured()


def enabled(f=None):
    f = f or service()
    return bool(f and f.db.order_flow_settings.find_one({'_id':'active'}))


def request(dataset, **values):
    return dict(request_id=uuid4().hex, reason='订单自动下发与工序衔接', dataset_id=dataset, **values)


def masters(f, origin, product_ids=None, production_recommendations_only=False, definitions=None):
    """按冰箱成品目录生成多型号 BOM；自制件/外协件共用产线与九工序组装。"""
    from metaforge.services.fridge_catalog import FRIDGE_MODELS
    from metaforge.services.product_bom import freeze
    needed=[str(p) for p in (product_ids or FRIDGE_MODELS.keys())]
    definitions=copy.deepcopy(definitions or freeze(f,needed))
    def require_model(pid):return definitions[str(pid)]
    ds='sim_orders_'+uuid4().hex
    f.create_dataset(DatasetCreate(**request(ds,mode='simulation',name='共用订单计划')),'order_flow')
    sites={};positions={'assembly':(121.12,30.75),'factory_a':(121.08,30.72),'factory_b':(121.18,30.78),'customer_101':(121.47,31.23),'customer_102':(120.59,31.30)}
    for code,name,kind in [('assembly','嘉兴冰箱总装厂','assembly'),('factory_a','钣金部件工厂','factory'),('factory_b','门体部件工厂','factory'),('supplier','外协供给中心','supplier'),('customer_101','上海经销商','customer'),('customer_102','苏州经销商','customer')]:
        lon,lat=positions.get(code,(121.10,30.70))
        sites[code]=f.create_master('sites',SiteCreate(**request(ds,code=code,name=name,kind=kind,lon=lon,lat=lat)),'order_flow')['_id']
    all_parts=[part for value in definitions.values() for part in value['lines']]
    part_defs={part['code']:part for part in all_parts};parts=[(p['code'],p['name'],p['assembly_operation'],p['kind']) for p in part_defs.values()]
    mats={};raw_defs={r['code']:r for p in all_parts for r in p['raw_materials']}
    for part in part_defs.values():
        mats[part['code']]=f.create_master('materials',MaterialCreate(**request(ds,code=part['code'],name=part['name'],kind='part',spec='产品部件',uom=part['uom'],discrete=part['discrete'])),'order_flow')['_id']
    for raw in raw_defs.values():
        mats[raw['code']]=f.create_master('materials',MaterialCreate(**request(ds,code=raw['code'],name=raw['name'],kind='raw',spec='生产原料',uom=raw['uom'],discrete=False)),'order_flow')['_id']
    product_codes={}
    for pid in needed:
        model=require_model(pid);code=model['code'];product_codes[pid]=code
        mats[code]=f.create_master('materials',MaterialCreate(**request(ds,code=code,name=model['name'],kind='finished',spec=model.get('spec') or code,uom='台',discrete=True)),'order_flow')['_id']
    supplier_sites={};supplier_for_part={};factory_sites={};part_factory={}
    site_names={'钣金部件工厂':'factory_a','门体部件工厂':'factory_b'}
    for part in all_parts:
        name=part['site'];kind=part['kind'];registry=factory_sites if kind=='make' else supplier_sites
        if name not in registry:
            key=site_names.get(name) if kind=='make' else None
            if not key:
                key=('factory_extra_' if kind=='make' else 'supplier_')+str(len(registry)+1)
                sites[key]=f.create_master('sites',SiteCreate(**request(ds,code=key,name=name,kind='factory' if kind=='make' else 'supplier',lon=121.10,lat=30.70)),'order_flow')['_id']
            registry[name]=key
        if kind=='make':part_factory[part['code']]=registry[name]
        else:supplier_for_part[(part['code'],name)]=registry[name]
    resources={}
    def resource(code,name,kind,site,caps=(),capacity='1',uom='件'):
        resources[code]=f.create_master('resources',ResourceCreate(**request(ds,code=code,name=name,kind=kind,site_id=sites[site],
            physical_identity=code,capabilities=list(caps),capacity=capacity,capacity_uom=uom,working_windows=[(origin,origin+timedelta(days=28))])), 'order_flow')['_id']
        if kind=='machine' and not production_recommendations_only:
            f.db.machines_layout.update_one({'id':int(code.split('_')[-1])},{'$set':{'name':name}},upsert=True)
        return resources[code]
    # One physical pool per factory: operations and production lots compete for it.
    from . import production_defaults
    routings={};machine_seq=0;production_resources=[];pool={};pool_layout={}
    for site in sorted(set(part_factory.values())):
        capabilities={}
        for part,part_site in part_factory.items():
            if part_site!=site:continue
            for index,families in enumerate(production_defaults.eligible(part)):
                for family in families:capabilities.setdefault(family,set()).add(part+'_'+str(index))
        site_name=f.db.df_sites.find_one({'_id':sites[site]})['name']
        for family,name,power in production_defaults.MACHINES:
            if family not in capabilities:continue
            key=site,family
            pool[key]=resource('machine_'+str(machine_seq),site_name+'·'+name,'machine',site,sorted(capabilities[family]))
            pool_layout[key]=production_defaults.machine(machine_seq,site_name+'·'+name,power)
            production_resources.append(pool_layout[key]);machine_seq+=1
    for part,site in part_factory.items():
        ops=[]
        recommended=production_defaults.recipe(part)
        previous=[];agv_seconds={}
        for index,(name,minutes,setup,power) in enumerate(recommended):
            op=part+'_'+str(index)
            families=production_defaults.eligible(part)[index]
            rids=[pool[site,family] for family in families]
            current=[pool_layout[site,family] for family in families]
            transfer=max((production_defaults.travel(a,b) for a in previous for b in current),default=0)
            agv_seconds[op]=transfer*60
            ops.append(dict(id=op,name=name,predecessors=[] if not index else [part+'_'+str(index-1)],resources=rids,seconds=minutes*60,setup_seconds=(setup+transfer)*60,duration_mode='per_unit'))
            previous=current
        routings[part]=f.workflow.create_routing(RoutingCreate(**request(ds,code=part,name=part_defs[part]['name']+'加工工艺',
            material_id=mats[part],site_id=sites[site],stage='production',operations=ops)), 'order_flow')['_id']
        saved=f.db.df_routings.find_one({'_id':routings[part]})['operations']
        for op in saved:op['agv_seconds']=agv_seconds[op['id']]
        f.db.df_routings.update_one({'_id':routings[part]},{'$set':{'operations':saved,'recommendation_version':production_defaults.VERSION,'production_lot_size':production_defaults.LOT_SIZE}})
        if part_defs[part]['raw_materials']:
            f.db.df_routings.update_one({'_id':routings[part]},{'$set':{'raw_materials':[dict(material_id=mats[r['code']],code=r['code'],name=r['name'],uom=r['uom'],per_unit=r['per_unit']) for r in part_defs[part]['raw_materials']]}})
    from metaforge.operations.sources import assembly_definitions
    # 工位只建一次；每个成品型号各自一条组装工艺（material_id 必须与 BOM 成品一致）
    asm_ops=[]
    for asm_pid,definition in assembly_definitions().items():
        op='asm_'+str(asm_pid)
        rids=[resource('station_'+str(n),definition.name+'工位'+str(n),'station','assembly',[op]) for n in definition.workstation_ids]
        asm_ops.append(dict(id=op,name=definition.name,native_process_id=asm_pid,predecessors=['asm_'+str(n) for n in definition.predecessors],
                            resources=rids,seconds=definition.standard_time*60,duration_mode='per_unit'))
    assembly_routings={}
    for pid in needed:
        model=require_model(pid);code=model['code']
        assembly_routings[pid]=f.workflow.create_routing(RoutingCreate(**request(
            ds,code=f'fridge_assembly_{code}',name=f"{model['name']}九工序组装",material_id=mats[code],
            site_id=sites['assembly'],stage='assembly',operations=asm_ops)), 'order_flow')['_id']
    # 多链合并时入厂车会留在总装；每产地准备多辆车，按链分配避免瞬移校验失败
    inbound_copies=max(8,len(needed)*2)
    inbound_by_site={}
    for site in set([*factory_sites.values(),*supplier_sites.values()]):
        site_name=next(s['name'] for s in f.db.df_sites.find({'_id':sites[site]}))
        ids=[]
        for copy_i in range(inbound_copies):
            code=f'inbound_{site}_{copy_i}'
            ids.append(resource(code,f'入厂运输车·{site_name}#{copy_i+1}','vehicle',site,capacity='1000'))
        inbound_by_site[sites[site]]=ids
    fleet = list(f.db.legacy_supply_vehicleinf.find().sort('vehicle_id', 1))
    configured_fleet = bool(fleet)
    if not fleet:
        fleet = [{'vehicle_id': 1, 'capacity': 20}, {'vehicle_id': 2, 'capacity': 20}]
    delivery_codes = []; vehicle_codes_by_id = {}
    for index, row in enumerate(fleet, 1):
        vid = str(row.get('vehicle_id') or index)
        cap = float(row.get('capacity') or 20)
        name = str(row.get('vehicle_name') or row.get('name') or f'成品配送车{vid}')
        code = f'delivery_{index}'
        resource(code, name, 'vehicle', 'assembly', capacity=str(cap), uom='托盘' if configured_fleet else '台')
        delivery_codes.append(code)
        vehicle_codes_by_id[vid] = code
    boms = {}
    for pid in needed:
        model = require_model(pid)
        code = model['code']
        lines=[]
        for part_def in model['lines']:
            part_code=part_def['code'];kind=part_def['kind'];asm_pid=part_def['assembly_operation'];qty=part_def['per_unit']
            site=part_factory[part_code] if kind=='make' else supplier_for_part[(part_code,part_def['site'])]
            lines.append(dict(id=f'{part_code}_{pid}',material_id=mats[part_code],per_unit=qty,uom=part_def['uom'],consume_operation_id='asm_'+str(asm_pid),sources=[dict(
                kind=kind,site_id=sites[site],per_unit=qty,routing_id=routings.get(part_code),transport_template=dict(vehicle_id=inbound_by_site[sites[site]][0],
                ready_offset_seconds=0,travel_seconds=900,loading_seconds=300,unloading_seconds=300,load_units_per_uom='1'))]))
        boms[pid]=f.workflow.create_bom(BomCreate(**request(ds,code=code,name=model['name']+'物料清单',product_id=mats[code],
            assembly_site_id=sites['assembly'],assembly_routing_id=assembly_routings[pid],lines=lines)), 'order_flow')['_id']
    return dict(production_resource_defaults=production_resources,production_recipe_version=production_defaults.VERSION,product_bom_snapshots=definitions,dataset_id=ds,sites=sites,materials=mats,resources=resources,bom_id=boms[needed[0]],boms=boms,
                product_codes=product_codes,assembly_routings=assembly_routings,delivery_vehicle_codes=delivery_codes,
                inbound_by_site=inbound_by_site, vehicle_codes_by_id=vehicle_codes_by_id,
                delivery_load_uom='托盘' if configured_fleet else '台')


def _bound_meta(settings):
    hid=settings.get('bound_history_id')
    name=settings.get('bound_history_name')
    if hid and not name:
        try:
            from metaforge.services import supply_history
            row=supply_history.collection().find_one({'_id':hid})
            if row:
                name=supply_history.metadata(row).get('name')
        except Exception:
            name=None
    if hid and name:
        return {'bound_history_id':str(hid),'bound_history_name':str(name)}
    return {'bound_history_id':None,'bound_history_name':None}


def current(f=None):
    f=f or service()
    if not f:return None
    settings=f.db.order_flow_settings.find_one({'_id':'active'})
    if not settings:return None
    bound=_bound_meta(settings)
    program=f.db.order_flow_programs.find_one({'_id':settings.get('program_id')})
    if program:
        row=json_value(program)
        row.update(bound)
        return row
    return {'enabled':True,'status':'waiting','name':'等待供应链订单调度','orders':[],**bound}


def bind_history(history_id, f=None):
    """数据中心绑定订单计划：顶栏仅展示该计划名称。"""
    f=f or service()
    if not f:raise ValueError('订单计划服务不可用')
    from metaforge.services import supply_history
    meta=supply_history.detail(str(history_id))
    name=meta.get('name') or ('订单计划 '+str(history_id)[:8])
    patch={'bound_history_id':str(history_id),'bound_history_name':name,'enabled':True}
    program=(f.db.order_flow_programs.find_one({'selection.history_id':str(history_id),'status':'ready'})
             or f.db.order_flow_programs.find_one({'history_id':str(history_id),'status':'ready'}))
    if not program:raise ValueError('该历史尚无可关联的订单需求，请重新计算订单计划')
    patch['program_id']=program['_id']
    f.db.order_flow_settings.update_one({'_id':'active'},{'$set':patch},upsert=True)
    return current(f)


def unbind_history(f=None):
    """解除数据中心订单计划绑定；各顶栏不再显示。"""
    f=f or service()
    if not f:raise ValueError('订单计划服务不可用')
    f.db.order_flow_settings.update_one({'_id':'active'},{'$unset':{'bound_history_id':'','bound_history_name':''}},upsert=True)
    return current(f)


def command(f, dataset, chain, cls, **values):
    row=f.workflow.get('chains',dataset,chain)
    return cls(**request(dataset,chain_id=chain,expected_revision=row['revision'],**values))


def _calculate(f, dataset, chain, module):
    result=f.workflow.calculate(command(f,dataset,chain,SolveCommand,module=module,algorithm='ts' if module=='production' else 'original'), 'order_flow')
    f.workflow.publish(command(f,dataset,chain,PublishCommand,revision_id=result['revision_id']), 'order_flow')
    return f.workflow.revision_plan(dataset,result['revision_id'])


def from_supply(order_ids, origin, batches, selection=None, f=None, cancel_check=None, progress_callback=None, source_inputs=None, auto_schedule=False):
    """Apply the optimizer's own batch time ranges; never ask users to pair files."""
    f=f or service()
    if not enabled(f):return None
    if origin.tzinfo is None:origin=origin.replace(tzinfo=ZONE)
    origin=origin.astimezone(timezone.utc).replace(microsecond=0)
    batches=copy.deepcopy(batches)
    assigned=[str(oid) for batch in batches for oid in batch['order_ids']]
    if not batches or sorted(assigned)!=sorted(map(str,order_ids)) or len(set(assigned))!=len(assigned):
        raise ValueError('供应链优化未完整且唯一地分配选中订单，请重新计算')
    with LOCK:
        orders=list(f.db.legacy_supply_orderinfo.find({'order_id':{'$in':list(order_ids)}}))
        by_id={str(o['order_id']):o for o in orders}
        if set(map(str,order_ids))!=set(by_id):raise ValueError('订单已变化，请刷新订单后重新调度')
        for order in orders:
            delivery_window(order['order_time_start'], order['order_time_end'])
        items=list(f.db.legacy_supply_order_items.find({'order_id':{'$in':list(order_ids)}}))
        from metaforge.services.fridge_catalog import require_model, validate_order_items
        from metaforge.services.product_bom import freeze
        definitions=freeze(f,sorted({str(i['product_id']) for i in items}))
        if (source_inputs or {}).get('product_boms') and digest(definitions)!=digest(source_inputs['product_boms']):
            raise ValueError('计算期间产品BOM已变化，订单结果已保存，请重新计算后生成需求')
        if source_inputs:
            from metaforge.services.supply_validation import assert_snapshot_current
            assert_snapshot_current(source_inputs,orders,items,list(f.db.legacy_supply_productinf.find()),list(f.db.legacy_supply_vehicleinf.find()))
        product_ids=sorted({str(i['product_id']) for i in items})
        from .production_defaults import VERSION
        identity=digest(dict(production_recipe_version=VERSION,order_ids=order_ids,origin=origin,batches=batches,orders=orders,items=items,selection=selection,
            source_parameters=(source_inputs or {}).get('parameters'),product_boms=definitions,workflow_mode='automatic' if auto_schedule else 'manual_stages'))
        old=f.db.order_flow_programs.find_one({'input_hash':identity,'status':'ready'})
        if old:
            settings_patch={'program_id':old['_id']}
            hid=(selection or {}).get('history_id') or old.get('history_id')
            if hid:
                settings_patch['bound_history_id']=str(hid)
                name=old.get('history_name')
                if not name:
                    try:
                        from metaforge.services import supply_history
                        row=supply_history.collection().find_one({'_id':str(hid)})
                        if row:name=supply_history.metadata(row).get('name')
                    except Exception:
                        name=None
                if name:settings_patch['bound_history_name']=name
            f.db.order_flow_settings.update_one({'_id':'active'},{'$set':settings_patch})
            return json_value(old)
        context=masters(f,origin,product_ids=product_ids,production_recommendations_only=not auto_schedule,definitions=definitions);ds=context['dataset_id'];program_id=uid('orders')
        model_names='、'.join(definitions[pid]['name'] for pid in product_ids)
        program=dict(_id=program_id,name=f'订单计划 {datetime.now(ZONE):%Y%m%d %H%M%S}',product_summary=model_names,input_hash=identity,origin_at=origin,status='calculating',revision=1,
            workflow_mode='automatic' if auto_schedule else 'manual_stages',
            supply_parameters=copy.deepcopy((source_inputs or {}).get('parameters',{})),
            **context,chain_ids=[],production_plan_ids=[],orders=[dict(order_id=str(o['order_id']),customer_id=str(o['customer_id'])) for o in orders],
            global_batches=batches,selection=selection or {},created_at=datetime.now(timezone.utc))
        f.db.order_flow_programs.insert_one(bson_value(program))
        try:
            seen=[]
            # 各链独立排程共享独占机台/工位/车辆；后链开工不早于前链组装完工，发运不早于前链运力释放
            factory_free_at=origin
            vehicle_free_at={}
            for batch in batches:
                if callable(cancel_check) and cancel_check():
                    raise InterruptedError('求解已取消')
                if callable(progress_callback):
                    progress_callback(len(program['chain_ids'])+1,len(batches))
                ids=list(map(str,batch['order_ids']));seen+=ids
                lines=[]
                for oid in ids:
                    order=by_id[oid]
                    order_items=[i for i in items if str(i['order_id'])==oid]
                    if not order_items:raise ValueError(f'订单 {oid} 缺少明细')
                    customer='customer_'+str(order['customer_id'])
                    if customer not in context['sites']:
                        c=f.db.legacy_supply_customerinfo.find_one({'customer_id':order['customer_id']})
                        if not c:raise ValueError('订单客户不存在')
                        context['sites'][customer]=f.create_master('sites',SiteCreate(**request(ds,code=customer,name=c['customer_name'],kind='customer',
                            lon=float(c.get('address_X',c.get('longitude'))),lat=float(c.get('address_Y',c.get('latitude'))))),'order_flow')['_id']
                    for it in order_items:
                        pid=str(it['product_id']);model=definitions[pid];code=model['code']
                        bom_id=(context.get('boms') or {}).get(pid) or context['bom_id']
                        lines.append(dict(product_id=context['materials'][code],quantity=str(it['quantity']),uom='台',bom_id=bom_id,
                            destination_site_id=context['sites'][customer],window_start=absolute_date(order['order_time_start']),window_end=absolute_date(order['order_time_end']),
                            due_at=absolute_date(order['order_time_end']),legacy_item_id=str(it['_id']),legacy_mapping_confirmed=True,service_seconds=300))
                chain=f.workflow.create_order(OrderCreate(**request(ds,code='ORD-'+uuid4().hex[:12],name='订单'+ '/'.join(ids),start_at=origin,days=28,lines=lines)), 'order_flow')['_id']
                program['chain_ids'].append(chain)
                f.workflow.expand(command(f,ds,chain,ChainCommand), 'order_flow')
                release=max(origin+timedelta(hours=float(batch['production_start_h'])), factory_free_at)
                chain_index=len(program['chain_ids'])-1
                inbound_by_site=context.get('inbound_by_site') or {}
                snapshot=f.workflow.snapshot(ds,chain)
                for supply in snapshot['work_orders']+snapshot['purchase_orders']:
                    transport=supply['transport']
                    options=inbound_by_site.get(supply['site_id']) or [transport['vehicle_id']]
                    vehicle_id=options[chain_index % len(options)]
                    f.workflow.update_supply(command(f,ds,chain,SupplyUpdate,supply_id=supply['_id'],ready_at=release,
                        ship_at=release,vehicle_id=vehicle_id,travel_seconds=900,loading_seconds=300,unloading_seconds=300,
                        load_units=str(supply['quantity'])), 'order_flow')
                asm_end_dt=release
                if auto_schedule:
                    for module in (('production','assembly') if snapshot['work_orders'] else ('assembly',)):_calculate(f,ds,chain,module)
                    # Dispatch waits for actual assembly completion within the
                    # optimizer's original time budget and customer commitments.
                    asm_plan=f.workflow.revision_plan(ds,f.workflow.get('chains',ds,chain)['published']['assembly'])
                    asm_tasks={t['id'] for t in asm_plan['tasks'] if t['kind']=='assembly'}
                    asm_end=max(s['end_at'] for s in asm_plan['schedule'] if s['task_id'] in asm_tasks)
                    asm_end_dt=datetime.fromtimestamp(asm_end,timezone.utc)
                codes=context.get('delivery_vehicle_codes') or [k for k in context['resources'] if k.startswith('delivery_')]
                if batch.get('vehicle_id') is not None:
                    code=context['vehicle_codes_by_id'].get(str(batch['vehicle_id']))
                    if not code:raise ValueError('优化结果使用的车辆已不存在，请重新计算')
                    codes=[code]
                vehicle_ids=[context['resources'][code] for code in codes]
                fleet_ready=min((vehicle_free_at.get(vid,origin) for vid in vehicle_ids),default=origin)
                dispatch_at=max(origin+timedelta(hours=float(batch['dispatch_start_h'])),asm_end_dt,fleet_ready)
                return_at=origin+timedelta(hours=float(batch['return_end_h']))
                # Keep upstream budgets and customer promises immutable. A
                # downstream conflict is reported, never hidden by extending dates.
                if auto_schedule:enforce_window(f,program,chain)
                product_specs={str(p['product_id']):p for p in f.db.legacy_supply_productinf.find()}
                pallet_by_material={context['materials'][definitions[pid]['code']]:float(product_specs.get(pid,{}).get('pallet',1)) for pid in product_ids}
                for demand in f.db.df_delivery_demands.find({'dataset_id':ds,'chain_id':chain}):
                    factor=pallet_by_material[demand['material_id']] if context['delivery_load_uom']=='托盘' else 1
                    f.db.df_delivery_demands.update_one({'_id':demand['_id']},{'$set':{'load_units_per_uom':factor,'load_uom':context['delivery_load_uom']}})
                roads={}
                sites={s['_id']:s for s in f.db.df_sites.find({'dataset_id':ds})}
                nodes=list({context['sites']['assembly'],*(l['destination_site_id'] for l in lines)})
                for a in nodes:
                    for b in nodes:
                        if a==b:continue
                        roads[a+'|'+b]=road_seconds(sites[a],sites[b])
                if source_inputs:
                    # KDCEA and delivery must use the same travel-time matrix.
                    # Its snapshot is in minutes; execution scheduling is seconds.
                    params=source_inputs['parameters']
                    customer_ids=list(map(str,params['travel_customer_ids']))
                    matrix=params['travel_minutes']
                    depot=context['sites']['assembly']
                    customer_for_site={context['sites']['customer_'+str(o['customer_id'])]:str(o['customer_id']) for o in orders if 'customer_'+str(o['customer_id']) in context['sites']}
                    for a in nodes:
                        for b in nodes:
                            if a==b:continue
                            if a==depot or b==depot:
                                customer=customer_for_site[b if a==depot else a]
                                j=customer_ids.index(customer)
                                triple=matrix[0][j*3:j*3+3]
                            else:
                                i=customer_ids.index(customer_for_site[a]);j=customer_ids.index(customer_for_site[b])
                                triple=matrix[i+1][j*3:j*3+3]
                            roads[a+'|'+b]=(float(triple[0])+2*float(triple[1])+float(triple[2]))/4*60
                f.workflow.configure_delivery(command(f,ds,chain,DeliveryConfigure,warehouse_site_id=context['sites']['assembly'],
                    vehicle_ids=vehicle_ids,loading_seconds=600,travel_seconds=roads,
                    dispatch_not_before=dispatch_at,return_not_after=return_at),'order_flow')
                if auto_schedule:
                    _calculate(f,ds,chain,'delivery')
                    factory_free_at=asm_end_dt
                    del_plan=f.workflow.revision_plan(ds,f.workflow.get('chains',ds,chain)['published']['delivery'])
                    for slot in del_plan['schedule']:
                        if slot['resource_id'] in vehicle_ids:
                            vid=slot['resource_id']
                            vehicle_free_at[vid]=max(vehicle_free_at.get(vid,origin),datetime.fromtimestamp(slot['end_at'],timezone.utc))
                    if auto_schedule:enforce_window(f,program,chain)
            expected=sorted(map(str,order_ids)); got=sorted(map(str,seen))
            if got!=expected:
                missing=[oid for oid in expected if oid not in got]
                extra=[oid for oid in got if oid not in expected]
                raise ValueError(f'供应链优化未完整分配选中订单：缺失{missing or "无"}，多余{extra or "无"}，批次订单={got}')
            history_id=(selection or {}).get('history_id')
            history_name=None
            if history_id:
                try:
                    from metaforge.services import supply_history
                    row=supply_history.collection().find_one({'_id':str(history_id)})
                    if row:
                        history_name=supply_history.metadata(row).get('name')
                except Exception:
                    history_name=None
                program['history_id']=str(history_id)
                if history_name:
                    program['history_name']=history_name
            program.update(status='ready',total_units=sum(int(i['quantity']) for i in items),**context)
            rebuild(f,program)
            settings_patch={'program_id':program_id}
            if history_id:
                settings_patch['bound_history_id']=str(history_id)
                if history_name:
                    settings_patch['bound_history_name']=history_name
            f.db.order_flow_settings.update_one({'_id':'active'},{'$set':settings_patch})
            return json_value(program)
        except InterruptedError:
            f.db.order_flow_programs.update_one({'_id':program_id},{'$set':{'status':'cancelled','message':'用户取消求解'}})
            raise
        except Exception as exc:
            f.db.order_flow_programs.update_one({'_id':program_id},{'$set':{'status':'error','message':str(exc)}})
            raise


def road_seconds(a,b):
    lat1,lat2=map(math.radians,(a['lat'],b['lat']));dlat=lat2-lat1;dlon=math.radians(b['lon']-a['lon'])
    km=6371*2*math.asin(math.sqrt(math.sin(dlat/2)**2+math.cos(lat1)*math.cos(lat2)*math.sin(dlon/2)**2))
    return max(60,round(km*1.2/60*3600))


def enforce_window(f,program,chain):
    ds=program['dataset_id'];index=program['chain_ids'].index(chain);window=program['global_batches'][index]
    row=f.workflow.get('chains',ds,chain);plan=f.workflow.revision_plan(ds,row['published']['assembly'])
    assembly_tasks={t['id'] for t in plan['tasks'] if t['kind']=='assembly'}
    end=max(s['end_at'] for s in plan['schedule'] if s['task_id'] in assembly_tasks)
    deadline=program['origin_at'].timestamp()+float(window['production_end_h'])*3600
    if end>deadline+.01:raise ValueError('生产与组装无法在供应链分配的生产时段内完成，请增加产能或延长订单时间')


def label_plan(plan):
    """Keep stable IDs internal and expose recognizable product names in execution."""
    units={}
    for task in plan['tasks']:
        if task['kind']=='assembly':
            unit=task.get('source_ref',{}).get('unit_id')
            if unit not in units:units[unit]=len(units)+1
            task['name']='冰箱'+str(units[unit])+' · '+task['name'].split(' · ')[-1]
    for order in plan['orders']:
        if order['id'] in {t['order_id'] for t in plan['tasks'] if t['kind']=='assembly'}:
            order['name']='冰箱组装批次'
    return plan


def rebuild(f,program):
    """Project one authoritative result into the existing three data centers."""
    from metaforge.services import order_stages
    if order_stages.manual(program):return order_stages.project(f,program)
    ds=program['dataset_id'];origin=program['origin_at'].timestamp();plans=[];snapshots=[]
    for chain in program['chain_ids']:
        row=f.workflow.get('chains',ds,chain);plans.append(f.workflow.revision_plan(ds,row['published']['delivery']));snapshots.append(f.workflow.snapshot(ds,chain))
    production_deadlines={t['id']:origin+float(window['production_end_h'])*3600 for p,window in zip(plans,program['global_batches']) for t in p['tasks'] if t['kind'] in {'production','assembly'}}
    plan=copy.deepcopy(plans[0])
    for field in ('tasks','orders','schedule','supplies','route_groups','routes','stock'):plan[field]=[v for p in plans for v in p.get(field,[])]
    from .order_stages import merged_stock
    plan['stock']=merged_stock(plans)
    for order in plan['orders']:
        if order.get('fulfillment_stage')=='production':order['role']='component'
    plan['resources']=list({r['id']:r for p in plans for r in p['resources']}.values())
    plan['travel_seconds']={k:v for p in plans for k,v in p.get('travel_seconds',{}).items()}
    upstream_ids={t['id'] for t in plan['tasks'] if t['kind'] not in {'loading','delivery','return'}}
    upstream_hash=digest(sorted([s for s in plan['schedule'] if s['task_id'] in upstream_ids],key=lambda s:s['task_id']))
    if program.get('delivery_override') and program.get('native_upstream_hash')==upstream_hash:
        plan=json.loads(ArtifactStore(f.artifact_root).verify(program['delivery_override']).read_text(encoding='utf-8'))
    plan.update(id=program['_id'],chain_id=program['chain_ids'][0],shared_program_id=program['_id'],shared_revision=program['revision'],name=program['name'])
    for task in plan['tasks']:
        if task['id'] in production_deadlines:task['latest_end_at']=production_deadlines[task['id']]
    label_plan(plan)
    # Keep idle time in the source calendar; execution automatically starts at its first operation.
    from metaforge.operations.models import new_state
    from metaforge.operations.validator import validate
    candidate={'schedule':plan['schedule'],'routes':plan['routes']}
    report=validate(new_state(plan,origin),candidate,origin)
    if not report['passed']:raise ValueError('订单安排存在资源或时序冲突：'+str(report['violations'][:1]))
    # This immutable combined baseline uses the same execution owner and ledger as all other runs.
    snapshot=copy.deepcopy(snapshots[0])
    for field in ('work_orders','purchase_orders','assembly_batches','delivery_demands','flow_links'):snapshot[field]=[v for s in snapshots for v in s[field]]
    revision=uid('pr');baseline=uid('bl')
    last=f.db.df_plan_revisions.find_one({'dataset_id':ds,'plan_id':program['_id']},sort=[('revision_no',-1)])
    revision_no=max(program['revision'],(last or {}).get('revision_no',0)+1)
    artifact=ArtifactStore(f.artifact_root).put(BytesIO(json.dumps(plan,ensure_ascii=False).encode()))
    f.db.df_plan_revisions.insert_one(dict(_id=revision,dataset_id=ds,chain_id=program['chain_ids'][0],status='published',module='delivery',
        plan_id=program['_id'],revision_no=revision_no,output_hash=digest(plan),artifact=artifact,created_at=datetime.now(timezone.utc)))
    f.db.df_baselines.insert_one(bson_value(dict(_id=baseline,dataset_id=ds,chain_id=program['chain_ids'][0],name=program['name'],
        source_hash=program['input_hash'],published={'delivery':revision},snapshot=snapshot,validation=compact_validation(ArtifactStore(f.artifact_root),report),mode='simulation')))
    program['baseline_id']=baseline;program['plan_revision_id']=revision;program['task_count']=len(plan['tasks'])
    program['production_plan_ids']=[]
    for chain,snap,p in zip(program['chain_ids'],snapshots,plans):
        native=production_document(f,program,chain,snap,p)
        program['production_plan_ids'].append(str(native['_id']))
    for module in ('assembly','delivery'):
        program[module+'_record_id']=archive_stage(f,program,plan,module,snapshot)
    project_delivery_orders(f,program,snapshot,plan)
    f.db.order_flow_programs.replace_one({'_id':program['_id']},bson_value(program))


def production_document(f,program,chain,snapshot,plan):
    resources={r['_id']:r for r in snapshot['resources']};slots={r['task_id']:r for r in plan['schedule']};origin=program['origin_at'].timestamp()+program['global_batches'][program['chain_ids'].index(chain)]['production_start_h']*3600
    jobs=[];gantt=[]
    for ji,work in enumerate(snapshot['work_orders']):
        ops=work['routing_snapshot']['operations'];tasks=[]
        for oi,op in enumerate(ops):
            slot=slots[work['_id']+':'+op['id']];rid=slot['resource_id'];machine=int(resources[rid]['code'].split('_')[-1])
            tasks.append(dict(operation_id=op['id'],name=op['name'],machine_id=machine,machine_options=[machine],duration=(slot['end_at']-slot['start_at'])/3600,
                              unit_time=op['seconds']/3600,setup_time=op['setup_seconds']/3600,quantity=int(dec(work['quantity']))))
            gantt.append(dict(job_id=ji,job_name=work['name'],operation_id=oi,operation_name=op['name'],machine_id=machine,
                start=(slot['start_at']-origin)/3600,end=(slot['end_at']-origin)/3600))
        release=(work['transport']['ready_at'].timestamp()-origin)/3600
        jobs.append(dict(job_id=work['_id'],work_order_id=work['_id'],name=work['name'],quantity=int(dec(work['quantity'])),priority=10,
            material_arrival=release,due_date=float(program['global_batches'][program['chain_ids'].index(chain)]['production_end_h'])-float(program['global_batches'][program['chain_ids'].index(chain)]['production_start_h']),tasks=tasks))
    result=dict(id='ts',solver_id='ts',name='TS订单排程',algorithm='TS',gantt_data=gantt,makespan=max(r['end'] for r in gantt),best_score=max(r['end'] for r in gantt),
                metrics={'makespan':max(r['end'] for r in gantt)})
    old=f.db.work_orders.find_one({'shared_chain_id':chain})
    doc=dict(_id=old['_id'] if old else ObjectId(),plan_name=snapshot['chain']['name']+' · 部件生产',jobs=jobs,status='done',created_at=datetime.now(timezone.utc),
        schedule_results={'ts':result},schedule_result=result,recommended_solver='ts',time_unit='hours',shared_dataset_id=program['dataset_id'],
        shared_chain_id=chain,shared_program_id=program['_id'],shared_origin_at=datetime.fromtimestamp(origin,timezone.utc),shared_window=program['global_batches'][program['chain_ids'].index(chain)])
    if chain in program.get('native_results',{}):
        native=program['native_results'][chain]
        source_jobs={j.get('work_order_id') or j.get('job_id'):j for j in native.get('jobs',[])}
        for job in jobs:
            source=source_jobs.get(job['work_order_id'],{})
            by_name={t['name']:t for t in source.get('tasks',[])}
            for task in job['tasks']:
                saved=by_name.get(task['name'],{})
                for field in ('setup_time','unit_time','quantity','agv_time','agv_time_source'):
                    if field in saved:task[field]=saved[field]
        for row in gantt:row['agv_time']=jobs[row['job_id']]['tasks'][row['operation_id']].get('agv_time',0)
        from metaforge.services.persist_store import _pick_best_schedule
        solver,best=_pick_best_schedule(native['schedule_results'])
        projected={**result,'id':solver,'solver_id':solver,'name':best.get('name',str(solver)),'algorithm':best.get('algorithm',str(solver))}
        doc.update(schedule_results={solver:projected},schedule_result=projected,recommended_solver=solver)
    f.db.work_orders.replace_one({'_id':doc['_id']},doc,upsert=True)
    return doc


def archive_stage(f,program,plan,module,snapshot):
    from metaforge.operations.history import save_record
    kinds={'assembly':{'assembly'},'delivery':{'loading','delivery','return'}}[module]
    tasks={t['id']:t for t in plan['tasks']};resources={r['id']:r for r in plan['resources']};origin=plan['start_at']
    slots=[s for s in plan['schedule'] if tasks[s['task_id']]['kind'] in kinds]
    timeline=[dict(id=s['task_id'],name=tasks[s['task_id']]['name'],resource=resources[s['resource_id']]['name'],
        start=(s['start_at']-origin)/60,end=(s['end_at']-origin)/60) for s in slots]
    units=sum(int(dec(b['quantity'])) for b in snapshot['assembly_batches'])
    payload=dict(timeline=timeline,units=units,time_unit='minutes',origin_at=origin,shared_program_id=program['_id'],plan=plan,native_history_id=program.get('native_delivery_history_id') if module=='delivery' and program.get('delivery_override') else None)
    if module=='assembly':
        consume_names={line['material_id']:next(op['name'] for op in batch['routing_snapshot']['operations'] if op['id']==line['consume_operation_id']) for batch in snapshot['assembly_batches'] for line in batch['bom_snapshot']['lines']}
        unit_ids=list(dict.fromkeys(tasks[s['task_id']]['source_ref']['unit_id'] for s in slots))
        codes={r['_id']:r['code'] for r in snapshot['resources']}
        rows=[[(s['start_at']-origin)/60,(s['end_at']-s['start_at'])/60,int(codes[s['resource_id']].split('_')[-1]),
                unit_ids.index(tasks[s['task_id']]['source_ref']['unit_id']),int(tasks[s['task_id']]['source_ref']['operation_id'].split('_')[-1])] for s in slots]
        payload.update(episodes=[rows],mode='shared_order_schedule',compatibility=[''],
            definition={'units':units,'factories':[{'job_names':[w['name']],'spec':w['name'],'workstation':consume_names.get(w['material_id'],'按订单BOM')} for w in snapshot['work_orders']]},
            supply={'catalog':[{'id':m['code'],'name':m['name'],'category':'外购/外协','supplier':next((s['name'] for s in snapshot['sites'] if s['_id']==next((p['site_id'] for p in snapshot['purchase_orders'] if p['material_id']==m['_id']),None)),'外协供应商'),'workstation':consume_names.get(m['_id'],'按订单BOM')}
                for m in snapshot['materials'] if m['code'] not in {'cabinet','door'} and not str(m['code']).startswith('FRIDGE-')],
                'state':(f.db.legacy_purchased_supply.find_one({'_id':'state'}) or {}).get('state',{'materials':{}})})
    row=save_record(module,program['name'],payload,metadata=dict(shared_program_id=program['_id'],native_history_id=payload.get('native_history_id'),algorithm='订单齐套工艺排程' if module=='assembly' else program.get('delivery_algorithm','CCDR-PSO + MO-ALNS（模拟路网）') if program.get('delivery_override') else '订单时间窗配送排程',
        units=units,task_count=len(slots),compatible=True,span_minutes=max(r['end'] for r in timeline),duration_minutes=max(r['end'] for r in timeline)-min(r['start'] for r in timeline)))
    return row['id']


def project_delivery_orders(f,program,snapshot,plan):
    from metaforge.services.logistics_contract import ensure_order_indexes
    ensure_order_indexes(f.db.legacy_delivery_orders)
    documents=logistics_rows(f,program,snapshot,plan)
    f.db.legacy_delivery_orders.delete_many({'shared_program_id': program['_id']})
    if documents:f.db.legacy_delivery_orders.insert_many(documents)


def _supply_parameters(f, program):
    if program.get('supply_parameters'):
        return program['supply_parameters']
    key=program.get('history_id') or program.get('selection',{}).get('history_id')
    row=f.db.supply_schedule_runs.find_one({'_id':key}) if key else None
    return (row or {}).get('payload',{}).get('parameters',{})


def _program_plan(f,program):
    from metaforge.services.order_stages import program_plan
    return program_plan(f,program)


def logistics_rows(f=None,program=None,snapshot=None,plan=None):
    """One continuous calendar, measured in minutes from the saved plan origin."""
    f=f or service();program=program or current(f)
    if not program or program.get('status')!='ready':return []
    if program.get('workflow_mode')=='manual_stages' and not program.get('plan_revision_id'):return []
    if plan is None:plan=_program_plan(f,program)
    if snapshot is None:
        if program.get('baseline_id'):
            snapshot=f.db.df_baselines.find_one({'_id':program['baseline_id']})['snapshot']
        else:
            from metaforge.services.order_stages import snapshots as stage_snapshots
            rows=stage_snapshots(f,program);snapshot=copy.deepcopy(rows[0])
            for key in ('work_orders','purchase_orders','assembly_batches','delivery_demands','flow_links'):
                snapshot[key]=[v for row in rows for v in row[key]]
    ds=program['dataset_id'];sites={s['_id']:s for s in snapshot['sites']};tasks={t['id']:t for t in plan['tasks']};slots={s['task_id']:s for s in plan['schedule']}
    base=program['origin_at']
    if isinstance(base,str):base=absolute_date(base)
    documents=[]
    params=_supply_parameters(f,program)
    history_key=program.get('history_id') or program.get('selection',{}).get('history_id')
    saved=f.db.supply_schedule_runs.find_one({'_id':history_key},{'payload.orders':1}) if history_key else None
    original_windows={str(o['order_id']):o for o in (saved or {}).get('payload',{}).get('orders',[])}
    factors={str(p['product_id']):float(p['pallet']) for p in params.get('products',[])}
    customer_ids={str(o['order_id']):str(o['customer_id']) for o in program['orders']}
    ready_by_batch={}
    for slot in plan['schedule']:
        task=tasks[slot['task_id']]
        if task['kind']=='assembly':
            key=task['order_id'];ready_by_batch[key]=max(ready_by_batch.get(key,0),slot['end_at'])
    for index,d in enumerate(snapshot['delivery_demands']):
        site=sites[d['destination_site_id']];line=f.db.df_order_lines.find_one({'_id':d['order_line_id']})
        order_id=line['source_ref']['order_id'];start=d['window_start'];end=d['window_end']
        original=original_windows.get(str(order_id))
        if original:
            start=max(start,absolute_date(original['window_start']))
            end=min(end,absolute_date(original['window_end']))
        previous=f.db.legacy_delivery_orders.find_one({'shared_program_id':program['_id'],'demand_id':d['_id']}) or {}
        ready=ready_by_batch[d['batch_id']]
        window=program['global_batches'][program['chain_ids'].index(d['chain_id'])]
        product_code = previous.get('product_id')
        if not product_code:
            product = next((m for m in snapshot.get('materials') or [] if m.get('_id') == (line or {}).get('product_id')), None)
            product_code = (product or {}).get('code') or 'FRIDGE'
        factor=factors.get(str((line or {}).get('source_ref',{}).get('product_id')))
        if factor is None:
            material=next(m for m in snapshot['materials'] if m['_id']==d['material_id'])
            from metaforge.services.fridge_catalog import FRIDGE_MODELS
            pid=next((pid for pid,model in FRIDGE_MODELS.items() if model['code']==material['code']),None)
            factor=factors.get(str(pid),float(d.get('load_units_per_uom',1)))
        tw_start=max(0,(start-base).total_seconds()/60)
        tw_end=(end-base).total_seconds()/60
        if previous.get('projection_version')==2:
            tw_start=max(tw_start,float(previous['tw_start']));tw_end=min(tw_end,float(previous['tw_end']))
        documents.append(dict(_id=previous.get('_id') or ObjectId(),day=1,cust_id=index+1,cust_name=site['name']+' · '+order_id,lon=site['lon'],lat=site['lat'],demand=float(dec(d['quantity'])),
            service=previous.get('service',d['service_seconds']/60),tw_start=tw_start,tw_end=tw_end,
            load_units=float(dec(d['quantity']))*factor,load_uom='托盘' if factors else d.get('load_uom',d['uom']),
            depart_not_before=max((ready-base.timestamp())/60,float(window['dispatch_start_h'])*60)+10,
            projection_version=2,time_origin_at=base,
            destination_site_id=d['destination_site_id'],customer_id=customer_ids[str(order_id)],
            shared_program_id=program['_id'],demand_id=d['_id'],order_id=order_id,product_id=product_code,assembly_ready_at=datetime.fromtimestamp(ready,timezone.utc),
            dispatch_not_before=base+timedelta(hours=float(window['dispatch_start_h'])),return_not_after=base+timedelta(hours=float(window['return_end_h'])),updated_at=datetime.now(timezone.utc)))
    # Keep datetime fields for the API and numeric minutes for the native CSV.
    for row in documents:row['return_not_after_min']=(row['return_not_after']-base).total_seconds()/60
    return documents


def accept_production(doc,fields,f=None):
    """Preview actual APS slots first; commit the whole downstream update atomically."""
    f=f or service()
    if not doc.get('shared_program_id') or not enabled(f):return
    from metaforge.services.persist_store import _pick_best_schedule
    from metaforge.operations.sources import gantt_job_rows
    from metaforge.data_foundation import compiler
    with LOCK:
        program=f.db.order_flow_programs.find_one({'_id':doc['shared_program_id']})
        ds,chain=doc['shared_dataset_id'],doc['shared_chain_id'];original=f.workflow.snapshot(ds,chain);snapshot=copy.deepcopy(original)
        jobs=fields.get('jobs') or doc['jobs'];sid,result=_pick_best_schedule(fields['schedule_results']);rows=result.get('gantt_data') or []
        groups=gantt_job_rows(jobs,rows);work={w['_id']:w for w in snapshot['work_orders']};rmap={r['code']:r['_id'] for r in snapshot['resources']}
        if {j.get('work_order_id') or j.get('job_id') for j in jobs}!=set(work):raise ValueError('订单工单已变化，请从数据中心重新加载订单计划')
        bound=[]
        for job,indices in zip(jobs,groups):
            key=job.get('work_order_id') or job['job_id'];order=work[key]
            if int(job.get('quantity') or 0)!=int(dec(order['quantity'])):raise ValueError('工单数量由订单确定，请在供应链订单中修改数量')
            ops=order['routing_snapshot']['operations']
            if len(ops)!=len(job['tasks']):raise ValueError('订单工艺工序数量不一致')
            for oi,op in enumerate(ops):
                source=job['tasks'][oi]
                if program.get('workflow_mode')=='manual_stages':
                    from metaforge.services.order_stages import configured_machines
                    from metaforge.utils.problem_builder import resolve_task_duration
                    if source.get('quantity') is not None and float(source['quantity'])!=float(dec(order['quantity'])):
                        raise ValueError('工序加工数量须与订单部件需求一致，请在订单侧修改数量')
                    op['resources']=configured_machines(snapshot,order,op,source)
                    duration=resolve_task_duration(source,job_quantity=int(dec(order['quantity'])))*(3600 if doc.get('time_unit')=='hours' else 60)
                else:duration=float(source['duration'])*(3600 if doc.get('time_unit')=='hours' else 60)
                if not math.isfinite(duration) or duration<=0:raise ValueError('工序时间须为正数')
                op.update(seconds=duration/float(dec(order['quantity'])),setup_seconds=0,duration_mode='per_unit')
                matching=[rows[i] for i in indices if rows[i].get('operation_name')==op['name']]
                if len(matching)!=1:raise ValueError('工序甘特未完整返回，请重新计算')
                slot=matching[0];rid=rmap.get('machine_'+str(int(slot['machine_id'])))
                if rid not in op['resources']:raise ValueError('设备不具备该订单工序能力')
                bound.append(dict(task_id=key+':'+op['id'],resource_id=rid,start_at=doc.get('shared_origin_at',program['origin_at']).timestamp()+float(slot['start'])*(3600 if doc.get('time_unit')=='hours' else 60),end_at=doc.get('shared_origin_at',program['origin_at']).timestamp()+float(slot['end'])*(3600 if doc.get('time_unit')=='hours' else 60)))
        raw=compiler.production(snapshot);raw['schedule']=bound
        production,_=compiler.solve(raw,snapshot,'original',bound)
        if program.get('workflow_mode')=='manual_stages':
            from metaforge.services import order_stages
            deadline=program['origin_at'].timestamp()+float(program['global_batches'][program['chain_ids'].index(chain)]['production_end_h'])*3600
            if max(r['end_at'] for r in production['schedule'])>deadline+.01:raise ValueError('部件生产超过成品完成期限，请调整生产参数')
            order_stages.store_revision(f,program,original,production,'production',{'work_orders':snapshot['work_orders']})
            order_stages.clear_downstream(program,'production')
            order_stages.project(f,program)
            fields['production_parameter_mode']='configured'
            return
        assembly,_=compiler.solve(compiler.assembly(snapshot,production),snapshot,'original',production['schedule'])
        delivery,_=compiler.solve(compiler.delivery(snapshot,assembly),snapshot,'original',assembly['schedule'])
        deadline=program['origin_at'].timestamp()+float(program['global_batches'][program['chain_ids'].index(chain)]['production_end_h'])*3600
        if max(r['end_at'] for r in assembly['schedule'])>deadline+.01:raise ValueError('本次加工与组装无法在订单生产时段内完成，请调整工时或产能')
        plans={'production':production,'assembly':assembly,'delivery':delivery}
        artifacts={module:ArtifactStore(f.artifact_root).put(BytesIO(json.dumps(p,ensure_ascii=False).encode())) for module,p in plans.items()}
        cmd=command(f,ds,chain,ChainCommand)
        def mutation(session,now):
            current=f.workflow.require_chain(cmd,session)
            if f.workflow.snapshot(ds,chain,session)['source_hash']!=original['source_hash']:raise ValueError('计算期间订单或资源已变化，请重算')
            for w in snapshot['work_orders']:
                f.db.df_work_orders.update_one({'_id':w['_id']},{'$set':bson_value({'routing_snapshot':w['routing_snapshot'],'updated_at':now}),'$inc':{'revision':1}},session=session)
            updated=f.workflow.snapshot(ds,chain,session);published={}
            for module,p in plans.items():
                updated['chain']['published']=copy.deepcopy(published)
                plan_id=chain+':'+module
                counter=f.db.df_plans.find_one_and_update({'_id':plan_id,'dataset_id':ds},{'$inc':{'next_revision':1},'$setOnInsert':{'module':module,'chain_id':chain}},upsert=True,return_document=True,session=session)
                revision=f.workflow.insert('plan_revisions',dict(chain_id=chain,plan_id=plan_id,revision_no=counter['next_revision'],module=module,status='published',
                    basis_hash=f.workflow.stage_hash(updated,module),source_hash=updated['source_hash'],artifact=artifacts[module],output_hash=digest(p),
                    algorithm=('原生产模块'+str(sid)) if module=='production' else '订单自动续排',upstream_versions=copy.deepcopy(published),task_count=len(p['tasks'])),ds,now,'order_flow',session,'pr')
                published[module]=revision['_id']
            return f.workflow.touch(current,session,now,published=published,latest_baseline_id=None)
        f._execute(cmd,'order_flow','order.schedule_saved',mutation)
        program['revision']+=1;program.pop('delivery_override',None);program.setdefault('native_results',{})[chain]={'schedule_results':fields['schedule_results'],'jobs':jobs};rebuild(f,program)


def recalculate(module, f=None):
    f=f or service()
    with LOCK:
        program=f.db.order_flow_programs.find_one({'_id':f.db.order_flow_settings.find_one({'_id':'active'})['program_id']})
        if program.get('workflow_mode')=='manual_stages':
            raise ValueError('请在对应子系统配置参数并计算保存，订单计划不再自动代排')
        for chain in program['chain_ids']:
            stages=('production','assembly','delivery') if module=='production' else ('assembly','delivery') if module=='assembly' else ('delivery',)
            for stage in stages:_calculate(f,program['dataset_id'],chain,stage)
            enforce_window(f,program,chain)
        program['revision']+=1;program.pop('delivery_override',None);rebuild(f,program)
        return json_value(program)


def prepare_current(f=None,*,program_id=None,expected_revision=None):
    f=f or service();program=f.db.order_flow_programs.find_one({'_id':program_id,'deleted_at':{'$exists':False}}) if program_id else current(f)
    if not program or program.get('status')!='ready':raise ValueError('请先在供应链订单调度中完成订单计算')
    if expected_revision is not None and program.get('revision')!=expected_revision:
        raise ValueError('订单计划已更新，请重新选择载入')
    from metaforge.data_foundation.execution import prepare_run
    from metaforge.data_foundation.domain import RunPrepare
    # Translate the whole calendar once, including deadlines, calendars and supplier arrivals.
    if program.get('workflow_mode')=='manual_stages' and not program.get('baseline_id'):
        raise ValueError('请先完成生产、组装及车辆调度并保存，再加载完整执行计划')
    baseline=f.db.df_baselines.find_one({'_id':program['baseline_id']})
    plan=f.workflow.revision_plan(program['dataset_id'],baseline['published']['delivery'])
    label_plan(plan)
    first=min(s['start_at'] for s in plan['schedule'])
    start=datetime.now(timezone.utc)+timedelta(seconds=20)-timedelta(seconds=first-plan['start_at'])
    # prepare_run requires a future origin; trim the idle source prefix in an immutable execution artifact.
    if start<datetime.now(timezone.utc)+timedelta(seconds=5):
        plan['start_at']=first
        revision=uid('pr');artifact=ArtifactStore(f.artifact_root).put(BytesIO(json.dumps(plan,ensure_ascii=False).encode()))
        f.db.df_plan_revisions.insert_one(dict(_id=revision,dataset_id=program['dataset_id'],chain_id=program['chain_ids'][0],plan_id=revision+':execution',revision_no=1,module='delivery',status='published',artifact=artifact,output_hash=digest(plan),task_count=len(plan['tasks']),algorithm='订单执行快照',result_kind='execution_snapshot',basis_hash='immutable_execution_copy',created_at=datetime.now(timezone.utc)))
        baseline['_id']=uid('bl');baseline['published']={'delivery':revision};f.db.df_baselines.insert_one(baseline)
        baseline_id=baseline['_id'];start=datetime.now(timezone.utc)+timedelta(seconds=20)
    else:baseline_id=program['baseline_id']
    return prepare_run(f,RunPrepare(**request(program['dataset_id'],baseline_id=baseline_id,start_at=start)),'order_flow',replay_historical=True)


def logistics_config(f=None):
    """物流 VRP 配置：车队规格强制来自供应链/订单计划，算法参数可在实验页细化。"""
    from metaforge.services.supply_params import fleet_specs
    f=f or service();program=current(f)
    fleet=fleet_specs(foundation=f, program=program)
    shared=dict(K_VEHICLES=fleet['K_VEHICLES'],VEHICLE_CAP=fleet['VEHICLE_CAP'],
                fleet_source=fleet['fleet_source'],fleet_locked=True,fleet_note=fleet['fleet_note'],
                fleet_vehicles=fleet['vehicles'])
    if not program or program.get('status')!='ready' or (program.get('workflow_mode')=='manual_stages' and not program.get('plan_revision_id')):
        return {**shared,'stage_pending':True} if program and program.get('workflow_mode')=='manual_stages' else shared
    depot=f.db.df_sites.find_one({'_id':program['sites']['assembly']})
    rows=logistics_rows(f,program)
    closing=max((max(row['tw_end'],row['return_not_after_min']) for row in rows),default=600)
    if any(row['tw_start']>=row['tw_end'] or row['depart_not_before']>=row['return_not_after_min'] for row in rows):
        raise ValueError('存在组装/发车时间晚于交付或返场时限的订单，请重新计算前序计划')
    plan=_program_plan(f,program)
    roads=copy.deepcopy(plan['travel_seconds'])
    params=_supply_parameters(f,program)
    customer_ids=list(map(str,params.get('travel_customer_ids',[])));matrix=params.get('travel_minutes')
    from metaforge.services.vehicle_availability import available_hours
    frozen_vehicles={str(v.get('vehicle_id')):v for v in params.get('vehicles',[])}
    ids_by_code={code:vid for vid,code in program.get('vehicle_codes_by_id',{}).items()}
    calendar_vehicles=[]
    for i, vehicle in enumerate(fleet['vehicles'],1):
        source=frozen_vehicles.get(ids_by_code.get('delivery_'+str(i),str(i)),{})
        calendar_vehicles.append(dict(capacity=vehicle['capacity'],available_min=available_hours(source,program['origin_at'])*60))
    if matrix:
        nodes={row['destination_site_id']:row['customer_id'] for row in rows}
        nodes[program['sites']['assembly']]=None
        for a,ca in nodes.items():
            for b,cb in nodes.items():
                if a==b:roads[a+'|'+b]=0;continue
                if ca is None or cb is None:
                    j=customer_ids.index(cb if ca is None else ca);triple=matrix[0][j*3:j*3+3]
                else:
                    i=customer_ids.index(ca);j=customer_ids.index(cb);triple=matrix[i+1][j*3:j*3+3]
                roads[a+'|'+b]=(float(triple[0])+2*float(triple[1])+float(triple[2]))/4*60
    shared.update(DEPOT_TW=(0,closing),WORK_MINUTES=math.ceil(closing),T=1,N_DEPOTS=1,DEPOT_COORDS=[(depot['lon'],depot['lat'])],
                  SHARED_PLAN=True,TIME_ORIGIN_AT=program['origin_at'],SHARED_DEPOT_SITE=program['sites']['assembly'],SHARED_TRAVEL_SECONDS=roads,
                  NETWORK_MODE='simulation',N_RUNS=1,N_PARTICLES=20,N_ITERS=60,ALNS_ITERS=80,
                  CALENDAR_MULTI_TRIP=True,CALENDAR_VEHICLES=calendar_vehicles,CALENDAR_LOADING_MINUTES=10.0)
    return shared


def adopt_delivery(history_id, expected_program_id, expected_revision, f=None):
    """Import the actual native optimizer route using order IDs already carried to its input."""
    f=f or service()
    from metaforge.operations.history import delivery_dataset
    from metaforge.operations.chain_sources import route_catalog, route_source
    from metaforge.data_foundation import compiler
    with LOCK:
        program=f.db.order_flow_programs.find_one({'_id':expected_program_id})
        active=current(f)
        if not program or not active or active['_id']!=expected_program_id or program['revision']!=expected_revision:
            raise ValueError('计算期间订单计划已更新，请重新运行配送调度')
        ds=program['dataset_id']
        from metaforge.services.order_stages import program_plan
        plan=program_plan(f,program)
        old_tasks={t['id']:t for t in plan['tasks']};upstream_ids={t['id'] for t in plan['tasks'] if t['kind'] not in {'loading','delivery','return'}}
        upstream_slots=[s for s in plan['schedule'] if s['task_id'] in upstream_ids]
        upstream_hash=digest(sorted(upstream_slots,key=lambda s:s['task_id']))
        plan['tasks']=[t for t in plan['tasks'] if t['id'] in upstream_ids];plan['schedule']=upstream_slots;plan['route_groups']=[];plan['routes']=[]
        docs={str(d['cust_id']):d for d in logistics_rows(f,program)}
        seen=set();root=delivery_dataset(history_id)
        for route_row in route_catalog(root):
            native=route_source(route_row['id'],root);stops=sorted(native['stops'],key=lambda s:int(s['stop_order']))
            customer_stops=[s for s in stops if s['node_type']=='customer']
            if not customer_stops:continue
            vehicle_number=int(route_row['vehicle_id']);rid=program['resources'].get('delivery_'+str(vehicle_number))
            if not rid:raise ValueError('路线车辆不在共用车队中，请使用已配置的配送车辆数量')
            published=native['publication']
            if not published.get('verified'):raise ValueError('配送结果输入/输出版本校验失败，请重新计算')
            opening=(program['origin_at'].timestamp() if published.get('effective_config',{}).get('SHARED_PLAN') else
                datetime.combine(program['origin_at'].astimezone(ZONE).date()+timedelta(days=int(route_row['day'])-1),datetime.min.time().replace(hour=8),tzinfo=ZONE).timestamp())
            dispatch=opening+float(route_row['start_time_min'])*60;depot=program['sites']['assembly'];route_id=uid('route');load=route_id+':load';ret=route_id+':return'
            inputs=[];dependencies=[];delivery_tasks=[];nodes=[depot];route_release=plan['start_at'];route_deadline=float('inf')
            for stop in customer_stops:
                cid=str(int(float(stop['cust_id'])));row=docs.get(cid)
                if row is None or cid in seen:raise ValueError('配送结果重复或遗漏订单明细')
                seen.add(cid);tid=row['demand_id']+':delivery';task=copy.deepcopy(old_tasks[tid])
                customer=next(c for c in native['customers'] if str(int(float(c['cust_id'])))==cid)
                if abs(float(customer['demand'])-task['quantity'])>1e-6:raise ValueError('配送数量与原订单不一致')
                task.update(load_units=row['load_units'],service_seconds=float(customer['service'])*60,window_start=max(task['window_start'],opening+float(customer['tw_start'])*60),window_end=min(task['window_end'],opening+float(customer['tw_end'])*60))
                task['alternatives']=[{'resource_id':rid,'duration_seconds':0}]
                plan['tasks'].append(task);delivery_tasks.append(tid);nodes.append(task['to_node'])
                inputs += [{**line,'location':depot} for line in task['inputs']]
                demand=f.db.df_delivery_demands.find_one({'_id':row['demand_id']})
                budget=program['global_batches'][program['chain_ids'].index(demand['chain_id'])]
                route_release=max(route_release,program['origin_at'].timestamp()+float(budget['dispatch_start_h'])*3600)
                route_deadline=min(route_deadline,program['origin_at'].timestamp()+float(budget['return_end_h'])*3600)
                batch=next(o for o in plan['orders'] if o['id']==demand['batch_id']);dependencies+=batch['completion_task_ids']
            if dispatch<route_release+600-.01:raise ValueError('配送发车早于订单分配的配送时段或装车时间不足')
            calendar=bool(published.get('effective_config',{}).get('CALENDAR_MULTI_TRIP'))
            load_release=dispatch-600 if calendar else route_release
            first=next(t for t in plan['tasks'] if t['id']==delivery_tasks[0]);first.update(release_at=dispatch,latest_start_at=dispatch)
            quantity=sum(line['quantity'] for line in inputs)
            loading_task=dict(id=load,name='订单成品装车',kind='loading',quantity=quantity,duration_mode='batch',release_at=load_release,at_node=depot,
                latest_end_at=dispatch,alternatives=[{'resource_id':rid,'duration_seconds':600}],predecessors=list(set(dependencies)),inputs=inputs,
                outputs=[{**line,'location':'@resource'} for line in inputs])
            if calendar:loading_task['latest_start_at']=load_release
            plan['tasks'] += [loading_task,
                dict(id=ret,name='车辆返场',kind='return',quantity=1,duration_mode='batch',release_at=plan['start_at'],latest_end_at=route_deadline,alternatives=[{'resource_id':rid,'duration_seconds':0}],predecessors=[],inputs=[],outputs=[])]
            group=dict(id=route_id,loading_task=load,return_task=ret,delivery_tasks=delivery_tasks,depot=depot,end_depot=depot,vehicle_options=[rid])
            plan['route_groups'].append(group);plan['routes'].append(dict(id=route_id,loading_task=load,return_task=ret,stops=delivery_tasks,depot=depot,end_depot=depot,vehicle_id=rid))
            nodes.append(depot)
            if len(stops)!=len(nodes):raise ValueError('配送路线时间轴不完整')
            for i in range(1,len(stops)):
                seconds=(float(stops[i]['arrive_min'])-float(stops[i-1]['finish_min']))*60
                if seconds<0 or (seconds==0 and nodes[i-1]!=nodes[i]):raise ValueError('配送路段时序无效')
                plan['travel_seconds'][nodes[i-1]+'|'+nodes[i]]=seconds
        if seen!=set(docs):raise ValueError('配送结果未完整覆盖本批订单')
        snapshot=f.workflow.snapshot(ds,program['chain_ids'][0]);compiler.resource_rows(plan,snapshot)
        result,_=compiler.solve(plan,snapshot,'original',upstream_slots)
        artifact=ArtifactStore(f.artifact_root).put(BytesIO(json.dumps(result,ensure_ascii=False).encode()))
        algorithm='CCDR-PSO + 连续日历多目标车辆分配' if published.get('effective_config',{}).get('CALENDAR_MULTI_TRIP') else 'CCDR-PSO + MO-ALNS（模拟路网）'
        program.update(delivery_override=artifact['sha256'],native_upstream_hash=upstream_hash,native_delivery_history_id=history_id,delivery_algorithm=algorithm,revision=program['revision']+1)
        rebuild(f,program)
        return json_value(program)


def refresh_supplies(state,f=None):
    f=f or service()
    if not enabled(f):return
    with LOCK:
        settings=f.db.order_flow_settings.find_one({'_id':'active'})
        program=f.db.order_flow_programs.find_one({'_id':settings.get('program_id')})
        if not program:return
        ds=program['dataset_id'];materials={m['_id']:m for m in f.db.df_materials.find({'dataset_id':ds})}
        stock={k:int(v.get('on_hand',0)) for k,v in state.get('materials',{}).items()}
        incoming=copy.deepcopy([d for d in state.get('deliveries',[]) if d.get('status') in {'planned','on_the_way'}])
        try:
            changed=False
            for chain in program['chain_ids']:
                snapshot=f.workflow.snapshot(ds,chain);dirty=False
                for po in snapshot['purchase_orders']:
                    code=materials[po['material_id']]['code'];quantity=int(dec(po['quantity']));transport=po['transport']
                    scheduled=program['origin_at']+timedelta(hours=program['global_batches'][program['chain_ids'].index(chain)]['production_start_h'])
                    if stock.get(code,0)>=quantity:
                        ready=scheduled;stock[code]-=quantity
                    else:
                        needed=quantity-stock.get(code,0);stock[code]=0;eta=0
                        for arrival in sorted(incoming,key=lambda d:int(d.get('eta_minutes',0))):
                            if arrival.get('material_id')!=code:continue
                            used=min(needed,int(arrival.get('quantity',0)));arrival['quantity']-=used;needed-=used
                            if used:eta=max(eta,int(arrival.get('eta_minutes',0)))
                            if not needed:break
                        if needed:raise ValueError(materials[po['material_id']]['name']+'备货不足，请在外协页面登记补货和预计到货时间')
                        ready=max(scheduled,datetime.now(timezone.utc)+timedelta(minutes=eta))
                    if abs((ready-transport['ready_at']).total_seconds())<1:continue
                    f.workflow.update_supply(command(f,ds,chain,SupplyUpdate,supply_id=po['_id'],ready_at=ready,ship_at=ready,vehicle_id=transport['vehicle_id'],
                        travel_seconds=transport['travel_seconds'],loading_seconds=transport['loading_seconds'],unloading_seconds=transport['unloading_seconds'],load_units=str(transport['load_units'])),'order_flow')
                    dirty=True;changed=True
                if dirty and program.get('workflow_mode')!='manual_stages':
                    _calculate(f,ds,chain,'assembly');_calculate(f,ds,chain,'delivery');enforce_window(f,program,chain)
            if changed or program.get('status')=='blocked':
                if program.get('workflow_mode')=='manual_stages':
                    from metaforge.services.order_stages import clear_downstream
                    clear_downstream(program,'production')
                program.update(status='ready',message='',revision=program['revision']+1);program.pop('delivery_override',None);rebuild(f,program)
        except ValueError as exc:
            program.update(status='blocked',message=str(exc),revision=program['revision']+1)
            f.db.order_flow_programs.replace_one({'_id':program['_id']},bson_value(program))


def planned_readiness(f=None):
    f=f or service();program=current(f)
    if not program or program.get('status')!='ready':return None
    works=list(f.db.df_work_orders.find({'dataset_id':program['dataset_id']}));materials={m['_id']:m for m in f.db.df_materials.find({'dataset_id':program['dataset_id']})}
    return dict(id=None,status='planned',plan_name=program['name'],product_units=program['total_units'],kitting_status='planned',
        mes_makespan_h=None,self_made_parts=[dict(job_name=w['name'],job_index=i,mapped_part_name=w['name'],mapped_part_id=materials[w['material_id']]['code'],
            mapped_workstation='按订单BOM组装',quantity=int(dec(w['quantity'])),source='production_order') for i,w in enumerate(works)],
        purchased_parts=[dict(id=m['code'],name=m['name'],category='外购/外协',supplier='对应外协供应商') for m in materials.values() if m['code'] not in {'cabinet','door'} and not str(m['code']).startswith('FRIDGE-')])
