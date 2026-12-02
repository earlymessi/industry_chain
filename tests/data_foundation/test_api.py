from unittest.mock import MagicMock

from fastapi import FastAPI
from fastapi.testclient import TestClient
from pymongo.errors import ServerSelectionTimeoutError

from metaforge.data_foundation.api import create_router, local_actor
from metaforge.data_foundation.config import FoundationConfig
from metaforge.data_foundation.service import FoundationService


def make_app(service):
    app = FastAPI()
    app.include_router(create_router(service))
    return app


def test_health_never_returns_authenticated_driver_errors():
    client = MagicMock()
    client.admin.command.side_effect = ServerSelectionTimeoutError("mongodb://user:secret@host")
    service = FoundationService(FoundationConfig(), client)
    result = TestClient(make_app(service)).get("/api/data-foundation/v1/health")
    assert result.status_code == 200
    assert result.json()["connected"] is False
    assert "secret" not in result.text


def test_legacy_mode_blocks_mutation_before_any_database_write():
    db_client = MagicMock()
    service = FoundationService(FoundationConfig(), db_client)
    app = make_app(service)
    app.dependency_overrides[local_actor] = lambda: "test_operator"
    response = TestClient(app).post("/api/data-foundation/v1/datasets", json={
        "request_id": "req_1", "reason": "test", "dataset_id": "sim_test", "mode": "simulation", "name": "test"})
    assert response.status_code == 503
    assert response.json()["detail"]["code"] == "MODE_READ_ONLY"
    db_client.start_session.assert_not_called()


def test_unknown_client_cannot_claim_an_operator_or_spoof_forwarded_ip():
    service = MagicMock()
    response = TestClient(make_app(service)).post("/api/data-foundation/v1/datasets",
        headers={"X-Forwarded-For": "127.0.0.1"}, json={"request_id": "req_1", "reason": "test",
        "dataset_id": "sim_test", "mode": "simulation", "name": "test"})
    assert response.status_code == 403
    service.create_dataset.assert_not_called()


def test_list_requires_dataset_and_rejects_raw_mongo_filters():
    service = MagicMock()
    client = TestClient(make_app(service))
    path = "/api/data-foundation/v1/master-data/materials"
    assert client.get(path).status_code == 422
    assert client.get(path, params={"dataset_id": "{\"$ne\":null}"}).status_code == 422
    assert client.get(path, params={"dataset_id": "sim_test", "limit": 201}).status_code == 422
    service.repository.list.assert_not_called()


def test_service_reopens_owned_client_after_shutdown(monkeypatch):
    first = MagicMock()
    second = MagicMock()
    monkeypatch.setattr(FoundationConfig, "sync_client", lambda self: second)
    service = FoundationService(FoundationConfig(), first)
    service.close()
    service.close()
    first.close.assert_called_once()
    service.open()
    assert service.client is second
    assert service.closed is False

