"""订单→生产→外协→组装→配送 连通性实测脚本。"""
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
from metaforge.services.assembly_readiness import load_purchased_parts_catalog
from metaforge.services.outsourced_parts import list_outsourced_parts

REPORT: list[dict] = []


def note(step: str, ok: bool, detail: str = "") -> None:
    REPORT.append({"step": step, "ok": bool(ok), "detail": detail})
    print(("OK  " if ok else "FAIL"), step, detail)


def find_work_order(f, pid: str):
    doc = f.db.work_orders.find_one({"_id": pid})
    if doc:
        return doc
    try:
        return f.db.work_orders.find_one({"_id": ObjectId(pid)})
    except Exception:
        return None


def baseline(f) -> dict:
    cur = order_flow.current(f)
    note(
        "order-flow ready",
        bool(cur and cur.get("status") == "ready"),
        f"units={cur.get('total_units') if cur else None} orders={[o.get('order_id') for o in (cur or {}).get('orders', [])]}",
    )
    if not cur:
        return {}
    note("production_plan_ids", bool(cur.get("production_plan_ids")), str(cur.get("production_plan_ids")))
    note("assembly_record_id", bool(cur.get("assembly_record_id")), str(cur.get("assembly_record_id")))
    note("delivery_record_id", bool(cur.get("delivery_record_id")), str(cur.get("delivery_record_id")))

    for cid in (cur.get("chain_ids") or [])[:2]:
        snap = f.workflow.snapshot(cur["dataset_id"], cid)
        note(
            f"chain expand {cid[:8]}",
            True,
            f"work_orders={len(snap.get('work_orders') or [])} purchase_orders={len(snap.get('purchase_orders') or [])}",
        )

    for pid in cur.get("production_plan_ids") or []:
        doc = find_work_order(f, pid)
        note(
            "production plan exists",
            bool(doc),
            f"id={pid} jobs={len((doc or {}).get('jobs') or [])}",
        )

    asm = read_record("assembly", cur["assembly_record_id"])
    deliv = read_record("delivery", cur["delivery_record_id"])
    note(
        "assembly units match flow",
        int(asm.get("units") or 0) == int(cur.get("total_units") or -1),
        f"asm={asm.get('units')} flow={cur.get('total_units')} tasks={asm.get('task_count')}",
    )
    note(
        "delivery units match flow",
        int(deliv.get("units") or 0) == int(cur.get("total_units") or -1),
        f"del={deliv.get('units')} flow={cur.get('total_units')} tasks={deliv.get('task_count')}",
    )

    parts = list_outsourced_parts()
    cat = load_purchased_parts_catalog()
    note("outsourced_parts populated", len(parts) >= 1, f"count={len(parts)}")
    note(
        "catalog mirrors outsourced_parts",
        len(cat.get("parts") or []) == len(parts),
        f"catalog={len(cat.get('parts') or [])} parts={len(parts)}",
    )
    batches = cur.get("global_batches") or []
    note(
        "global_batches for OrderFlowBar",
        bool(batches),
        f"n={len(batches)} production_end_h={(batches[0] or {}).get('production_end_h') if batches else None}",
    )
    supply = (asm.get("payload") or {}).get("supply") or {}
    note(
        "assembly payload has supply",
        bool(supply),
        f"keys={list(supply.keys())[:8] if isinstance(supply, dict) else type(supply)}",
    )
    return cur


def bump_quantities(f, order_ids: list[str], per_order: int) -> None:
    for oid in order_ids:
        res = f.db.legacy_supply_order_items.update_one(
            {"order_id": oid},
            {"$set": {"quantity": int(per_order)}},
        )
        note(f"update qty {oid}", res.matched_count == 1, f"per_order={per_order} matched={res.matched_count}")


