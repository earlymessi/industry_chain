import copy
import pytest
from test_mongo_integration import foundation
from test_order_stages import make_program,save_production
from metaforge.services import order_flow,order_stages,assembly_materials


def test_supply_edits_keep_bom_demand_and_production_and_block_shortage(foundation):
    f=foundation;p=make_program(f)
    p=save_production(f,f.db.order_flow_programs.find_one({'_id':p['_id']}))
    before=f.workflow.snapshot(p['dataset_id'],p['chain_ids'][0])
    inputs=assembly_materials.composition(f,p)
    purchase=next(row for row in inputs['parts'] if row['kind']=='buy')
    required=purchase['quantity'];purchase['available_quantity']=required-1
    result=assembly_materials.save_composition(f,p,inputs['parts'])
    row=next(r for r in result['parts'] if r['id']==purchase['id'])
    assert row['quantity']==required and row['shortage']==1
    after=f.workflow.snapshot(p['dataset_id'],p['chain_ids'][0])
    assert after['chain']['published']['production']==before['chain']['published']['production']
    assert [r['quantity'] for r in after['purchase_orders']]==[r['quantity'] for r in before['purchase_orders']]
    assert [r['transport']['vehicle_id'] for r in after['purchase_orders']]==[r['transport']['vehicle_id'] for r in before['purchase_orders']]
    with pytest.raises(ValueError,match='供给不足'):
        order_stages.schedule_assembly(f,p,order_stages.requirements(f,p)['operations'])
    purchase['available_quantity']=required
    assembly_materials.save_composition(f,p,inputs['parts'])
    assembly_materials.check_supply(f,p)


def test_material_rows_cannot_silently_delete_order_demand(foundation):
    f=foundation;p=make_program(f);p=f.db.order_flow_programs.find_one({'_id':p['_id']})
    rows=assembly_materials.composition(f,p)['parts']
    before=f.db.order_flow_programs.find_one({'_id':p['_id']})
    with pytest.raises(ValueError):assembly_materials.save_composition(f,p,rows[:-1])
    assert f.db.order_flow_programs.find_one({'_id':p['_id']})==before


def test_invalid_second_batch_arrival_rolls_back_all_supply_edits(foundation):
    from datetime import datetime,timedelta,timezone
    from test_order_flow import make_orders
    f=foundation;origin=datetime.now(timezone.utc)+timedelta(days=1);make_orders(f,origin)
    p=order_flow.from_supply(['1001','1002'],origin,[dict(order_ids=[oid],production_start_h=0,production_end_h=10,dispatch_start_h=10,return_end_h=18) for oid in ['1001','1002']],f=f)
    p=f.db.order_flow_programs.find_one({'_id':p['_id']})
    before=list(f.db.df_purchase_orders.find().sort('_id',1));chains=list(f.db.df_chains.find().sort('_id',1))
    parts=assembly_materials.composition(f,p)['parts']
    late=next(row for row in parts if row['chain_id']==p['chain_ids'][1] and row['kind']=='buy')
    late['arrival_at']=origin.isoformat()
    with pytest.raises(ValueError,match='到货过早'):assembly_materials.save_composition(f,p,parts)
    assert list(f.db.df_purchase_orders.find().sort('_id',1))==before
    assert list(f.db.df_chains.find().sort('_id',1))==chains
