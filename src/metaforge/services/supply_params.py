"""供应链实验配置：现行求解器设置、规模预设、按订单量推荐。"""

from __future__ import annotations

import math
from datetime import datetime, timezone
from typing import Any, Dict, List, Optional
from uuid import uuid4

DEFAULT_SOLVER = {"seed": 42, "max_iteration": 50, "population_num": 500}
DEFAULT_FLEET = [
    {"vehicle_id": "1", "vehicle_name": "配送车1", "capacity": 20.0},
    {"vehicle_id": "2", "vehicle_name": "配送车2", "capacity": 20.0},
]


def _db():
    from metaforge.data_foundation.runtime import configured

    f = configured()
    if not f:
        raise ValueError("统一数据库未就绪")
    return f.db


def fleet_specs(*, foundation=None, program=None) -> Dict[str, Any]:
    """统一车队规格：订单调度与物流 VRP 共用一份（供应链参数 / 计划车队）。"""
    from metaforge.data_foundation.runtime import configured
    from metaforge.data_foundation.workflow import dec

    f = foundation if foundation is not None else configured()
    vehicles: List[Dict[str, Any]] = []
    source = "default"

    ready = program if isinstance(program, dict) and program.get("status") == "ready" else None
    if ready and ready.get("delivery_vehicle_codes") and ready.get("resources") and f is not None:
        rows = []
        for index, code in enumerate(ready["delivery_vehicle_codes"], 1):
            rid = (ready.get("resources") or {}).get(code)
            cap = 20.0
            name = f"成品配送车{index}"
            if rid:
                res = f.db.df_resources.find_one({"_id": rid}) or {}
                try:
                    cap = float(dec(res.get("capacity") or 20))
                except (TypeError, ValueError):
                    cap = 20.0
                name = str(res.get("name") or name)
            rows.append({"vehicle_id": str(index), "vehicle_name": name, "capacity": cap})
        if rows:
            vehicles = rows
            source = "order_program"

    if not vehicles and f is not None:
        try:
            fleet = list(f.db.legacy_supply_vehicleinf.find().sort("vehicle_id", 1))
        except Exception:
            fleet = []
        for index, row in enumerate(fleet, 1):
            try:
                cap = float(row.get("capacity") or 20)
            except (TypeError, ValueError):
                cap = 20.0
            vehicles.append(
                {
                    "vehicle_id": str(row.get("vehicle_id") or index),
                    "vehicle_name": str(row.get("vehicle_name") or f"配送车{index}"),
                    "capacity": cap,
                }
            )
        if vehicles:
            source = "supply_params"

    if not vehicles:
        vehicles = [dict(v) for v in DEFAULT_FLEET]

    caps = [float(v["capacity"]) for v in vehicles]
    rounded = {round(c, 6) for c in caps}
    vehicle_cap = caps[0] if len(rounded) == 1 else min(caps)
    notes = {
        "order_program": "沿用当前订单计划车队（生成计划时从供应链参数写入）",
        "supply_params": "沿用供应链·参数设置中的现行车队",
        "default": "未配置车队，使用默认 2×20；请先在供应链参数设置中维护车辆",
    }
    return {
        "K_VEHICLES": len(vehicles),
        "VEHICLE_CAP": float(vehicle_cap),
        "vehicles": vehicles,
        "fleet_source": source,
        "fleet_locked": True,
        "fleet_note": notes.get(source, ""),
    }


def _now() -> str:
    return datetime.now(timezone.utc).isoformat()


def get_solver_settings() -> Dict[str, Any]:
    try:
        row = _db().supply_solver_settings.find_one({"_id": "active"}) or {}
        settings = dict(DEFAULT_SOLVER)
        settings.update((row.get("settings") or {}))
        return {
            "seed": int(settings.get("seed") or 42),
            "max_iteration": max(1, int(settings.get("max_iteration") or 50)),
            "population_num": max(50, int(settings.get("population_num") or 500)),
        }
    except Exception:
        return dict(DEFAULT_SOLVER)


def save_solver_settings(payload: Dict[str, Any]) -> Dict[str, Any]:
    settings = {
        "seed": int(payload.get("seed") if payload.get("seed") is not None else 42),
        "max_iteration": max(1, int(payload.get("max_iteration") or 50)),
        "population_num": max(50, int(payload.get("population_num") or 500)),
    }
    _db().supply_solver_settings.replace_one(
        {"_id": "active"},
        {"_id": "active", "settings": settings, "updated_at": _now()},
        upsert=True,
    )
    return settings


def recommend(*, units: int, max_line_qty: Optional[int] = None, pallet: float = 1.0) -> Dict[str, Any]:
    """按订单总台数与单笔最大量推荐车辆与求解器（可再人工修改）。"""
    units = max(1, int(units))
    line = max(1, int(max_line_qty or units))
    pallet = max(0.001, float(pallet or 1.0))
    need_cap = max(1, int(math.ceil(line * pallet)))

    if units <= 20:
        n_veh, floor_cap, iters, pop = 2, 20, 30, 200
        label = "小批量"
    elif units <= 100:
        n_veh, floor_cap, iters, pop = 3, 50, 50, 400
        label = "中批量"
    elif units <= 300:
        n_veh, floor_cap, iters, pop = 4, 80, 80, 500
        label = "大批量"
    else:
        n_veh, floor_cap, iters, pop = 6, 120, 100, 600
        label = "超大批量"

    capacity = max(floor_cap, need_cap)
    vehicles = [
        {
            "vehicle_id": str(i),
            "vehicle_name": f"{label}配送车{i}",
            "capacity": capacity,
            "constcost": 1000,
            "varcost": 10,
        }
        for i in range(1, n_veh + 1)
    ]
    solver = {"seed": 42, "max_iteration": iters, "population_num": pop}
    return {
        "label": label,
        "units": units,
        "max_line_qty": line,
        "pallet": pallet,
        "vehicles": vehicles,
        "solver": solver,
        "note": f"按{units}台推荐：{n_veh}车×容量{capacity}（覆盖单笔{line}台×托盘{pallet:g}）",
    }


