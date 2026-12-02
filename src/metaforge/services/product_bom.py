"""Versioned product master BOMs; order datasets contain immutable copies."""
import copy
import re
from datetime import datetime, timezone
from decimal import Decimal

from bson import Decimal128
from pymongo.errors import DuplicateKeyError
from pymongo.read_concern import ReadConcern
from pymongo.write_concern import WriteConcern

from metaforge.data_foundation.workflow import digest
from metaforge.data_foundation.repository import json_value


def seed(product_id, product=None):
    from .fridge_catalog import FRIDGE_MODELS, parts_template
    model=copy.deepcopy(FRIDGE_MODELS.get(str(product_id)) or {})
    if not model:
        model=dict(code='PRODUCT-'+str(product_id),name=(product or {}).get('product_name','新产品'),spec='通用产品',bom_scale={})
    lines=[]
    if str(product_id) in FRIDGE_MODELS:
        from .assembly_readiness import load_purchased_parts_catalog
        suppliers={p['id']:p['supplier'] for p in load_purchased_parts_catalog()['parts']}
        for code,name,op,kind in parts_template():
            lines.append(dict(code=code,name=name,uom='件',discrete=True,per_unit=str(model['bom_scale'].get(code,1)),
                kind=kind,site='钣金部件工厂' if code=='cabinet' else '门体部件工厂' if code=='door' else suppliers.get(code,'外协供给中心'),
                assembly_operation=op,raw_materials=copy.deepcopy({
                    'cabinet':[dict(code='MAT_STEEL',name='标准钢材',uom='kg',per_unit='2.5'),dict(code='MAT_SCREW',name='标准紧固件',uom='件',per_unit='4')],
                    'door':[dict(code='MAT_ALUM',name='铝合金板',uom='kg',per_unit='1.2'),dict(code='MAT_PLASTIC',name='塑料粒子',uom='kg',per_unit='0.15'),dict(code='MAT_SCREW',name='标准紧固件',uom='件',per_unit='6')],
                }.get(code,[]))))
    return dict(product_id=str(product_id),code=model['code'],name=(product or {}).get('product_name') or model['name'],
                spec=model.get('spec') or model['code'],lines=lines,revision=0,active=True,source='default')


def definition(f, product_id, require_active=True):
    key=str(product_id)
    row=f.db.product_bom_catalog.find_one({'_id':key}) if f else None
    if row:
        result=copy.deepcopy(row['definition']);result.update(revision=row['revision'],active=row['active'],source='maintained')
    else:
        product=f.db.legacy_supply_productinf.find_one({'product_id':key}) if f else None
        result=seed(key,product)
    if require_active and (not result['active'] or not result['lines']):
        raise ValueError(f'产品{key}的BOM尚未维护或已停用，请在产品管理中维护BOM')
    return result


def validate(body, product_id):
    def text(value,label):
        value=str(value or '').strip()
        if not value or len(value)>100:raise ValueError(label+'不能为空且长度不得超过100')
        return value
    def code(value):
        value=text(value,'物料编码')
        if not re.fullmatch(r'[A-Za-z0-9][A-Za-z0-9_.-]{0,49}',value):raise ValueError('编码请使用50位以内字母、数字、横线、点或下划线')
        return value
    def quantity(value):
        try:q=Decimal(str(value))
        except Exception:raise ValueError('单耗须为正数') from None
        if not q.is_finite() or q<=0 or q>Decimal('1000000'):raise ValueError('单耗须为正的有限数值且不超过1000000')
        try:Decimal128(q)
        except (ArithmeticError,ValueError,OverflowError):raise ValueError('单耗超出数据库精度') from None
        if not float(q):raise ValueError('单耗超出排程计算精度')
        return str(q)
    rows=body.get('lines')
    if not isinstance(rows,list) or not 1<=len(rows)<=100:raise ValueError('BOM须包含1至100项部件')
    result=dict(product_id=str(product_id),code=code(body.get('code')),name=text(body.get('name'),'产品名称'),spec=text(body.get('spec') or body.get('code'),'规格'),lines=[])
    seen=set();raw_defs={}
    for row in rows:
        if not isinstance(row,dict):raise ValueError('部件行格式无效')
        key=code(row.get('code'))
        if key in seen or key==result['code']:raise ValueError('部件编码重复或BOM自引用')
        seen.add(key)
        kind=row.get('kind')
        if kind not in {'make','buy'}:raise ValueError('来源须为自制或外购')
        op=row.get('assembly_operation')
        if isinstance(op,bool) or not isinstance(op,int) or not 0<=op<=8:raise ValueError('请选择有效的组装消耗工序')
        item=dict(code=key,name=text(row.get('name'),'部件名称'),uom=text(row.get('uom'),'部件单位'),
                  discrete=bool(row.get('discrete',True)),per_unit=quantity(row.get('per_unit')),kind=kind,
                  site=text(row.get('site'),'供给工厂/供应商'),assembly_operation=op,raw_materials=[])
        if item['discrete'] and Decimal(item['per_unit'])%1:raise ValueError('按件计量的部件单耗须为整数；小数用量请选择连续计量')
        if kind=='make' and not item['discrete']:raise ValueError('当前生产工单按件排程，自制部件请使用整数件；原材料可使用小数单位')
        raw_rows=row.get('raw_materials') or []
        if not isinstance(raw_rows,list) or len(raw_rows)>100:raise ValueError('原材料行格式无效或超过100项')
        if len(item['uom'])>30:raise ValueError('单位长度不得超过30')
        if kind=='buy' and raw_rows:raise ValueError('外购部件不在本系统生产，请清空其生产原材料BOM')
        raw_seen=set()
        for raw in raw_rows:
            if not isinstance(raw,dict):raise ValueError('原材料行格式无效')
            raw_code=code(raw.get('code'))
            if raw_code in raw_seen:raise ValueError('同一部件的原材料编码不能重复')
            raw_seen.add(raw_code)
            r=dict(code=raw_code,name=text(raw.get('name'),'原材料名称'),uom=text(raw.get('uom'),'原材料单位'),per_unit=quantity(raw.get('per_unit')))
            if len(r['uom'])>30:raise ValueError('单位长度不得超过30')
            identity=(r['name'],r['uom'])
            if raw_code in raw_defs and raw_defs[raw_code]!=identity:raise ValueError('同一原材料编码的名称及单位须一致')
            raw_defs[raw_code]=identity;item['raw_materials'].append(r)
        result['lines'].append(item)
    if set(raw_defs)&(seen|{result['code']}):raise ValueError('原材料不能引用成品或其他部件；本期支持成品、部件、原材料两级BOM')
    return result


