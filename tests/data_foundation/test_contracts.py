from datetime import datetime, timezone
from decimal import Decimal
from io import BytesIO

import pytest
from bson import Decimal128
from pydantic import ValidationError

from metaforge.data_foundation.artifacts import ArtifactStore
from metaforge.data_foundation.config import FoundationConfig, topology_capabilities
from metaforge.data_foundation.models import DatasetCreate, DemandQuantity, TimeMapping
from metaforge.data_foundation.repository import bson_value, json_value


def test_config_does_not_use_legacy_supply_database_or_print_credentials():
    config = FoundationConfig.from_env({"MONGO_URL": "mongodb://private:secret@host", "MONGO_DB": "schedule_flask"})
    assert config.database == "metaforge_mes"
    assert "secret" not in repr(config)
    assert FoundationConfig.from_env({"MONGO_URL": "", "MONGO_DB_NAME": ""}).database == "metaforge_mes"


@pytest.mark.parametrize("mode", ["typo", "", "SHADOW"])
def test_invalid_direct_mode_is_rejected(mode):
    with pytest.raises(ValueError):
        FoundationConfig(mode=mode)


@pytest.mark.parametrize("hello,supported", [
    ({"maxWireVersion": 25, "logicalSessionTimeoutMinutes": 30}, False),
    ({"setName": "test", "maxWireVersion": 25, "logicalSessionTimeoutMinutes": 30}, True),
    ({"setName": "test", "maxWireVersion": 6, "logicalSessionTimeoutMinutes": 30}, False),
    ({"setName": "test", "maxWireVersion": 25}, False),
    ({"msg": "isdbgrid", "maxWireVersion": 8, "logicalSessionTimeoutMinutes": 30}, True),
    ({"msg": "isdbgrid", "maxWireVersion": 7, "logicalSessionTimeoutMinutes": 30}, False),
])
def test_transaction_capability_is_not_inferred_from_ping(hello, supported):
    assert topology_capabilities(hello)["transactions_supported"] is supported


@pytest.mark.parametrize("value", [0, -1, "NaN", "Infinity", True, 0.1, "1.00000000000000000000000000000000001"])
def test_unsafe_business_quantities_are_rejected(value):
    with pytest.raises(ValidationError):
        DemandQuantity(material_id="mat_a", quantity=value, uom="件")


def test_decimal_round_trip_is_exact():
    value = DemandQuantity(material_id="mat_a", quantity="0.125", uom="kg")
    stored = bson_value(value.model_dump())
    assert isinstance(stored["quantity"], Decimal128)
    assert json_value(stored)["quantity"] == "0.125"


def test_timezone_and_original_time_unit_mapping():
    mapping = TimeMapping(source_unit="hours", origin_at="2026-11-26T08:00:00+08:00", zero_offset=30)
    assert mapping.origin_at == datetime(2026, 11, 26, tzinfo=timezone.utc)
    assert mapping.absolute_seconds(31) - mapping.absolute_seconds(30) == 3600
    with pytest.raises(ValidationError):
        TimeMapping(source_unit="hours", origin_at="2026-11-26T08:00:00")
    with pytest.raises(ValueError):
        mapping.absolute_seconds(float("nan"))
    with pytest.raises(ValueError):
        bson_value({"at": datetime(2026, 11, 26)})
    with pytest.raises(ValidationError):
        TimeMapping(source_unit="hours", origin_at=1795622400)


@pytest.mark.parametrize("dataset,mode", [("live", "simulation"), ("sim_x", "legacy_import"), ("../../bad", "simulation")])
def test_dataset_isolation_contract(dataset, mode):
    with pytest.raises(ValidationError):
        DatasetCreate(request_id="req_1", reason="test", dataset_id=dataset, mode=mode, name="case")


def test_artifact_store_deduplicates_and_detects_corruption(tmp_path):
    store = ArtifactStore(tmp_path)
    first = store.put(BytesIO(b"original"))
    second = store.put(BytesIO(b"original"))
    assert first == second
    path = store.verify(first["sha256"])
    path.write_bytes(b"changed")
    with pytest.raises(ValueError, match="摘要"):
        store.verify(first["sha256"])
    with pytest.raises(ValueError):
        store.verify("../../secret")


def test_artifact_size_limit_leaves_no_partial_file(tmp_path):
    with pytest.raises(ValueError):
        ArtifactStore(tmp_path, max_bytes=2).put(BytesIO(b"large"))
    assert list(tmp_path.iterdir()) == []


def test_large_validation_details_are_lossless_verified_attachments(tmp_path):
    from bson import BSON
    from metaforge.data_foundation.artifacts import compact_validation,validation_details
    store=ArtifactStore(tmp_path)
    report=dict(passed=True,status='passed',checked_count=60000,violations=[],
        checks=[dict(code='inventory',status='passed',message='quantity is conserved '+('x'*260))]*60000)
    assert len(BSON.encode(report))>16*1024*1024
    packed=compact_validation(store,report)
    assert len(BSON.encode(packed))<4096
    assert validation_details(store,packed)==report
    modified={**packed,'checked_count':1}
    with pytest.raises(ValueError,match='摘要不一致'):validation_details(store,modified)

