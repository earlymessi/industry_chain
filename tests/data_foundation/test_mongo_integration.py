"""Use an isolated replica set URI; never changes the application's database."""
import os
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timedelta, timezone
from uuid import uuid4

import pytest

from metaforge.data_foundation.config import FoundationConfig, topology_capabilities
from metaforge.data_foundation.errors import FoundationError
from metaforge.data_foundation.indexes import ensure_indexes
from metaforge.data_foundation.models import DatasetCreate, MaterialCreate, ResourceCreate, SiteCreate
from metaforge.data_foundation.outbox import deliver_one
from metaforge.data_foundation.service import FoundationService


@pytest.fixture
def foundation(tmp_path,request):
    uri = os.environ.get("DF_TEST_MONGO_URI")
    if not uri:
        pytest.skip("设置DF_TEST_MONGO_URI运行隔离MongoDB事务集成测试")
    stores=getattr(request.session,'_foundation_test_stores',None)
    if stores is None:
        stores={};request.session._foundation_test_stores=stores
    if uri not in stores:
        database = "metaforge_df_test_" + uuid4().hex
        config = FoundationConfig(mongo_url=uri, database=database, mode="shadow")
        owner=config.sync_client()
        if not topology_capabilities(owner.admin.command('hello'))['transactions_supported']:
            owner.close();pytest.fail('DF_TEST_MONGO_URI必须指向支持事务的专用测试实例')
        ensure_indexes(owner[database])
        stores[uri]=(config,owner)
        def cleanup():
            assert database.startswith('metaforge_df_test_') and len(database)==50
            owner.drop_database(database);owner.close()
        request.session.addfinalizer(cleanup)
    config,owner=stores[uri]
    database=config.database
    assert database.startswith('metaforge_df_test_') and len(database)==50
    # Preserve indexes between tests; clearing only this session-owned database
    # keeps data isolated without hundreds of concurrent index-drop operations.
    for collection in owner[database].list_collection_names():
        if not collection.startswith('system.'):
            owner[database][collection].delete_many({})
    client = config.sync_client()
    try:
        if not topology_capabilities(client.admin.command("hello"))["transactions_supported"]:
            pytest.fail("DF_TEST_MONGO_URI必须指向支持事务的专用测试实例")
        ensure_indexes(client[database])
        service = FoundationService(config, client)
        service.artifact_root = tmp_path / "artifacts"
        yield service
    finally:
        client.close()


def dataset(service, suffix="a"):
    return service.create_dataset(DatasetCreate(request_id="dataset_" + suffix, reason="test",
        dataset_id="sim_" + suffix, mode="simulation", name="case " + suffix), "test_actor")


def material(dataset_id="sim_a", request_id="material_1", code="PART-A", **extra):
    return MaterialCreate(request_id=request_id, reason="test", dataset_id=dataset_id,
                          code=code, name="part", kind="part", spec="A", uom="件", discrete=True, **extra)


def test_command_idempotency_and_atomic_audit_outbox(foundation):
    dataset(foundation)
    command = material()
    first = foundation.create_master("materials", command, "test_actor")
    assert foundation.create_master("materials", command, "test_actor") == first
    assert foundation.db.df_materials.count_documents({}) == 1
    assert foundation.db.df_outbox.count_documents({}) == 2
    assert foundation.db.df_audit_logs.count_documents({}) == 2
    assert foundation.db.df_commands.count_documents({}) == 2
    with pytest.raises(FoundationError) as conflict:
        foundation.create_master("materials", material(code="OTHER"), "test_actor")
    assert conflict.value.code == "IDEMPOTENCY_CONFLICT"


def test_transaction_rolls_back_mutation_and_command_on_failure(foundation, monkeypatch):
    dataset(foundation)
    from pymongo.synchronous.collection import Collection
    original = Collection.insert_one

    def fail_outbox(collection, *args, **kwargs):
        if collection.name == "df_outbox":
            raise RuntimeError("injected before commit")
        return original(collection, *args, **kwargs)

    monkeypatch.setattr(Collection, "insert_one", fail_outbox)
    with pytest.raises(RuntimeError):
        foundation.create_master("materials", material(), "test_actor")
    assert foundation.db.df_materials.count_documents({}) == 0
    assert foundation.db.df_commands.count_documents({}) == 1
    assert foundation.db.df_audit_logs.count_documents({}) == 1


def test_concurrent_identical_commands_create_one_object(foundation):
    dataset(foundation)
    with ThreadPoolExecutor(max_workers=4) as pool:
        results = list(pool.map(lambda _: foundation.create_master("materials", material(), "test_actor"), range(4)))
    assert len({r["_id"] for r in results}) == 1
    assert foundation.db.df_materials.count_documents({}) == 1


