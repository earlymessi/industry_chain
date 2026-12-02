"""在运力可承载范围内加压（如 20 台），再恢复 10 台基线。"""
from __future__ import annotations

import json
import traceback
from datetime import datetime
from pathlib import Path

from dotenv import load_dotenv

ROOT = Path(__file__).resolve().parents[1]
load_dotenv(ROOT / ".env", override=True)

from metaforge.data_foundation.runtime import configured
from metaforge.operations.history import read_record
from metaforge.services import order_flow
from metaforge.services.outsourced_parts import list_outsourced_parts

REPORT = []


def note(step, ok, detail=""):
    REPORT.append({"step": step, "ok": bool(ok), "detail": detail})
    print(("OK  " if ok else "FAIL"), step, detail)


def set_qty(f, mapping: dict[str, int]):
    for oid, qty in mapping.items():
        r = f.db.legacy_supply_order_items.update_one({"order_id": str(oid)}, {"$set": {"quantity": int(qty)}})
        it = f.db.legacy_supply_order_items.find_one({"order_id": str(oid)})
        note(f"set {oid}", r.matched_count == 1 and it and int(it["quantity"]) == qty, f"qty={it.get('quantity') if it else None}")


def rebuild(f, cur, tag: str):
    order_ids = [o["order_id"] for o in cur["orders"]]
    batches = []
    for b in cur["global_batches"]:
        batches.append(
            {
                "order_ids": list(b["order_ids"]),
                "production_start_h": float(b["production_start_h"]),
                "production_end_h": float(b["production_end_h"]) + 12,
                "dispatch_start_h": float(b["dispatch_start_h"]) + 12,
                "return_end_h": float(b["return_end_h"]) + 20,
            }
        )
    origin = cur["origin_at"]
    if isinstance(origin, str):
        origin = datetime.fromisoformat(origin.replace("Z", "+00:00"))
    selection = dict(cur.get("selection") or {})
    selection["connectivity_test"] = tag
    items = list(f.db.legacy_supply_order_items.find({"order_id": {"$in": order_ids}}))
    expected = sum(int(i["quantity"]) for i in items)
    try:
        program = order_flow.from_supply(order_ids, origin, batches, selection, f=f)
        ok = bool(program and program.get("status") == "ready" and int(program.get("total_units") or 0) == expected)
        note(f"rebuild {tag}", ok, f"units={program.get('total_units') if program else None} expected={expected} id={program.get('_id') if program else None}")
        return program
    except Exception as exc:
        note(f"rebuild {tag}", False, f"{type(exc).__name__}: {exc}")
        traceback.print_exc()
        return None


def verify(f, expected: int, tag: str):
    cur = order_flow.current(f)
    note(f"{tag} flow.ready", cur.get("status") == "ready", cur.get("status"))
    note(f"{tag} flow.units", int(cur.get("total_units") or 0) == expected, str(cur.get("total_units")))
    asm = read_record("assembly", cur["assembly_record_id"])
    deliv = read_record("delivery", cur["delivery_record_id"])
    note(f"{tag} assembly", int(asm.get("units") or 0) == expected, f"units={asm.get('units')} tasks={asm.get('task_count')}")
    note(f"{tag} delivery", int(deliv.get("units") or 0) == expected, f"units={deliv.get('units')} tasks={deliv.get('task_count')}")
    note(f"{tag} production_plans", bool(cur.get("production_plan_ids")), str(cur.get("production_plan_ids")))
    # cross-module API shapes used by pages
    for module in ("assembly", "delivery"):
        rec = read_record(module, cur[f"{module}_record_id"])
        note(f"{tag} {module} shared_program", rec.get("shared_program_id") == cur.get("_id"), str(rec.get("shared_program_id")))
    parts = list_outsourced_parts()
    short = [p["id"] for p in parts if int(p.get("on_hand") or 0) < expected]
    note(f"{tag} outsourced cover", len(short) == 0, f"short={short[:6]}")


def main():
    f = configured()
    cur0 = order_flow.current(f)
    note("baseline active", cur0.get("status") == "ready" and int(cur0.get("total_units") or 0) == 10, f"units={cur0.get('total_units')}")

    # Probe ladder: 20, then 40 if 20 works
    for per in (10, 20):
        set_qty(f, {"1001": per, "1002": per})
        items = list(f.db.legacy_supply_order_items.find({"order_id": {"$in": ["1001", "1002"]}}))
        note("db items", len(items) == 2, str([(i["order_id"], i["quantity"]) for i in items]))
        program = rebuild(f, cur0, f"{per}+{per}")
        if program:
            verify(f, per * 2, f"{per}+{per}")
            # page schedule endpoints
            try:
                order_flow.recalculate("assembly")
                note(f"{per}+{per} recalc assembly", True, "ok")
            except Exception as exc:
                note(f"{per}+{per} recalc assembly", False, f"{type(exc).__name__}: {exc}")
            try:
                order_flow.recalculate("delivery")
                note(f"{per}+{per} recalc delivery", True, "ok")
            except Exception as exc:
                note(f"{per}+{per} recalc delivery", False, f"{type(exc).__name__}: {exc}")
            try:
                order_flow.recalculate("production")
                note(f"{per}+{per} recalc production", True, "ok")
            except Exception as exc:
                note(f"{per}+{per} recalc production", False, f"{type(exc).__name__}: {exc}")
        else:
            break

    # restore 5+5 baseline for UI continuity
    set_qty(f, {"1001": 5, "1002": 5})
    restore = rebuild(f, cur0, "restore_5+5")
    if restore:
        verify(f, 10, "restore")
    else:
        # if restore fails, at least put quantities back; active program remains previous ready
        note("restore failed; qty set to 5+5 but active program unchanged", False, str(order_flow.current(f).get("_id")))

    out = ROOT / "data" / "_flow_connectivity_report3.json"
    out.write_text(json.dumps(REPORT, ensure_ascii=False, indent=2), encoding="utf-8")
    fails = [r for r in REPORT if not r["ok"]]
    print("---")
    print(f"DONE fails={len(fails)}/{len(REPORT)} -> {out}")


if __name__ == "__main__":
    main()
