"""A new ordinary order, not a preassembled chain_config fixture."""
from datetime import datetime, timedelta, timezone

import pytest

from metaforge.data_foundation.domain import (BomCreate, ChainCommand, RoutingCreate, OrderCreate,
    SupplyUpdate, SolveCommand, PublishCommand, DeliveryConfigure, BaselineCommand)
from metaforge.data_foundation.models import MaterialCreate, ResourceCreate, SiteCreate
from metaforge.data_foundation.errors import FoundationError
from test_mongo_integration import foundation, dataset


def new_chain(f):
    dataset(f)
    ds = "sim_a"
    start = datetime(2027, 1, 1, tzinfo=timezone.utc)
    sites = {}
    for code, kind in [("factory_a", "factory"), ("factory_b", "factory"), ("supplier", "supplier"), ("assembly", "assembly"), ("customer", "customer")]:
        sites[code] = f.create_master("sites", SiteCreate(request_id="site_" + code, reason="test", dataset_id=ds,
            code=code, name=code, kind=kind), "test_actor")["_id"]
    materials = {}
    for code in ["part_a", "part_b", "buy", "fridge"]:
        materials[code] = f.create_master("materials", MaterialCreate(request_id="mat_" + code, reason="test", dataset_id=ds,
            code=code, name=code, kind="finished" if code == "fridge" else "part", spec=code, uom="台" if code == "fridge" else "件", discrete=True), "test_actor")["_id"]
    resources = {}
    for code, kind, site, capabilities in [("m_a", "machine", "factory_a", ["make_a"]), ("m_b", "machine", "factory_b", ["make_b"]),
        ("station", "station", "assembly", ["asm_0"]), ("v_a", "vehicle", "factory_a", []), ("v_b", "vehicle", "factory_b", []),
        ("v_buy", "vehicle", "supplier", []), ("v_out", "vehicle", "assembly", [])]:
        resources[code] = f.create_master("resources", ResourceCreate(request_id="res_" + code, reason="test", dataset_id=ds,
            code=code, name=code, kind=kind, site_id=sites[site], physical_identity="physical_" + code,
            capabilities=capabilities, capacity="10", capacity_uom="台" if code == "v_out" else "件",
            working_windows=[(start, start + timedelta(days=28))]), "test_actor")["_id"]
    routings = {}
    for code, material, site, stage, op, resource in [("rt_a", "part_a", "factory_a", "production", "make_a", "m_a"),
        ("rt_b", "part_b", "factory_b", "production", "make_b", "m_b"), ("rt_asm", "fridge", "assembly", "assembly", "asm_0", "station")]:
        routings[code] = f.workflow.create_routing(RoutingCreate(request_id=code, reason="test", dataset_id=ds,
            code=code, name=code, material_id=materials[material], site_id=sites[site], stage=stage,
            operations=[{"id": op, "name": op, "resources": [resources[resource]], "seconds": 60}]), "test_actor")["_id"]
    bom = f.workflow.create_bom(BomCreate(request_id="bom_1", reason="test", dataset_id=ds, code="FRIDGE", name="fridge bom",
        product_id=materials["fridge"], assembly_site_id=sites["assembly"], assembly_routing_id=routings["rt_asm"],
        lines=[{"id": code, "material_id": materials[code], "per_unit": "1", "uom": "件", "consume_operation_id": "asm_0",
                "sources": [{"kind": "buy" if code == "buy" else "make", "site_id": sites[site], "per_unit": "1", "routing_id": routing}]}
            for code, site, routing in [("part_a", "factory_a", routings["rt_a"]), ("part_b", "factory_b", routings["rt_b"]), ("buy", "supplier", None)]]), "test_actor")
    order = f.workflow.create_order(OrderCreate(request_id="order_1", reason="test", dataset_id=ds, code="SO-NEW", name="ordinary new order",
        start_at=start, days=7, lines=[{"product_id": materials["fridge"], "quantity": "5", "uom": "台", "bom_id": bom["_id"],
            "destination_site_id": sites["customer"], "window_start": start + timedelta(hours=2), "window_end": start + timedelta(days=2),
            "due_at": start + timedelta(days=2)}]), "test_actor")
    return order, sites, resources, start


def command(f, chain_id, cls, req, **body):
    chain = f.workflow.get("chains", "sim_a", chain_id)
    return cls(request_id=req, reason="test", dataset_id="sim_a", chain_id=chain_id, expected_revision=chain["revision"], **body)