def test_cross_dataset_resources_are_rejected_and_queries_isolated(foundation):
    dataset(foundation, "a")
    dataset(foundation, "b")
    site = foundation.create_master("sites", SiteCreate(request_id="site_1", reason="test", dataset_id="sim_a",
        code="A", name="factory", kind="factory"), "test_actor")
    command = ResourceCreate(request_id="res_1", reason="test", dataset_id="sim_b", code="M0", name="machine",
        kind="machine", site_id=site["_id"], physical_identity="physical_a")
    with pytest.raises(FoundationError) as error:
        foundation.create_master("resources", command, "test_actor")
    assert error.value.code == "SITE_NOT_FOUND"
    foundation.create_master("materials", material(), "test_actor")
    assert foundation.repository.list("materials", "sim_b")["items"] == []


def test_duplicate_resource_identity_cannot_create_extra_capacity(foundation):
    dataset(foundation)
    site = foundation.create_master("sites", SiteCreate(request_id="site_1", reason="test", dataset_id="sim_a",
        code="A", name="factory", kind="factory"), "test_actor")
    def command(req, code):
        return ResourceCreate(request_id=req, reason="test", dataset_id="sim_a", code=code, name="machine",
            kind="machine", site_id=site["_id"], physical_identity="physical_a")
    foundation.create_master("resources", command("res_1", "M0"), "test_actor")
    with pytest.raises(FoundationError):
        foundation.create_master("resources", command("res_2", "M1"), "test_actor")
    assert foundation.db.df_resources.count_documents({}) == 1


def test_outbox_retry_and_expired_lease(foundation):
    dataset(foundation)
    events = foundation.db.df_outbox
    now = datetime.now(timezone.utc)
    def fail(event):
        raise RuntimeError("mongodb://secret@host")
    assert deliver_one(events, fail, now=now)
    row = events.find_one()
    assert row["status"] == "pending"
    assert "secret" not in str(row)
    assert not deliver_one(events, lambda _: None, now=now)
    assert deliver_one(events, lambda _: None, now=now + timedelta(seconds=10))
    assert events.find_one()["status"] == "sent"
    events.update_one({}, {"$set": {"status": "processing", "lease_until": now - timedelta(seconds=1), "lease_token": "old"}})
    assert deliver_one(events, lambda _: None, now=now)
    assert events.find_one()["status"] == "sent"


def test_pagination_and_dataset_filter(foundation):
    dataset(foundation)
    for i in range(3):
        foundation.create_master("materials", material(request_id=f"m_{i}", code=f"P{i}"), "test_actor")
    page = foundation.repository.list("materials", "sim_a", limit=2)
    next_page = foundation.repository.list("materials", "sim_a", limit=2, after=page["next_cursor"])
    assert len(page["items"]) == 2
    assert len(next_page["items"]) == 1
    assert next_page["next_cursor"] is None


def test_stale_outbox_worker_cannot_ack_a_new_lease(foundation):
    dataset(foundation)
    events = foundation.db.df_outbox
    def replaced(event):
        events.update_one({"_id": event["_id"]}, {"$set": {"lease_token": "replacement_worker"}})
    assert deliver_one(events, replaced)
    row = events.find_one()
    assert row["status"] == "processing"
    assert row["lease_token"] == "replacement_worker"


def test_unified_flag_never_allows_live_dataset_without_feedback(foundation):
    config = FoundationConfig(mongo_url=foundation.config.mongo_url, database=foundation.config.database, mode="unified")
    service = FoundationService(config, foundation.client)
    assert service.health()["unified_ready"] is True
    with pytest.raises(FoundationError):
        service._check_writable("live")


def test_actual_http_commands_and_dataset_queries(foundation):
    from fastapi import FastAPI
    from fastapi.testclient import TestClient
    from metaforge.data_foundation.api import create_router, local_actor
    app = FastAPI()
    app.include_router(create_router(foundation))
    app.dependency_overrides[local_actor] = lambda: "test_actor"
    client = TestClient(app)
    root = "/api/data-foundation/v1"
    body = {"request_id": "dataset_http", "reason": "test", "dataset_id": "sim_http", "mode": "simulation", "name": "test"}
    first = client.post(root + "/datasets", json=body)
    assert first.status_code == 201
    assert client.post(root + "/datasets", json=body).json() == first.json()
    saved = client.post(root + "/master-data/materials", json=material(dataset_id="sim_http").model_dump(mode="json"))
    assert saved.status_code == 201
    assert client.get(root + "/master-data/materials", params={"dataset_id": "sim_http"}).json()["items"][0]["_id"] == saved.json()["_id"]
    assert client.get(root + "/commands/material_1", params={"dataset_id": "sim_http"}).json()["status"] == "done"
    assert client.get(root + "/commands/material_1", params={"dataset_id": "sim_other"}).status_code == 404

