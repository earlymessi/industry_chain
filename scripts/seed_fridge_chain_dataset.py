"""清空供应链相关历史数据后，写入全新多型号冰箱全链衔接数据。

用法（项目根目录）:
  python scripts/seed_fridge_chain_dataset.py
"""

from __future__ import annotations

import sys
from datetime import datetime, timedelta, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))
sys.path.insert(0, str(ROOT / "Scheduletool"))

try:
    from dotenv import load_dotenv

    load_dotenv(ROOT / ".env", override=False)
except Exception:
    pass

BEIJING = timezone(timedelta(hours=8))


def _wipe(db, foundation):
    """清除会干扰衔接演示的旧数据，避免历史残留。"""
    for coll in (
        "orderinfo",
        "order_items",
        "productinf",
        "vehicleinf",
        "customerinfo",
        "travel_time_matrix",
    ):
        n = db.delete_many(coll, {})
        print(f"  wipe legacy_supply_{coll if False else coll}: {n}")

    if foundation is None:
        return

    fdb = foundation.db
    for name in (
        "supply_schedule_runs",
        "supply_param_presets",
        "supply_solver_settings",
        "order_flow_programs",
        "order_flow_settings",
        "legacy_delivery_orders",
        "legacy_purchased_supply",
    ):
        try:
            res = fdb[name].delete_many({})
            print(f"  wipe {name}: {res.deleted_count}")
        except Exception as exc:
            print(f"  wipe {name}: skip ({exc})")

    # 组装/配送模块历史（Mongo 若有集合则清；文件历史另告）
    for name in ("module_history_assembly", "module_history_delivery"):
        try:
            if name in fdb.list_collection_names():
                print(f"  wipe {name}: {fdb[name].delete_many({}).deleted_count}")
        except Exception:
            pass


def _ensure_order_flow_enabled(foundation):
    if foundation is None:
        return
    foundation.db.order_flow_settings.replace_one(
        {"_id": "active"},
        {"_id": "active", "program_id": None, "enabled": True},
        upsert=True,
    )


