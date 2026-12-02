"""purchased_supply 状态与调度测试。"""

import shutil
from pathlib import Path

import pytest

from metaforge.services import assembly_readiness, outsourced_parts, purchased_supply

from metaforge.services.purchased_supply import (
    build_supply_chain_status,
    dispatch_delivery,
    load_supply_state,
    simulate_advance_deliveries,
    update_supply_state,
)

_REPO = Path(__file__).resolve().parents[1]
_SRC_CATALOG = _REPO / "data" / "integration" / "purchased_assembly_parts.json"


@pytest.fixture(autouse=True)
def isolated_supply_state(monkeypatch, tmp_path):
    catalog = tmp_path / "purchased_assembly_parts.json"
    state = tmp_path / "purchased_supply_state.json"
    shutil.copy(_SRC_CATALOG, catalog)
    monkeypatch.setattr(purchased_supply, "_STATE_PATH", state)
    monkeypatch.setattr(outsourced_parts, "_STATE_PATH", state)
    monkeypatch.setattr(outsourced_parts, "_CATALOG_PATH", catalog)
    monkeypatch.setattr(outsourced_parts, "_foundation", lambda: None)
    assembly_readiness._purchased_cache = None
    yield
    assembly_readiness._purchased_cache = None


def test_build_supply_chain_status_has_overview():
    status = build_supply_chain_status()
    assert status["summary"]["total_suppliers"] == 6
    overview = status.get("materials_overview") or []
    assert len(overview) >= 8
    assert all("on_hand" in row and "stock_status" in row for row in overview)


def test_update_on_hand_persists():
    mid = "compressor"
    update_supply_state({"materials": {mid: {"on_hand": 99}}})
    status = build_supply_chain_status()
    row = next(r for r in status["materials_overview"] if r["id"] == mid)
    assert row["on_hand"] == 99


def test_replace_parts_persists_catalog_and_stock():
    view = update_supply_state(
        {
            "parts": [
                {
                    "id": "compressor",
                    "name": "压缩机",
                    "category": "外购",
                    "supplier": "压缩机供应商",
                    "workstation": "压缩机安装",
                    "safety_stock": 20,
                    "on_hand": 77,
                },
                {
                    "id": "new_kit",
                    "name": "新外协套件",
                    "category": "外协",
                    "supplier": "钣金件供应商",
                    "workstation": "钣金成型",
                    "safety_stock": 5,
                    "on_hand": 3,
                },
            ]
        }
    )
    ids = {m["id"] for m in view["materials"]}
    assert ids == {"compressor", "new_kit"}
    row = next(m for m in view["materials"] if m["id"] == "new_kit")
    assert row["on_hand"] == 3
    assert row["name"] == "新外协套件"
    from metaforge.services.outsourced_parts import list_outsourced_parts

    listed = {p["id"]: p for p in list_outsourced_parts()}
    assert listed["new_kit"]["on_hand"] == 3
    assert listed["compressor"]["on_hand"] == 77


def test_dispatch_delivery_adds_in_transit():
    before = sum(1 for d in load_supply_state().get("deliveries") or [] if d.get("status") == "on_the_way")
    view = dispatch_delivery(
        supplier_name="压缩机供应商",
        material_id="compressor",
        quantity=5,
        eta_minutes=10,
    )
    after = sum(1 for d in view.get("deliveries") or [] if d.get("status") == "on_the_way")
    assert after >= before + 1


def test_simulate_advance_reduces_eta_or_arrives():
    update_supply_state(
        {
            "deliveries": [
                {
                    "id": "TEST_ARRIVE",
                    "supplier_name": "压缩机供应商",
                    "material_id": "compressor",
                    "quantity": 3,
                    "eta_minutes": 5,
                    "status": "on_the_way",
                    "priority": "normal",
                }
            ]
        }
    )
    result = simulate_advance_deliveries(minutes=30)
    d = next((x for x in result["deliveries"] if x.get("id") == "TEST_ARRIVE"), None)
    assert d is not None
    assert d["status"] == "arrived"