def recommend_from_history(history_id: str) -> Dict[str, Any]:
    """按历史计划推荐；配置快照也可用（不强制 fingerprint，避免拦推荐）。"""
    from metaforge.services.supply_history import collection, metadata

    if not history_id or not str(history_id).strip():
        raise ValueError("历史计划标识无效")
    row = collection().find_one({"_id": str(history_id).strip()})
    if row is None:
        raise ValueError("历史结果不存在")
    meta = metadata(row)
    payload = row.get("payload") or {}
    orders = payload.get("orders") or []
    units = int(meta.get("units") or sum(int(i.get("quantity") or 0) for o in orders for i in (o.get("items") or [])))
    max_line = 0
    for o in orders:
        max_line = max(max_line, sum(int(i.get("quantity") or 0) for i in (o.get("items") or [])))
    products = (payload.get("parameters") or {}).get("products") or []
    pallet = max([float(p.get("pallet") or 1) for p in products], default=1.0)
    if units <= 0:
        units = 10
    rec = recommend(units=max(1, units), max_line_qty=max(1, max_line or units), pallet=pallet)
    rec["history"] = {
        "id": meta.get("id") or history_id,
        "name": meta.get("name"),
        "order_ids": meta.get("order_ids") or [o.get("order_id") for o in orders if o.get("order_id")],
        "units": units,
    }
    rec["products"] = [
        {
            "product_id": p.get("product_id"),
            "product_name": p.get("name") or p.get("product_name"),
            "takt": float(p.get("takt_minutes") or 0) / 60.0 if p.get("takt_minutes") is not None else p.get("takt"),
            "pc": p.get("production_cost", p.get("pc")),
            "pallet": p.get("pallet"),
        }
        for p in products
    ]
    return rec


def list_presets() -> List[Dict[str, Any]]:
    rows = list(_db().supply_param_presets.find().sort("updated_at", -1))
    out = []
    for r in rows:
        out.append(
            {
                "id": str(r.get("_id")),
                "name": r.get("name"),
                "note": r.get("note") or "",
                "vehicles": r.get("vehicles") or [],
                "products": r.get("products") or [],
                "solver": r.get("solver") or dict(DEFAULT_SOLVER),
                "updated_at": r.get("updated_at"),
            }
        )
    return out


def get_preset(preset_id: str) -> Dict[str, Any]:
    row = _db().supply_param_presets.find_one({"_id": preset_id})
    if not row:
        raise ValueError("预设不存在")
    return {
        "id": str(row["_id"]),
        "name": row.get("name"),
        "note": row.get("note") or "",
        "vehicles": row.get("vehicles") or [],
        "products": row.get("products") or [],
        "solver": row.get("solver") or dict(DEFAULT_SOLVER),
        "updated_at": row.get("updated_at"),
    }


def save_preset(payload: Dict[str, Any], *, preset_id: Optional[str] = None) -> Dict[str, Any]:
    name = str(payload.get("name") or "").strip()
    if not name:
        raise ValueError("预设名称不能为空")
    doc = {
        "name": name[:80],
        "note": str(payload.get("note") or "")[:200],
        "vehicles": list(payload.get("vehicles") or []),
        "products": list(payload.get("products") or []),
        "solver": {
            **DEFAULT_SOLVER,
            **(payload.get("solver") or {}),
        },
        "updated_at": _now(),
    }
    pid = preset_id or str(payload.get("id") or "") or uuid4().hex
    doc["_id"] = pid
    if not preset_id and not payload.get("id"):
        doc["created_at"] = _now()
    _db().supply_param_presets.replace_one({"_id": pid}, doc, upsert=True)
    return get_preset(pid)


def delete_preset(preset_id: str) -> None:
    res = _db().supply_param_presets.delete_one({"_id": preset_id})
    if res.deleted_count == 0:
        raise ValueError("预设不存在")


def save_config_snapshot(
    *,
    name: str,
    vehicles: List[Dict[str, Any]],
    products: List[Dict[str, Any]],
    solver: Dict[str, Any],
    order_ids: Optional[List[str]] = None,
    units: int = 0,
    history_id: Optional[str] = None,
    note: str = "",
) -> Dict[str, Any]:
    """无 Pareto 结果时，把当前实验参数落到数据中心可浏览的快照。"""
    from metaforge.services.supply_history import collection, fingerprint, metadata, plain

    key = uuid4().hex
    created = datetime.now(timezone.utc)
    payload = plain(
        {
            "schema_version": 1,
            "kind": "config_snapshot",
            "note": note,
            "bound_history_id": history_id,
            "parameters": {
                "vehicles": vehicles,
                "products": products,
                "solver": {**DEFAULT_SOLVER, **(solver or {})},
            },
            "orders": [{"order_id": oid} for oid in (order_ids or [])],
        }
    )
    row = {
        "_id": key,
        "name": (name or "实验配置快照").strip()[:120],
        "created_at": created,
        "origin_at": created.isoformat(),
        "order_ids": list(order_ids or []),
        "order_count": len(order_ids or []),
        "units": int(units or 0),
        "solution_count": 0,
        "selected_solution_id": None,
        "cost": None,
        "penalty_minutes": None,
        "version": fingerprint(payload),
        "provenance": "config_snapshot",
        "payload": payload,
    }
    collection().insert_one(row)
    return metadata(row)