def prepare_supplies(f, chain_id, resources, start):
    detail = f.workflow.snapshot("sim_a", chain_id)
    for index, supply in enumerate(detail["work_orders"] + detail["purchase_orders"]):
        name = {"part_a": "v_a", "part_b": "v_b", "buy": "v_buy"}[supply["name"]]
        f.workflow.update_supply(command(f, chain_id, SupplyUpdate, f"supply_{index}", supply_id=supply["_id"],
            ready_at=start + timedelta(seconds=1000 if supply["_id"].startswith("po_") else 0),
            vehicle_id=resources[name], travel_seconds=120, loading_seconds=30, unloading_seconds=30), "test_actor")


def solve_publish(f, chain_id, module):
    result = f.workflow.calculate(command(f, chain_id, SolveCommand, "solve_" + module, module=module,
                                         algorithm="ts" if module == "production" else "original"), "test_actor")
    f.workflow.publish(command(f, chain_id, PublishCommand, "publish_" + module, revision_id=result["revision_id"]), "test_actor")
    return result


def complete_chain(f):
    order, sites, resources, start = new_chain(f)
    chain_id = order["_id"]
    f.workflow.expand(command(f, chain_id, ChainCommand, "expand"), "test_actor")
    prepare_supplies(f, chain_id, resources, start)
    solve_publish(f, chain_id, "production")
    solve_publish(f, chain_id, "assembly")
    f.workflow.configure_delivery(command(f, chain_id, DeliveryConfigure, "delivery_config", vehicle_ids=[resources["v_out"]],
        warehouse_site_id=sites["assembly"], loading_seconds=60,
        travel_seconds={sites["assembly"] + "|" + sites["customer"]: 600, sites["customer"] + "|" + sites["assembly"]: 600}), "test_actor")
    solve_publish(f, chain_id, "delivery")
    return chain_id


def test_ordinary_order_to_validated_baseline_and_complete_execution(foundation):
    from metaforge.operations.models import new_state
    from metaforge.operations.runtime import advance
    chain_id = complete_chain(foundation)
    preview = foundation.workflow.baseline_preview("sim_a", chain_id)
    assert preview["can_activate"]
    baseline = foundation.workflow.create_baseline(command(foundation, chain_id, BaselineCommand, "baseline", preview_id=preview["preview_id"]), "test_actor")
    assert baseline["baseline_id"]
    plan = preview["plan"]
    state, _ = advance(new_state(plan, plan["start_at"]), max(r["end_at"] for r in plan["schedule"]) + 1)
    assert all(t["status"] == "completed" for t in state["tasks"].values())
    assert all(q >= 0 for q in state["inventory"].values())
    assert sum(t["quantity"] for t in plan["tasks"] if t["kind"] == "delivery") == 5
    assert foundation.db.df_work_orders.count_documents({}) == 2
    assert foundation.db.df_purchase_orders.count_documents({}) == 1
    from metaforge.data_foundation.domain import RunPrepare
    from metaforge.data_foundation.execution import prepare_run, prepared_plan, project_snapshot
    prepared = prepare_run(foundation, RunPrepare(request_id="prepare_run", reason="test", dataset_id="sim_a",
        baseline_id=baseline["baseline_id"], start_at=datetime.now(timezone.utc) + timedelta(minutes=15)), "test_actor")
    cloned = prepared_plan(foundation, prepared["prepared_id"])
    assert prepared_plan(foundation, prepared['prepared_id'], 'claim_a')
    assert prepared_plan(foundation, prepared['prepared_id'], 'claim_a')
    with pytest.raises(FoundationError):
        prepared_plan(foundation, prepared['prepared_id'], 'claim_b')
    assert cloned["dataset_id"] != "sim_a"
    resource = foundation.db.df_resources.find_one({'dataset_id': prepared['dataset_id']})
    assert resource['working_windows'][0][0].timestamp() == pytest.approx(cloned['start_at'], abs=.002)
    assert set(t["id"] for t in cloned["tasks"]).isdisjoint(t["id"] for t in plan["tasks"])
    runtime, _ = advance(new_state(cloned, cloned["start_at"]), max(r["end_at"] for r in cloned["schedule"]) + 1)
    runtime["version"] = 2
    head = {"_id": "active", "state_id": "owned_snapshot", "version": 2}
    foundation.db.operations_heads.insert_one(head)
    project_snapshot(foundation, runtime, head)
    count = foundation.db.df_inventory_ledger.count_documents({})
    assert count > 10
    assert set(foundation.db.df_inventory_ledger.distinct("reason")) >= {"supply_received", "task_consumed", "task_output"}
    project_snapshot(foundation, runtime, head)
    assert foundation.db.df_inventory_ledger.count_documents({}) == count
    assert foundation.db.df_execution_projections.find_one()["state_version"] == 2
    with pytest.raises(FoundationError) as error:
        foundation._check_writable(prepared['dataset_id'])
    assert error.value.code == 'RUN_DATASET_IMMUTABLE'

    # Exercise the actual operations command router without touching the user's
    # active MongoDB head: the owner uses its normal isolated MemoryStore.
    import asyncio
    from fastapi import FastAPI
    from fastapi.testclient import TestClient
    from metaforge.operations.service import OperationsService
    from metaforge.operations.store import MemoryStore
    from metaforge.operations.api import create_router
    owned = OperationsService(MemoryStore(), enabled=True)
    async def loader(key, cid):
        return prepared_plan(foundation, key, cid)
    async def reloader(seed, start, cid):
        new = prepare_run(foundation, RunPrepare(request_id='reload_'+cid, reason='test', dataset_id='sim_a',
            baseline_id=baseline['baseline_id'], start_at=datetime.fromtimestamp(start, timezone.utc)), 'test_actor')
        return prepared_plan(foundation, new['prepared_id'])
    owned.foundation_loader, owned.foundation_reloader = loader, reloader
    app = FastAPI(); app.include_router(create_router(owned))
    client = TestClient(app)
    next_prepared = prepare_run(foundation, RunPrepare(request_id='prepare_for_api', reason='test', dataset_id='sim_a',
        baseline_id=baseline['baseline_id'], start_at=datetime.now(timezone.utc)+timedelta(minutes=15)), 'test_actor')
    response = client.post('/api/operations-tools/plans/activate', json={'request_id':'activate_owned', 'source':'foundation', 'prepared_id':next_prepared['prepared_id']})
    assert response.status_code in (200,202)
    asyncio.run(owned.step())
    active = client.get('/api/operations-tools/current').json()['instance']
    assert active['plan']['dataset_id'] == next_prepared['dataset_id']
    client.post('/api/operations-tools/cases/reload',json={'request_id':'reload_owned','run_id':active['run_id'],'confirmed':True})
    asyncio.run(owned.step())
    reloaded = client.get('/api/operations-tools/current').json()['instance']
    assert reloaded['run_id'] != active['run_id']
    assert reloaded['plan']['dataset_id'] != active['plan']['dataset_id']


