import os
from datetime import datetime, timedelta, timezone

import pytest
from pymongo import MongoClient

from metaforge.data_foundation.catalog import import_catalog
from metaforge.data_foundation.domain import CatalogImport, OrderCreate, ChainCommand, SolveCommand, PublishCommand, DeliveryConfigure
from test_mongo_integration import foundation, dataset
from test_workflow import command


@pytest.mark.skipif(not os.getenv("DF_NATIVE_SOURCE_URI"), reason="设置DF_NATIVE_SOURCE_URI验证现有原工艺适配")
@pytest.mark.parametrize('case,days,window_day,min_span', [
    ('chain-demo-normal',7,1,0), ('chain-demo-supply',7,6,5), ('chain-demo-transport',28,24,20)])
def test_existing_native_catalog_is_imported_as_master_data_not_a_prebuilt_order(foundation, case, days, window_day, min_span):
    source = MongoClient(os.environ["DF_NATIVE_SOURCE_URI"])
    try:
        db = source[os.environ.get("DF_NATIVE_SOURCE_DB", "metaforge_mes")]
        for name in ("work_orders", "machines_layout", "materials_inventory"):
            rows = list(db[name].find())
            if rows:
                foundation.db[name].insert_many(rows)
    finally:
        source.close()
    dataset(foundation)
    imported = import_catalog(foundation, CatalogImport(request_id="catalog", reason="test", dataset_id="sim_a", case_id=case), "test_actor", case)
    assert imported["counts"]["boms"] == 1
    assert imported["counts"]["routings"] == 3
    assert foundation.db.df_orders.count_documents({}) == 0
    start = datetime.now(timezone.utc) + timedelta(minutes=20)
    order = foundation.workflow.create_order(OrderCreate(request_id="ordinary_order", reason="test", dataset_id="sim_a",
        code="SO-ORDINARY", name="原主数据的新订单", start_at=start, days=days,
        lines=[{"product_id": imported["product_id"], "bom_id": imported["bom_id"], "quantity": qty, "uom": "台",
            "destination_site_id": site, "window_start": start + timedelta(days=window_day),
            "window_end": start + timedelta(days=window_day+1), "due_at": start + timedelta(days=window_day+1)}
               for qty, site in zip(('2','3'), imported['customer_site_ids'])]), "test_actor")
    chain_id = order["_id"]
    foundation.workflow.expand(command(foundation, chain_id, ChainCommand, "expand"), "test_actor")
    state = foundation.workflow.snapshot("sim_a", chain_id)
    assert len(state["work_orders"]) == 2 and len(state["purchase_orders"]) == 10
    for module in ("production", "assembly"):
        native_options = {}
        if case == 'chain-demo-normal' and module == 'production':
            import json
            from metaforge.operations.baselines import dataset_root
            definition = json.loads((dataset_root(case)/'definition.json').read_text(encoding='utf-8'))
            sites = {s['code']:s['_id'] for s in state['sites']}
            mappings = {'job:'+str(f['job_indices'][0]):next(w['_id'] for w in state['work_orders'] if w['site_id']==sites[f['factory_id']])
                        for f in definition['factories']}
            native_options = {'history_id':definition['production_plan_id'], 'mapping_confirmed':True,
                              'source_mapping':mappings, 'time_unit':definition['time_unit'],
                              'solver_params':{'solver_id':definition['solver_id']}}
        result = foundation.workflow.calculate(command(foundation, chain_id, SolveCommand, "solve_" + module,
            module=module, algorithm=('saved_production' if native_options else 'ts') if module == 'production' else 'original',
            **native_options), "test_actor")
        foundation.workflow.publish(command(foundation, chain_id, PublishCommand, "publish_" + module,
            revision_id=result["revision_id"]), "test_actor")
    foundation.workflow.configure_delivery(command(foundation, chain_id, DeliveryConfigure, 'delivery_config',
        vehicle_ids=imported['delivery_vehicle_ids'], warehouse_site_id=imported['assembly_site_id'],
        loading_seconds=900, travel_seconds=imported['delivery_roads']), 'test_actor')
    result = foundation.workflow.calculate(command(foundation, chain_id, SolveCommand, 'solve_delivery', module='delivery', algorithm='original'), 'test_actor')
    foundation.workflow.publish(command(foundation, chain_id, PublishCommand, 'publish_delivery', revision_id=result['revision_id']), 'test_actor')
    preview = foundation.workflow.baseline_preview('sim_a', chain_id)
    assert preview['can_activate']
    plan = preview['plan']
    assert len(plan['tasks']) == 64
    assert (max(r['end_at'] for r in plan['schedule'])-plan['start_at'])/86400 > min_span
    from metaforge.operations.models import new_state
    from metaforge.operations.runtime import advance
    state, _ = advance(new_state(plan, plan['start_at']), max(r['end_at'] for r in plan['schedule'])+1)
    assert all(t['status']=='completed' for t in state['tasks'].values())
    assert sum(t['quantity'] for t in plan['tasks'] if t['kind']=='delivery') == 5
    assert all(q>=0 for q in state['inventory'].values())
    if case == 'chain-demo-normal':
        from bson import ObjectId
        from metaforge.data_foundation.errors import FoundationError
        foundation.db.work_orders.update_one({'_id':ObjectId(definition['production_plan_id'])}, {'$set':{'plan_name':'changed source'}})
        assert all(r['stale'] for r in foundation.workflow.detail('sim_a',chain_id)['plan_revisions'])
        with pytest.raises(FoundationError, match='来源'):
            foundation.workflow.baseline_preview('sim_a',chain_id)