def save(f, product_id, body, expected_revision, active=True):
    key=str(product_id)
    if isinstance(expected_revision,bool) or not isinstance(expected_revision,int) or expected_revision<0:raise ValueError('请携带有效的BOM修订号')
    value=validate(body,key)
    def mutation(session):
        if not f.db.legacy_supply_productinf.find_one({'product_id':key},session=session):raise ValueError('产品不存在，请先在产品管理中新增产品')
        current=f.db.product_bom_catalog.find_one({'_id':key},session=session)
        revision=(current or {}).get('revision',0)
        if revision!=expected_revision:raise ValueError('BOM已被修改，请重新加载后保存')
        now=datetime.now(timezone.utc);revision+=1
        f.db.legacy_supply_productinf.update_one({'product_id':key},{'$set':{'product_name':value['name'],'material_code':value['code'],'spec':value['spec']}},session=session)
        row=dict(_id=key,revision=revision,active=bool(active),definition=value,sha256=digest(value),updated_at=now)
        f.db.product_bom_versions.insert_one({**row,'_id':key+':'+str(revision),'product_id':key},session=session)
        f.db.product_bom_catalog.replace_one({'_id':key},row,upsert=True,session=session)
        for part in value['lines']:
            for raw in part['raw_materials']:
                old=f.db.materials_inventory.find_one({'id':raw['code']},session=session)
                if old and old.get('uom') and old['uom']!=raw['uom']:raise ValueError('原材料单位与库存主数据不一致')
                if old and not old.get('uom'):f.db.materials_inventory.update_one({'_id':old['_id']},{'$set':{'uom':raw['uom']}},session=session)
                f.db.materials_inventory.update_one({'id':raw['code']},{'$setOnInsert':dict(id=raw['code'],name=raw['name'],uom=raw['uom'],current_stock=0,safe_level=0)},upsert=True,session=session)
        return json_value({**value,'revision':revision,'active':bool(active),'source':'maintained'})
    try:
        with f.client.start_session() as session:
            return session.with_transaction(mutation,read_concern=ReadConcern('snapshot'),write_concern=WriteConcern('majority',wtimeout=30000))
    except DuplicateKeyError:raise ValueError('BOM已被修改，请重新加载后保存') from None


def freeze(f, product_ids):
    values={str(pid):definition(f,pid) for pid in product_ids}
    # Shared part codes describe the same material/recipe even across product models.
    parts={}
    for value in values.values():
        for part in value['lines']:
            identity={k:part[k] for k in ('name','uom','discrete','kind','raw_materials')}
            if part['kind']=='make':identity['site']=part['site']
            if part['code'] in parts and parts[part['code']]!=identity:raise ValueError('所选产品的同编码部件定义不同，请统一部件BOM或使用不同编码')
            parts[part['code']]=identity
    return values


def production_stock(f, dataset, chain, session=None):
    """Reserve a global raw-stock snapshot once across all chains of this order dataset."""
    from metaforge.data_foundation.workflow import dec
    demands={};codes={}
    for work in f.db.df_work_orders.find({'dataset_id':dataset},session=session):
        for raw in work['routing_snapshot'].get('raw_materials',[]):
            key=(work['chain_id'],work['site_id'],raw['material_id'])
            demands[key]=demands.get(key,Decimal(0))+dec(work['quantity'])*dec(raw['per_unit'])
            codes[raw['material_id']]=raw['code']
    if not demands:return None
    budget={}
    for mid,code in codes.items():
        row=f.db.materials_inventory.find_one({'id':code},session=session) or {}
        budget[mid]=max(Decimal(0),dec(row.get('current_stock',0)))
    result=[]
    for (cid,site,mid),needed in sorted(demands.items()):
        allocated=min(needed,budget[mid]);budget[mid]-=allocated
        if cid==chain:result.append(dict(material_id=mid,location=site,quantity=float(allocated)))
    return result
