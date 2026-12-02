from bson import ObjectId
from fastapi import FastAPI
from fastapi.testclient import TestClient
from test_mongo_integration import foundation
from metaforge.services import history_management,order_flow,plan_store,supply_history,assembly_history
from metaforge.operations import history


def test_deletion_hides_records_preserves_referenced_snapshots_and_is_idempotent(foundation,monkeypatch):
    f=foundation;oid=ObjectId()
    f.db.work_orders.insert_one(dict(_id=oid,plan_name='keep snapshot',jobs=[]))
    inputs=dict(orders=[dict(order_id='O',items=[dict(quantity=1)])],origin_at='2026-12-01T08:00+08:00')
    supply_history.save(inputs,[dict(id=1,cost=1,penalty_minutes=0)],1,key='supply',database=f.db)
    payload=dict(episodes=[],units=1)
    assembly_history.save(f.db,dict(id='assembly',name='snapshot',created_at='2026-12-01',version=history.fingerprint(payload)),payload)
    monkeypatch.setattr(plan_store,'_coll',f.db.work_orders)
    monkeypatch.setattr(order_flow,'service',lambda:f)
    app=FastAPI();from metaforge.services.order_flow_api import install;install(app)
    with TestClient(app) as client:
        for module,key in [('production',str(oid)),('supply','supply'),('assembly','assembly')]:
            assert client.delete(f'/api/data-center/{module}/{key}').status_code==200
            assert client.delete(f'/api/data-center/{module}/{key}').status_code==200
        assert client.delete('/api/data-center/production/not-an-object-id').status_code==422
    assert plan_store.list_plans()[0]==[]
    assert supply_history.catalog(database=f.db)['total']==0
    assert assembly_history.catalog(f.db)==[]
    assert plan_store.get_plan(str(oid))[0]['plan_name']=='keep snapshot'
    assert supply_history.detail('supply',database=f.db)['payload']==inputs|dict(solutions=[dict(id=1,cost=1,penalty_minutes=0)],selected_solution_id=1,provenance='calculation')
    assert assembly_history.read(f.db,'assembly')['payload']==payload


def test_delivery_deletion_removes_native_and_projection_but_keeps_frozen_files(tmp_path,monkeypatch):
    monkeypatch.setattr(history,'DIRECTORY',tmp_path)
    history.save_record('delivery','native',{'units':1},key='native')
    history.save_record('delivery','projection',{'units':1},key='projection',metadata={'native_history_id':'native'})
    history_management.delete(None,'delivery','projection')
    assert history.records('delivery')==[]
    assert history.read_record('delivery','native')['payload']=={'units':1}
    assert history.read_record('delivery','projection')['deleted_at']


def test_corrupt_legacy_payload_can_be_removed_without_breaking_other_history(tmp_path,monkeypatch):
    monkeypatch.setattr(history,'DIRECTORY',tmp_path)
    history.save_record('delivery','old',{'units':1},key='old',metadata={'native_history_id':'missing'})
    (history.record_dir('delivery','old')/'payload.json').write_text('{}',encoding='utf-8')
    history_management.delete(None,'delivery','old')
    assert history.records('delivery')==[]