def test_double_expansion_never_duplicates_demand(foundation):
    order, *_ = new_chain(foundation)
    first = command(foundation, order["_id"], ChainCommand, "expand")
    result = foundation.workflow.expand(first, "test_actor")
    assert foundation.workflow.expand(first, "test_actor") == result
    with pytest.raises(FoundationError):
        foundation.workflow.expand(command(foundation, order["_id"], ChainCommand, "expand_again"), "test_actor")
    assert foundation.db.df_work_orders.count_documents({}) == 2


def test_confirmed_orders_freeze_bom_revision_and_old_plans_show_stale(foundation):
    from metaforge.data_foundation.domain import BomUpdate
    order, *_ = new_chain(foundation)
    bom = foundation.db.df_boms.find_one()
    body = {k: bom[k] for k in ('code', 'name', 'product_id', 'assembly_site_id', 'assembly_routing_id', 'lines')}
    from metaforge.data_foundation.repository import json_value
    body = json_value(body)
    body['lines'][0]['per_unit'] = '2'
    body['lines'][0]['sources'][0]['per_unit'] = '2'
    foundation.workflow.create_bom(BomUpdate(request_id='bom_revision_2', reason='test', dataset_id='sim_a',
        expected_revision=1, **body), 'test_actor', bom['_id'])
    foundation.workflow.expand(command(foundation, order['_id'], ChainCommand, 'expand'), 'test_actor')
    assert foundation.db.df_work_orders.find_one({'name':'part_a'})['quantity'].to_decimal() == 5
    assert foundation.db.df_master_revisions.count_documents({}) == 1
    result = foundation.workflow.calculate(command(foundation, order['_id'], SolveCommand, 'solve', module='production', algorithm='ts'), 'test_actor')
    snapshot = foundation.workflow.detail('sim_a', order['_id'])
    assert not snapshot['plan_revisions'][0]['stale']
    foundation.db.df_resources.update_one({'kind':'machine'}, {'$inc':{'revision':1}})
    snapshot = foundation.workflow.detail('sim_a', order['_id'])
    assert snapshot['plan_revisions'][0]['stale']
    with pytest.raises(FoundationError):
        foundation.workflow.publish(command(foundation, order['_id'], PublishCommand, 'publish_stale', revision_id=result['revision_id']), 'test_actor')

