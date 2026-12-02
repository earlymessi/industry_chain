"""用原始批次窗重建；并检查现有 ready 程序的跨模块一致性。"""
from __future__ import annotations

import json
import traceback
from copy import deepcopy
from datetime import datetime
from pathlib import Path

from dotenv import load_dotenv

ROOT = Path(__file__).resolve().parents[1]
load_dotenv(ROOT / ".env", override=True)

from metaforge.data_foundation.runtime import configured
from metaforge.operations.history import read_record
from metaforge.services import order_flow
from metaforge.services.outsourced_parts import list_outsourced_parts
import urllib.request

REPORT = []


def note(step, ok, detail=""):
    REPORT.append({"step": step, "ok": bool(ok), "detail": detail})
    print(("OK  " if ok else "FAIL"), step, detail)


def http_get(path):
    with urllib.request.urlopen("http://127.0.0.1:8008" + path, timeout=60) as r:
        return json.load(r)


def main():
    f = configured()
    # Prefer known good ready program with 10 units
    ready = f.db.order_flow_programs.find_one({"_id": "orders_80813575e86d4157873dd1c45bea6d75"})
    note("known ready program", bool(ready) and ready.get("status") == "ready", f"units={ready.get('total_units')}")
    f.db.order_flow_settings.update_one({"_id": "active"}, {"$set": {"program_id": ready["_id"]}})
    f.db.legacy_supply_order_items.update_one({"order_id": "1001"}, {"$set": {"quantity": 5}})
    f.db.legacy_supply_order_items.update_one({"order_id": "1002"}, {"$set": {"quantity": 5}})

    cur = order_flow.current(f)
    note("activate 10台 program", cur.get("_id") == ready["_id"] and int(cur.get("total_units") or 0) == 10, str(cur.get("_id")))

    # API connectivity as pages see it
    flow = http_get("/api/order-flow")
    note("API /api/order-flow", flow.get("enabled") and flow.get("status") == "ready", f"units={flow.get('total_units')} orders={flow.get('orders')}")
    asm = http_get("/api/order-flow/stages/assembly")
    deliv = http_get("/api/order-flow/stages/delivery")
    note("API assembly stage", bool((asm.get("record") or {}).get("id")), f"units={(asm.get('record') or {}).get('units')}")
    note("API delivery stage", bool((deliv.get("record") or {}).get("id")), f"units={(deliv.get('record') or {}).get('units')}")
    supply = http_get("/api/integrations/purchased-supply/state")
    note("API outsourced parts", len(supply.get("materials") or []) >= 1, f"n={len(supply.get('materials') or [])} summary={supply.get('summary')}")

    # Cross-link consistency
    note("asm units==flow", int((asm.get("record") or {}).get("units") or 0) == int(flow.get("total_units") or -1), "")
    note("del units==flow", int((deliv.get("record") or {}).get("units") or 0) == int(flow.get("total_units") or -1), "")
    note("asm.shared_program", (asm.get("record") or {}).get("shared_program_id") == flow.get("_id"), str((asm.get("record") or {}).get("shared_program_id")))
    note("del.shared_program", (deliv.get("record") or {}).get("shared_program_id") == flow.get("_id"), str((deliv.get("record") or {}).get("shared_program_id")))

    # rebuild with EXACT original batches/selection (should hit input_hash cache)
    origin = cur["origin_at"]
    if isinstance(origin, str):
        origin = datetime.fromisoformat(origin.replace("Z", "+00:00"))
    try:
        program = order_flow.from_supply(
            [o["order_id"] for o in cur["orders"]],
            origin,
            deepcopy(cur["global_batches"]),
            deepcopy(cur.get("selection") or {}),
            f=f,
        )
        note(
            "from_supply identical hash reuse",
            program and program.get("_id") in {cur["_id"], "orders_c8a041009ada471d9adeaf087cff61aa", ready["_id"]},
            f"id={program.get('_id') if program else None} units={program.get('total_units') if program else None}",
        )
    except Exception as exc:
        note("from_supply identical hash reuse", False, f"{type(exc).__name__}: {exc}")
        traceback.print_exc()

    # Increase only slightly within capacity: 6+6=12 with EXACT windows (same windows as 10)
    f.db.legacy_supply_order_items.update_one({"order_id": "1001"}, {"$set": {"quantity": 6}})
    f.db.legacy_supply_order_items.update_one({"order_id": "1002"}, {"$set": {"quantity": 6}})
    try:
        program = order_flow.from_supply(
            ["1001", "1002"],
            origin,
            deepcopy(cur["global_batches"]),
            {**(cur.get("selection") or {}), "connectivity_test": "6+6"},
            f=f,
        )
        note(
            "rebuild 6+6=12 exact windows",
            program and program.get("status") == "ready" and int(program.get("total_units") or 0) == 12,
            f"units={program.get('total_units') if program else None} id={program.get('_id') if program else None}",
        )
        if program and program.get("status") == "ready":
            asm2 = read_record("assembly", program["assembly_record_id"])
            d2 = read_record("delivery", program["delivery_record_id"])
            note("12台 assembly sync", int(asm2.get("units") or 0) == 12, f"units={asm2.get('units')} tasks={asm2.get('task_count')}")
            note("12台 delivery sync", int(d2.get("units") or 0) == 12, f"units={d2.get('units')} tasks={d2.get('task_count')}")
            note("12台 production plans", bool(program.get("production_plan_ids")), str(program.get("production_plan_ids")))
            parts = list_outsourced_parts()
            short = [p["id"] for p in parts if int(p.get("on_hand") or 0) < 12]
            note("12台 stock cover", len(short) == 0, f"short={short}")
    except Exception as exc:
        note("rebuild 6+6=12 exact windows", False, f"{type(exc).__name__}: {exc}")
        traceback.print_exc()

    # restore quantities + activate original 10台
    f.db.legacy_supply_order_items.update_one({"order_id": "1001"}, {"$set": {"quantity": 5}})
    f.db.legacy_supply_order_items.update_one({"order_id": "1002"}, {"$set": {"quantity": 5}})
    f.db.order_flow_settings.update_one({"_id": "active"}, {"$set": {"program_id": ready["_id"]}})
    final = order_flow.current(f)
    note("restored UI baseline 10台", int(final.get("total_units") or 0) == 10 and final.get("status") == "ready", f"id={final.get('_id')}")

    # List error programs from this test wave
    errs = list(
        f.db.order_flow_programs.find({"status": "error"}, {"message": 1, "created_at": 1, "total_units": 1})
        .sort("created_at", -1)
        .limit(6)
    )
    for e in errs:
        note("error program seen", False, f"{e.get('_id')}: {(e.get('message') or '')[:120]}")

    out = ROOT / "data" / "_flow_connectivity_report4.json"
    out.write_text(json.dumps(REPORT, ensure_ascii=False, indent=2), encoding="utf-8")
    # For summary, ignore 'error program seen' informational fails
    core = [r for r in REPORT if not r["step"].startswith("error program")]
    fails = [r for r in core if not r["ok"]]
    print("---")
    print(f"DONE core_fails={len(fails)}/{len(core)} -> {out}")


if __name__ == "__main__":
    main()
