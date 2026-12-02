"""外协/外购件主数据：MongoDB ``outsourced_parts`` 集合（JSON 回退）。"""

from __future__ import annotations

import json
import re
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Dict, List, Optional

_REPO_ROOT = Path(__file__).resolve().parents[3]
_CATALOG_PATH = _REPO_ROOT / "data" / "integration" / "purchased_assembly_parts.json"
_STATE_PATH = _REPO_ROOT / "data" / "integration" / "purchased_supply_state.json"

_ID_RE = re.compile(r"^[A-Za-z0-9_\-]{1,64}$")


def _foundation():
    from metaforge.data_foundation.runtime import active, configured

    return active() or configured()


def _now() -> str:
    return datetime.now(timezone.utc).isoformat()


def _read_json_catalog() -> List[Dict[str, Any]]:
    if not _CATALOG_PATH.is_file():
        return []
    with open(_CATALOG_PATH, encoding="utf-8") as f:
        data = json.load(f)
    return [p for p in (data.get("parts") or []) if isinstance(p, dict)]


def _read_json_on_hand() -> Dict[str, int]:
    if not _STATE_PATH.is_file():
        return {}
    with open(_STATE_PATH, encoding="utf-8") as f:
        data = json.load(f)
    materials = data.get("materials") or {}
    out: Dict[str, int] = {}
    for mid, row in materials.items():
        if isinstance(row, dict):
            out[str(mid)] = max(0, int(row.get("on_hand") or 0))
    return out


def normalize_part(raw: Dict[str, Any], *, require_id: bool = True) -> Dict[str, Any]:
    pid = str(raw.get("id") or "").strip()
    if require_id and not pid:
        raise ValueError("外协件标识不能为空")
    if pid and not _ID_RE.match(pid):
        raise ValueError(f"外协件标识不合法: {pid}")
    name = str(raw.get("name") or "").strip() or pid
    category = str(raw.get("category") or "外协").strip() or "外协"
    if category not in ("外购", "外协"):
        category = "外协"
    safety = max(0, int(raw.get("safety_stock") or 0))
    on_hand = max(0, int(raw.get("on_hand") if raw.get("on_hand") is not None else safety))
    return {
        "id": pid,
        "name": name,
        "category": category,
        "supplier": str(raw.get("supplier") or "").strip() or "外协供应商",
        "workstation": str(raw.get("workstation") or "").strip() or "",
        "safety_stock": safety,
        "on_hand": on_hand,
        "updated_at": str(raw.get("updated_at") or _now()),
    }


def _seed_parts() -> List[Dict[str, Any]]:
    on_hand_map = _read_json_on_hand()
    seeded: List[Dict[str, Any]] = []
    for part in _read_json_catalog():
        pid = str(part.get("id") or "").strip()
        if not pid:
            continue
        row = dict(part)
        if pid in on_hand_map:
            row["on_hand"] = on_hand_map[pid]
        seeded.append(normalize_part(row))
    return seeded


def _catalog_only(parts: List[Dict[str, Any]]) -> Dict[str, Any]:
    """组装就绪等消费者只需目录字段。"""
    return {
        "parts": [
            {
                "id": p["id"],
                "name": p["name"],
                "category": p["category"],
                "supplier": p["supplier"],
                "workstation": p["workstation"],
                "safety_stock": p["safety_stock"],
            }
            for p in parts
        ]
    }


def _write_json_fallback(parts: List[Dict[str, Any]]) -> None:
    _CATALOG_PATH.parent.mkdir(parents=True, exist_ok=True)
    with open(_CATALOG_PATH, "w", encoding="utf-8") as f:
        json.dump(_catalog_only(parts), f, ensure_ascii=False, indent=2)
        f.write("\n")
    materials = {p["id"]: {"on_hand": p["on_hand"]} for p in parts}
    state: Dict[str, Any] = {"materials": materials, "deliveries": [], "updated_at": _now()}
    if _STATE_PATH.is_file():
        try:
            with open(_STATE_PATH, encoding="utf-8") as f:
                old = json.load(f)
            if isinstance(old.get("deliveries"), list):
                state["deliveries"] = old["deliveries"]
        except (OSError, json.JSONDecodeError):
            pass
    with open(_STATE_PATH, "w", encoding="utf-8") as f:
        json.dump(state, f, ensure_ascii=False, indent=2)


def _sync_supply_materials(parts: List[Dict[str, Any]]) -> None:
    """同步库存到 legacy_purchased_supply，供订单流 refresh_supplies 使用。"""
    materials = {p["id"]: {"on_hand": p["on_hand"]} for p in parts}
    foundation = _foundation()
    if foundation:
        row = foundation.db.legacy_purchased_supply.find_one({"_id": "state"})
        deliveries = []
        if row and isinstance(row.get("state"), dict):
            deliveries = list((row["state"] or {}).get("deliveries") or [])
        state = {"materials": materials, "deliveries": deliveries, "updated_at": _now()}
        foundation.db.legacy_purchased_supply.replace_one(
            {"_id": "state"}, {"_id": "state", "state": state}, upsert=True
        )
        try:
            from metaforge.services.order_flow import refresh_supplies

            refresh_supplies(state, foundation)
        except Exception:
            pass
        return
    _write_json_fallback(parts)


def list_outsourced_parts() -> List[Dict[str, Any]]:
    foundation = _foundation()
    if foundation:
        rows = list(foundation.db.outsourced_parts.find().sort("_id", 1))
        if not rows:
            seeded = _seed_parts()
            for part in seeded:
                foundation.db.outsourced_parts.replace_one(
                    {"_id": part["id"]},
                    {"_id": part["id"], **part},
                    upsert=True,
                )
            _sync_supply_materials(seeded)
            return seeded
        out: List[Dict[str, Any]] = []
        for row in rows:
            doc = {k: v for k, v in row.items() if k != "_id"}
            if "id" not in doc:
                doc["id"] = str(row.get("_id"))
            out.append(normalize_part(doc))
        return out
    seeded = _seed_parts()
    if not seeded:
        return []
    # 无统一库时以 JSON 为准，补齐 on_hand 后返回
    return seeded


def replace_outsourced_parts(raw_parts: List[Dict[str, Any]]) -> List[Dict[str, Any]]:
    if not isinstance(raw_parts, list):
        raise ValueError("parts 须为数组")
    cleaned: List[Dict[str, Any]] = []
    seen = set()
    for raw in raw_parts:
        if not isinstance(raw, dict):
            continue
        part = normalize_part(raw)
        if part["id"] in seen:
            raise ValueError(f"外协件标识重复: {part['id']}")
        seen.add(part["id"])
        part["updated_at"] = _now()
        cleaned.append(part)

    foundation = _foundation()
    if foundation:
        col = foundation.db.outsourced_parts
        keep_ids = {p["id"] for p in cleaned}
        for old in col.find({}, {"_id": 1}):
            oid = str(old.get("_id"))
            if oid not in keep_ids:
                col.delete_one({"_id": old["_id"]})
        for part in cleaned:
            col.replace_one({"_id": part["id"]}, {"_id": part["id"], **part}, upsert=True)
        _sync_supply_materials(cleaned)
    else:
        _write_json_fallback(cleaned)

    # 清目录缓存
    try:
        from metaforge.services import assembly_readiness as ar

        ar._purchased_cache = None  # noqa: SLF001
    except Exception:
        pass
    return cleaned


def load_catalog_dict() -> Dict[str, Any]:
    return _catalog_only(list_outsourced_parts())