def main():
    from utils import db
    from metaforge.services.fridge_catalog import product_seed_rows, parts_template
    from metaforge.services.supply_params import recommend, save_solver_settings
    from metaforge.services.supply_demo import reserved_fleet
    from metaforge.data_foundation.runtime import configured

    foundation = configured()
    print("Wiping previous supply/order-flow data ...")
    _wipe(db, foundation)
    _ensure_order_flow_enabled(foundation)

    # 1) 三种冰箱成品
    for row in product_seed_rows():
        db.create(
            "productinf",
            {
                "product_id": row["product_id"],
                "product_name": row["product_name"],
                "takt": row["takt"],
                "pc": row["pc"],
                "pallet": row["pallet"],
            },
        )
    print("products:", len(product_seed_rows()))

    # 2) 工厂 + 5 经销商
    db.create(
        "customerinfo",
        {
            "customer_id": 0,
            "customer_name": "嘉兴冰箱总装工厂",
            "address_X": 121.12,
            "address_Y": 30.75,
            "is_factory": True,
        },
    )
    retailers = [
        (201, "上海浦东经销商", 121.50, 31.22),
        (202, "苏州工业园经销商", 120.62, 31.32),
        (203, "杭州余杭经销商", 120.15, 30.28),
        (204, "南京江宁经销商", 118.85, 31.93),
        (205, "无锡新吴经销商", 120.35, 31.49),
    ]
    for cid, name, lon, lat in retailers:
        db.create(
            "customerinfo",
            {"customer_id": cid, "customer_name": name, "address_X": lon, "address_Y": lat},
        )
    print("customers: 1 factory +", len(retailers))

    # 3) 完整旅行时间矩阵（无空单元格）
    customers = sorted(
        db.fetch_all("customerinfo", {}) or [],
        key=lambda c: (0 if str(c.get("customer_id")) in {"0", "0.0"} else 1, int(c.get("customer_id") or 0)),
    )
    ids = [str(c["customer_id"]) for c in customers]
    n = len(ids)

    def triple(minutes: float):
        # The supply solver and persisted matrix use hours; the UI uses minutes.
        hours = float(minutes) / 60.0
        return [hours * 0.8, hours, hours * 1.25]

    factory_to = [triple(0 if cid in {"0", "0.0"} else 90 + (i * 7) % 40) for i, cid in enumerate(ids)]
    retail_to = [[triple(0) for _ in range(n)] for _ in range(n)]
    for i in range(n):
        for j in range(n):
            if i == j:
                retail_to[i][j] = triple(0)
            else:
                retail_to[i][j] = triple(45 + ((i * 5 + j * 3) % 40))
                retail_to[j][i] = retail_to[i][j]
    db.update(
        "travel_time_matrix",
        {"matrix_id": "default"},
        {"matrix_id": "default", "customer_ids": ids, "factory_to": factory_to, "retail_to": retail_to, "time_unit": "hours"},
        upsert=True,
    )
    print("travel matrix nodes:", n)

    # 4) 车队与求解器（400 台）
    rec = recommend(units=400, max_line_qty=80, pallet=1.5)
    planning_origin = datetime.now(BEIJING).replace(hour=8, minute=0, second=0, microsecond=0) + timedelta(days=1)
    rec['vehicles'] = reserved_fleet(rec['vehicles'], planning_origin)
    rec['solver'].update(max_iteration=100, population_num=500)
    for v in rec["vehicles"]:
        db.create("vehicleinf", dict(v))
    save_solver_settings(rec["solver"])
    print("fleet:", rec["note"])

    # 5) 5 单 × 80 台 = 400，三型号混搭，交付窗口仍为12天。
    origin = planning_origin + timedelta(days=3)
    plan = [
        (201, "1", 80),
        (202, "2", 80),
        (203, "3", 80),
        (204, "1", 80),
        (205, "2", 80),
    ]
    order_ids = []
    for idx, (cid, pid, qty) in enumerate(plan):
        order_id = f"MF{origin.strftime('%y%m%d')}{idx + 1:04d}"
        start = origin + timedelta(days=idx)
        end = start + timedelta(days=12)
        db.create('orderinfo',
            {
                "order_id": order_id,
                "customer_id": cid,
                "order_time_start": start.isoformat(timespec="minutes"),
                "order_time_end": end.isoformat(timespec="minutes"),
                "delivery_time_type": "datetime",
                "seed_tag": "fridge_chain_clean_v1",
            },
        )
        db.create('order_items',
            {
                "order_items_id": f"OI-{order_id}-{pid}",
                "order_id": order_id,
                "product_id": pid,
                "quantity": qty,
                "seed_tag": "fridge_chain_clean_v1",
            },
        )
        order_ids.append(order_id)
        print(f"  order {order_id}: customer={cid} product={pid} qty={qty}")
    print('建议计划开始时间:', planning_origin.isoformat(timespec='minutes'))
    print("total_units=400")

    # 6) 外协库存
    if foundation is not None:
        from metaforge.services.purchased_supply import update_supply_state
        from metaforge.services.outsourced_parts import list_outsourced_parts

        materials = {code: {"on_hand": 2500} for code, _n, _p, kind in parts_template() if kind == "buy"}
        for p in list_outsourced_parts():
            pid = str(p.get("id") or "")
            if pid and pid not in materials:
                materials[pid] = {"on_hand": 2500}
        update_supply_state({"materials": materials, "deliveries": []})
        print("purchased stock parts:", len(materials))

    print("DONE. 已写入真实集合：customerinfo / productinf / vehicleinf / orderinfo / order_items / travel_time_matrix")
    print("请打开：供应链 · 订单管理（不是数据中心）。数据中心只在批量求解完成后才有历史结果。")


if __name__ == "__main__":
    main()
