"""在组装上限内加压（100台），并核对页面链路字段。"""
from __future__ import annotations

import json
import traceback
from datetime import datetime
from pathlib import Path

from dotenv import load_dotenv

ROOT = Path(__file__).resolve().parents[1]
load_dotenv(ROOT / ".env", override=True)

from bson import ObjectId
from metaforge.data_foundation.runtime import configured
from metaforge.operations.history import read_record
from metaforge.services import order_flow
from metaforge.services.outsourced_parts import list_outsourced_parts

REPORT = []


def note(step, ok, detail=""):
    REPORT.append({"step": step, "ok": bool(ok), "detail": detail})
    print(("OK  " if ok else "FAIL"), step, detail)


def find_wo(f, pid):
    doc = f.db.work_orders.find_one({"_id": pid})
    if doc:
        return doc
    try:
        return f.db.work_orders.find_one({"_id": ObjectId(pid)})
    except Exception:
        return None


def rebuild(f, per_order: int, end_extra: float = 20.0):
    cur = order_flow.current(f)
    order_ids = [o["order_id"] for o in cur["orders"]]
    for oid in order_ids:
        f.db.legacy_supply_order_items.update_one({"order_id": oid}, {"$set": {"quantity": per_order}})
    batches = []
    for b in cur["global_batches"]:
        batches.append(
            {
                "order_ids": list(b["order_ids"]),
                "production_start_h": float(b["production_start_h"]),
                "production_end_h": float(b["production_end_h"]) + end_extra,
                "dispatch_start_h": float(b["dispatch_start_h"]) + end_extra,
                "return_end_h": float(b["return_end_h"]) + end_extra + 8,
            }
        )
    origin = cur["origin_at"]
    if isinstance(origin, str):
        origin = datetime.fromisoformat(origin.replace("Z", "+00:00"))
    selection = dict(cur.get("selection") or {})
    selection["connectivity_test"] = f"per_order_{per_order}"
    expected = per_order * len(order_ids)
    try:
        program = order_flow.from_supply(order_ids, origin, batches, selection, f=f)
        note(
            f"rebuild {expected}台",
            program and program.get("status") == "ready" and int(program.get("total_units") or 0) == expected,
            f"units={program.get('total_units') if program else None} id={program.get('_id') if program else None}",
        )
        return program
    except Exception as exc:
        note(f"rebuild {expected}台", False, f"{type(exc).__name__}: {exc}")
        traceback.print_exc()
        return None


def check_pages(f, expected):
    cur = order_flow.current(f)
    note("flow units", int(cur.get("total_units") or 0) == expected, str(cur.get("total_units")))
    asm = read_record("assembly", cur["assembly_record_id"])
    deliv = read_record("delivery", cur["delivery_record_id"])
    note("assembly sync", int(asm.get("units") or 0) == expected, f"units={asm.get('units')} tasks={asm.get('task_count')}")
    note("delivery sync", int(deliv.get("units") or 0) == expected, f"units={deliv.get('units')} tasks={deliv.get('task_count')}")
    for pid in cur.get("production_plan_ids") or []:
        doc = find_wo(f, pid)
        note("production sync", bool(doc), f"jobs={len((doc or {}).get('jobs') or [])}")

    # OrderFlowBar period fields
    batches = cur.get("global_batches") or []
    note("bar batches", bool(batches), str(batches[0] if batches else None)[:180])

    # supply linkage in assembly
    supply = (asm.get("payload") or {}).get("supply") or {}
    catalog = supply.get("catalog") if isinstance(supply, dict) else None
    state = supply.get("state") if isinstance(supply, dict) else None
    parts = list_outsourced_parts()
    note("assembly supply.catalog", bool(catalog), f"n={len(catalog) if isinstance(catalog, list) else None}")
    note("assembly supply.state", isinstance(state, dict), f"materials={len((state or {}).get('materials') or {})}")
    note("outsourced_parts still readable", len(parts) >= 1, f"n={len(parts)}")

    # purchased shortage after larger demand
    short = []
    for p in parts:
        if int(p.get("on_hand") or 0) < expected:
            short.append(f"{p['id']}:{p.get('on_hand')}<{expected}")
    note("stock covers demand", len(short) == 0, f"short={len(short)} sample={short[:4]}")

    # try assembly recalculate
    try:
        order_flow.recalculate("assembly")
        cur2 = order_flow.current(f)
        asm2 = read_record("assembly", cur2["assembly_record_id"])
        note("assembly recalculate", int(asm2.get("units") or 0) == expected, f"units={asm2.get('units')} rev={cur2.get('revision')}")
    except Exception as exc:
        note("assembly recalculate", False, f"{type(exc).__name__}: {exc}")
        traceback.print_exc()

    # delivery recalculate
    try:
        order_flow.recalculate("delivery")
        cur3 = order_flow.current(f)
        d3 = read_record("delivery", cur3["delivery_record_id"])
        note("delivery recalculate", int(d3.get("units") or 0) == expected, f"units={d3.get('units')} rev={cur3.get('revision')}")
    except Exception as exc:
        note("delivery recalculate", False, f"{type(exc).__name__}: {exc}")
        traceback.print_exc()


def main():
    f = configured()
    note("foundation", bool(f), getattr(getattr(f, "config", None), "mode", None))

    # 1) prove 500 fails (already known) — quick probe with current DB qty
    items = list(f.db.legacy_supply_order_items.find({"order_id": {"$in": ["1001", "1002"]}}))
    note("db qty before", True, str([(i["order_id"], i["quantity"]) for i in items]))

    # 2) rebuild at hard limit 50+50=100
    program = rebuild(f, 50)
    if program:
        check_pages(f, 100)

    # 3) also try production recalculate
    try:
        order_flow.recalculate("production")
        cur = order_flow.current(f)
        note("production recalculate", True, f"rev={cur.get('revision')} plans={cur.get('production_plan_ids')}")
    except Exception as exc:
        note("production recalculate", False, f"{type(exc).__name__}: {exc}")
        traceback.print_exc()

    out = ROOT / "data" / "_flow_connectivity_report2.json"
    out.write_text(json.dumps(REPORT, ensure_ascii=False, indent=2), encoding="utf-8")
    fails = [r for r in REPORT if not r["ok"]]
    print("---")
    print(f"DONE fails={len(fails)}/{len(REPORT)} -> {out}")


if __name__ == "__main__":
    main()
