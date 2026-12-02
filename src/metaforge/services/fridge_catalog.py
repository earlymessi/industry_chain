"""可扩展的冰箱成品目录：订单调度 product_id ↔ 全链 BOM/组装工艺。"""

from __future__ import annotations

from typing import Any, Dict, List, Optional

# 共用自制件 + 外协件；不同型号用量不同，组装仍走同一套九工序。
_PARTS = [
    ("cabinet", "箱体板料套件", 0, "make"),
    ("door", "门体壳组件", 6, "make"),
    ("compressor", "压缩机", 3, "buy"),
    ("copper_tube", "铜管组件", 4, "buy"),
    ("circuit_board", "主控板", 5, "buy"),
    ("sensor", "温度传感器", 5, "buy"),
    ("wire_harness", "线束总成", 5, "buy"),
    ("foam_material", "聚氨酯发泡料", 2, "buy"),
    ("door_gasket", "门体密封条", 6, "buy"),
    ("hinge_kit", "门体铰链", 6, "buy"),
    ("packing_box", "包装箱", 8, "buy"),
    ("foam_corner", "泡沫护角", 8, "buy"),
]

# product_id -> 型号定义（供应链 productinf 与全链 material code 对齐）
FRIDGE_MODELS: Dict[str, Dict[str, Any]] = {
    "1": {
        "code": "FRIDGE-320",
        "name": "海尔 BCD-320WDPT 三门冰箱",
        "spec": "320L标准型",
        "takt": 0.8,
        "pc": 120.0,
        "pallet": 1.0,
        "bom_scale": {
            "cabinet": 1,
            "door": 1,
            "compressor": 1,
            "copper_tube": 1,
            "circuit_board": 1,
            "sensor": 1,
            "wire_harness": 1,
            "foam_material": 1,
            "door_gasket": 1,
            "hinge_kit": 1,
            "packing_box": 1,
            "foam_corner": 2,
        },
    },
    "2": {
        "code": "FRIDGE-450",
        "name": "海尔 BCD-450WDPG 对开门冰箱",
        "spec": "450L对开型",
        "takt": 1.0,
        "pc": 160.0,
        "pallet": 1.2,
        "bom_scale": {
            "cabinet": 1,
            "door": 2,
            "compressor": 1,
            "copper_tube": 1,
            "circuit_board": 1,
            "sensor": 2,
            "wire_harness": 1,
            "foam_material": 2,
            "door_gasket": 2,
            "hinge_kit": 2,
            "packing_box": 1,
            "foam_corner": 4,
        },
    },
    "3": {
        "code": "FRIDGE-520",
        "name": "海尔 BCD-520WICP 变频十字门冰箱",
        "spec": "520L变频型",
        "takt": 1.2,
        "pc": 200.0,
        "pallet": 1.5,
        "bom_scale": {
            "cabinet": 1,
            "door": 2,
            "compressor": 1,
            "copper_tube": 2,
            "circuit_board": 2,
            "sensor": 2,
            "wire_harness": 2,
            "foam_material": 2,
            "door_gasket": 2,
            "hinge_kit": 2,
            "packing_box": 1,
            "foam_corner": 4,
        },
    },
}


def parts_template() -> List[tuple]:
    return list(_PARTS)


def get_model(product_id: Any) -> Optional[Dict[str, Any]]:
    return FRIDGE_MODELS.get(str(product_id))


def require_model(product_id: Any) -> Dict[str, Any]:
    model = get_model(product_id)
    if not model:
        raise ValueError(f"产品 {product_id} 不在冰箱成品目录中，请先维护型号工艺")
    return model


def known_product_ids() -> List[str]:
    return list(FRIDGE_MODELS.keys())


def product_seed_rows() -> List[Dict[str, Any]]:
    rows = []
    for pid, model in FRIDGE_MODELS.items():
        rows.append(
            {
                "product_id": pid,
                "product_name": model["name"],
                "takt": float(model["takt"]),
                "pc": float(model["pc"]),
                "pallet": float(model["pallet"]),
                "material_code": model["code"],
                "spec": model["spec"],
            }
        )
    return rows


def validate_order_items(items: List[Dict[str, Any]]) -> None:
    unknown = sorted({str(i.get("product_id")) for i in items if str(i.get("product_id")) not in FRIDGE_MODELS})
    if unknown:
        raise ValueError("以下产品尚未接入全链工艺：" + "、".join(unknown) + "；当前支持型号 " + "、".join(known_product_ids()))
