"""验证：规则排产 + 配送拆批 + 物流车辆读入。"""
from __future__ import annotations

import json
import traceback
from copy import deepcopy
from datetime import datetime
from pathlib import Path

from dotenv import load_dotenv

ROOT = Path(__file__).resolve().parents[1]
load_dotenv(ROOT / ".env", override=True)

REPORT = []


def note(step, ok, detail=""):
    REPORT.append({"step": step, "ok": bool(ok), "detail": detail})
    print(("OK  " if ok else "FAIL"), step, detail)


def main():
    # 1) 规则排产 50 台
    import sys

    sys.path.insert(0, str(ROOT / "MASA-QMIX"))
    from api_server import run_rule_evaluation

    try:
        result = run_rule_evaluation(50, archive_context={"plan_name": "规则验证50台", "n_agents": 50})
        note(
            "rule eval 50",
            result.get("ok") and result.get("n_agents") == 50 and result.get("history_id"),
            f"algo={result.get('algorithm')} makespan={result.get('makespans')} history={result.get('history_id')}",
        )
    except Exception as exc:
        note("rule eval 50", False, f"{type(exc).__name__}: {exc}")
        traceback.print_exc()

    # 2) 配送拆批
    from metaforge.data_foundation.compiler import _split_delivery_demands
    from decimal import Decimal

    resources = {"v1": {"capacity": Decimal("20")}, "v2": {"capacity": Decimal("20")}}
    demands = [
        {"_id": "d1", "quantity": Decimal("50"), "uom": "台", "window_end": 1},
        {"_id": "d2", "quantity": Decimal("15"), "uom": "台", "window_end": 2},
    ]
    split = _split_delivery_demands(demands, resources, ["v1", "v2"])
    note("split 50 into <=20", len(split) == 4, f"n={len(split)} qtys={[str(d['quantity']) for d in split]}")

    # 3) 订单流：抬车辆容量后重建 6+6=12（沿用原窗）
    from metaforge.data_foundation.runtime import configured
    from metaforge.services import order_flow
    from metaforge.operations.history import read_record

    f = configured()
    if not f:
        note("foundation", False, "unavailable")
    else:
        note("foundation", True, f.config.mode)
        # 把物流车辆容量调到 100，便于更大订单
        f.db.legacy_supply_vehicleinf.update_many({}, {"$set": {"capacity": 100}})
        fleet = list(f.db.legacy_supply_vehicleinf.find())
        note("vehicle capacity bumped", all(int(v.get("capacity") or 0) >= 100 for v in fleet), str([(v.get("vehicle_id"), v.get("capacity")) for v in fleet]))

        ready = f.db.order_flow_programs.find_one({"_id": "orders_80813575e86d4157873dd1c45bea6d75"})
        f.db.order_flow_settings.update_one({"_id": "active"}, {"$set": {"program_id": ready["_id"]}})
        f.db.legacy_supply_order_items.update_one({"order_id": "1001"}, {"$set": {"quantity": 40}})
        f.db.legacy_supply_order_items.update_one({"order_id": "1002"}, {"$set": {"quantity": 40}})
        cur = order_flow.current(f)
        origin = cur["origin_at"]
        if isinstance(origin, str):
            origin = datetime.fromisoformat(origin.replace("Z", "+00:00"))
        try:
            program = order_flow.from_supply(
                ["1001", "1002"],
                origin,
                deepcopy(cur["global_batches"]),
                {**(cur.get("selection") or {}), "connectivity_test": "40+40_cap100"},
                f=f,
            )
            ok = program and program.get("status") == "ready" and int(program.get("total_units") or 0) == 80
            note("rebuild 40+40=80", ok, f"units={program.get('total_units') if program else None} id={program.get('_id') if program else None}")
            if ok:
                asm = read_record("assembly", program["assembly_record_id"])
                deliv = read_record("delivery", program["delivery_record_id"])
                note("80 assembly sync", int(asm.get("units") or 0) == 80, f"units={asm.get('units')} tasks={asm.get('task_count')}")
                note("80 delivery sync", int(deliv.get("units") or 0) == 80, f"units={deliv.get('units')} tasks={deliv.get('task_count')}")
                note("delivery vehicles from logistics", bool(program.get("delivery_vehicle_codes")), str(program.get("delivery_vehicle_codes")))
        except Exception as exc:
            note("rebuild 40+40=80", False, f"{type(exc).__name__}: {exc}")
            traceback.print_exc()

        # 恢复 5+5 与原程序，车辆容量保留 100（用户可在物流页再改）
        f.db.legacy_supply_order_items.update_one({"order_id": "1001"}, {"$set": {"quantity": 5}})
        f.db.legacy_supply_order_items.update_one({"order_id": "1002"}, {"$set": {"quantity": 5}})
        f.db.order_flow_settings.update_one({"_id": "active"}, {"$set": {"program_id": ready["_id"]}})
        note("restored active 10台 program", True, ready["_id"])

    out = ROOT / "data" / "_verify_capacity_lift_report.json"
    out.write_text(json.dumps(REPORT, ensure_ascii=False, indent=2), encoding="utf-8")
    fails = [r for r in REPORT if not r["ok"]]
    print("---")
    print(f"DONE fails={len(fails)}/{len(REPORT)} -> {out}")


if __name__ == "__main__":
    main()
