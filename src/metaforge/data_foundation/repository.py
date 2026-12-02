"""Tenant/dataset-bound queries. Callers cannot inject MongoDB filters."""
from __future__ import annotations

from datetime import datetime, timezone
from decimal import Decimal

from bson import Decimal128
from pydantic import TypeAdapter

from .models import DatasetID

COLLECTIONS = {"materials": "df_materials", "sites": "df_sites", "resources": "df_resources"}
COLLECTIONS.update({name: "df_" + name for name in ("routings", "boms", "orders", "order_lines", "chains",
    "work_orders", "purchase_orders", "assembly_batches", "delivery_demands", "shipments", "plans",
    "plan_revisions", "baselines", "inventory_lots", "inventory_ledger", "import_issues")})
dataset_adapter = TypeAdapter(DatasetID)


def bson_value(value):
    if isinstance(value, Decimal):
        return Decimal128(value)
    if isinstance(value, datetime):
        if value.tzinfo is None:
            raise ValueError("写入时间必须包含时区")
        value = value.astimezone(timezone.utc)
        return value.replace(microsecond=(value.microsecond // 1000) * 1000)
    if isinstance(value, dict):
        return {key: bson_value(item) for key, item in value.items()}
    if isinstance(value, list):
        return [bson_value(item) for item in value]
    return value


def json_value(value):
    if isinstance(value, Decimal128):
        return str(value.to_decimal())
    if isinstance(value, datetime):
        return value.astimezone(timezone.utc).isoformat()
    if isinstance(value, dict):
        return {key: json_value(item) for key, item in value.items()}
    if isinstance(value, list):
        return [json_value(item) for item in value]
    return value


class Repository:
    def __init__(self, db):
        self.db = db

    def get(self, kind, dataset_id, object_id, *, session=None):
        dataset_adapter.validate_python(dataset_id)
        return self.db[COLLECTIONS[kind]].find_one(
            {"_id": object_id, "dataset_id": dataset_id}, session=session)

    def list(self, kind, dataset_id, *, after=None, limit=50):
        dataset_adapter.validate_python(dataset_id)
        if not 1 <= limit <= 200:
            raise ValueError("分页数量必须在1至200之间")
        query = {"dataset_id": dataset_id}
        if after:
            query["_id"] = {"$gt": after}
        rows = list(self.db[COLLECTIONS[kind]].find(query).sort("_id", 1).limit(limit + 1))
        return {"items": json_value(rows[:limit]),
                "next_cursor": rows[limit - 1]["_id"] if len(rows) > limit else None}