def rebuild_from_supply(f, cur: dict) -> dict | None:
    order_ids = [o["order_id"] for o in cur.get("orders") or []]
    batches = cur.get("global_batches") or []
    if not order_ids or not batches:
        note("rebuild prerequisites", False, "missing orders/batches")
        return None
    # widen production/dispatch windows a bit for larger qty stress
    scaled = []
    for b in batches:
        scaled.append(
            {
                "order_ids": list(b["order_ids"]),
                "production_start_h": float(b["production_start_h"]),
                "production_end_h": float(b["production_end_h"]) + 40.0,
                "dispatch_start_h": float(b["dispatch_start_h"]) + 40.0,
                "return_end_h": float(b["return_end_h"]) + 48.0,
            }
        )
    origin = cur.get("origin_at")
    if isinstance(origin, str):
        origin = datetime.fromisoformat(origin.replace("Z", "+00:00"))
    selection = dict(cur.get("selection") or {})
    selection["connectivity_test"] = "qty500"
    try:
        program = order_flow.from_supply(order_ids, origin, scaled, selection, f=f)
        note(
            "from_supply rebuild",
            bool(program and program.get("status") == "ready"),
            f"units={program.get('total_units') if program else None} id={program.get('_id') if program else None}",
        )
        return program
    except Exception as exc:
        note("from_supply rebuild", False, f"{type(exc).__name__}: {exc}")
        traceback.print_exc()
        return None


def postcheck(f, expected_units: int) -> None:
    cur = order_flow.current(f)
    note("post status ready", cur and cur.get("status") == "ready", str((cur or {}).get("status")))
    note(
        "post total_units",
        int((cur or {}).get("total_units") or 0) == expected_units,
        f"got={(cur or {}).get('total_units')} expected={expected_units}",
    )
    if not cur:
        return
    asm = read_record("assembly", cur["assembly_record_id"])
    deliv = read_record("delivery", cur["delivery_record_id"])
    note(
        "post assembly units",
        int(asm.get("units") or 0) == expected_units,
        f"asm={asm.get('units')} tasks={asm.get('task_count')} span={asm.get('span_minutes')}",
    )
    note(
        "post delivery units",
        int(deliv.get("units") or 0) == expected_units,
        f"del={deliv.get('units')} tasks={deliv.get('task_count')}",
    )
    for pid in cur.get("production_plan_ids") or []:
        doc = find_work_order(f, pid)
        note("post production plan", bool(doc), f"id={pid} jobs={len((doc or {}).get('jobs') or [])}")

    # shortage pressure vs on_hand
    parts = {p["id"]: p for p in list_outsourced_parts()}
    # fridge BOM-ish: each unit needs 1 of many purchased parts in masters
    short = []
    for pid, p in parts.items():
        need = expected_units
        if int(p.get("on_hand") or 0) < need:
            short.append(f"{pid}:{p.get('on_hand')}<{need}")
    note(
        "outsourced stock vs 500 demand (informational)",
        len(short) == 0,
        f"shortages={len(short)} sample={short[:5]}",
    )

    # refresh_supplies / purchase ready state on chain
    for cid in cur.get("chain_ids") or []:
        snap = f.workflow.snapshot(cur["dataset_id"], cid)
        blocked = [s for s in (snap.get("purchase_orders") or []) if s.get("status") == "blocked"]
        note(
            f"purchase orders chain {cid[:8]}",
            True,
            f"total={len(snap.get('purchase_orders') or [])} blocked={len(blocked)}",
        )


def main() -> None:
    f = configured()
    if not f:
        note("foundation configured", False, "DATA_FOUNDATION not unified/available")
        return
    note("foundation configured", True, f.mode if hasattr(f, "mode") else f.config.mode)

    cur = baseline(f)
    if not cur:
        return

    order_ids = [o["order_id"] for o in cur.get("orders") or []]
    # 250+250 = 500 台
    bump_quantities(f, order_ids, 250)
    program = rebuild_from_supply(f, cur)
    postcheck(f, 500)

    # also try recalculate assembly endpoint path
    try:
        order_flow.recalculate("assembly")
        cur2 = order_flow.current(f)
        asm2 = read_record("assembly", cur2["assembly_record_id"])
        note(
            "recalculate assembly",
            int(asm2.get("units") or 0) == 500,
            f"units={asm2.get('units')} rev={cur2.get('revision')}",
        )
    except Exception as exc:
        note("recalculate assembly", False, f"{type(exc).__name__}: {exc}")
        traceback.print_exc()

    out = ROOT / "data" / "_flow_connectivity_report.json"
    out.write_text(json.dumps(REPORT, ensure_ascii=False, indent=2), encoding="utf-8")
    fails = [r for r in REPORT if not r["ok"]]
    print("---")
    print(f"DONE fails={len(fails)} / total={len(REPORT)} report={out}")


if __name__ == "__main__":
    main()
