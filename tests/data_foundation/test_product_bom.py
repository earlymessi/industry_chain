import copy
from datetime import datetime,timedelta,timezone

import pytest
from test_mongo_integration import foundation
from test_order_flow import make_orders
from metaforge.services import product_bom,order_flow,order_stages
from metaforge.data_foundation import compiler
from metaforge.data_foundation.workflow import dec


def product(f):
    f.db.legacy_supply_productinf.insert_one({'product_id':'1','product_name':'测试产品'})
    return product_bom.definition(f,'1')


def test_bom_revision_freeze_and_raw_materials_reach_production(foundation):
    f=foundation;origin=datetime.now(timezone.utc)+timedelta(days=1);make_orders(f,origin)
    body=product(f)
    for row in body['lines']:row['raw_materials']=[]
    body['lines'][0]['raw_materials']=[dict(code='TEST_STEEL',name='测试板材',uom='kg',per_unit='2.5')]
    body['lines'][1]['per_unit']='2'
    saved=product_bom.save(f,'1',body,0)
    assert saved['revision']==1
    batches=[dict(order_ids=['1001','1002'],production_start_h=0,production_end_h=10,dispatch_start_h=10,return_end_h=18)]
    first=order_flow.from_supply(['1001','1002'],origin,batches,f=f)
    first=f.db.order_flow_programs.find_one({'_id':first['_id']})
    snapshot=f.workflow.snapshot(first['dataset_id'],first['chain_ids'][0])
    door=next(w for w in snapshot['work_orders'] if w['name']=='门体壳组件')
    assert dec(door['quantity'])==20
    ids=order_stages.associate_production(f,first)
    native=f.db.work_orders.find_one({'shared_program_id':first['_id']})
    raw_job=next(j for j in native['jobs'] if j['bom'])
    assert raw_job['bom']==[dict(material_id='TEST_STEEL',quantity_per_unit=2.5,consume_mode='job_start')]
    with pytest.raises(ValueError):compiler.solve(compiler.production(snapshot),snapshot)
    f.db.materials_inventory.update_one({'id':'TEST_STEEL'},{'$set':{'current_stock':25}})
    snapshot=f.workflow.snapshot(first['dataset_id'],first['chain_ids'][0])
    plan,_=compiler.solve(compiler.production(snapshot),snapshot)
    assert sum(i['quantity'] for t in plan['tasks'] for i in t['inputs'])==25
    assert sum(s['quantity'] for s in plan['stock'])==25
    second_body=copy.deepcopy(saved);second_body['lines'][0]['per_unit']='2'
    updated=product_bom.save(f,'1',second_body,1)
    assert updated['revision']==2
    second=order_flow.from_supply(['1001','1002'],origin,batches,f=f)
    assert second['_id']!=first['_id']
    old=f.db.order_flow_programs.find_one({'_id':first['_id']})
    assert old['product_bom_snapshots']['1']['revision']==1
    assert old['product_bom_snapshots']['1']['lines'][0]['per_unit']=='1'
    assert product_bom.definition(f,'1')['lines'][0]['per_unit']=='2'


def test_bom_concurrent_edit_disable_and_restore(foundation):
    f=foundation;body=product(f)
    saved=product_bom.save(f,'1',body,0)
    with pytest.raises(ValueError,match='重新加载'):product_bom.save(f,'1',body,0)
    assert f.db.product_bom_versions.count_documents({})==1
    disabled=product_bom.save(f,'1',saved,1,active=False)
    with pytest.raises(ValueError,match='停用'):product_bom.definition(f,'1')
    restored=product_bom.save(f,'1',disabled,2)
    assert restored['revision']==3 and restored['active']
    assert f.db.product_bom_versions.find_one({'_id':'1:1'})['definition']==f.db.product_bom_versions.find_one({'_id':'1:3'})['definition']


@pytest.mark.parametrize('case',['zero','cycle','duplicate','bad_unit','bad_operation'])
def test_invalid_bom_is_rejected(case):
    body=product_bom.seed('1')
    if case=='zero':body['lines'][0]['per_unit']='0'
    if case=='cycle':body['lines'][0]['raw_materials']=[dict(code='door',name='门体',uom='件',per_unit='1')]
    if case=='duplicate':body['lines'].append(copy.deepcopy(body['lines'][0]))
    if case=='bad_unit':body['lines'][0]['uom']=''
    if case=='bad_operation':body['lines'][0]['assembly_operation']=999
    with pytest.raises(ValueError):product_bom.validate(body,'1')


def test_bom_api_versions_and_purchased_only_product_can_schedule(foundation,monkeypatch,tmp_path):
    from fastapi import FastAPI
    from fastapi.testclient import TestClient
    from metaforge.services.order_flow_api import install
    from metaforge.operations import history
    f=foundation;origin=datetime.now(timezone.utc)+timedelta(days=1);make_orders(f,origin)
    product(f)
    monkeypatch.setattr(order_flow,'service',lambda:f)
    monkeypatch.setattr(history,'DIRECTORY',tmp_path/'history')
    app=FastAPI();install(app)
    with TestClient(app) as client:
        data=client.get('/api/order-flow/product-boms/1').json()
        assert data['revision']==0 and f.db.product_bom_catalog.count_documents({})==0
        for row in data['lines']:
            row['kind']='buy';row['site']='测试供应商';row['raw_materials']=[]
        data['name']='API维护产品'
        response=client.put('/api/order-flow/product-boms/1',json=data)
        assert response.status_code==200,response.text
        data=response.json()
        assert data['revision']==1
        assert f.db.legacy_supply_productinf.find_one({'product_id':'1'})['product_name']==data['name']
        assert client.put('/api/order-flow/product-boms/1',json={**data,'revision':0}).status_code==422
        assert client.request('DELETE','/api/order-flow/product-boms/1',json={'revision':1}).status_code==200
        assert client.get('/api/order-flow/product-boms/1').json()['active'] is False
        data['revision']=2
        assert client.put('/api/order-flow/product-boms/1',json=data).json()['revision']==3
        assert client.get('/api/order-flow/product-boms/missing').status_code==422
    p=order_flow.from_supply(['1001','1002'],origin,[dict(order_ids=['1001','1002'],production_start_h=0,production_end_h=10,dispatch_start_h=10,return_end_h=18)],f=f)
    p=f.db.order_flow_programs.find_one({'_id':p['_id']})
    assert order_stages.associate_production(f,p)==[]
    assert order_stages.states(f,p)['production']==dict(status='ready',completed=1,total=1,required=False)
    requirements=order_stages.requirements(f,p)
    result=order_stages.schedule_assembly(f,p,requirements['operations'])
    assert result['stages']['assembly']['status']=='ready'
