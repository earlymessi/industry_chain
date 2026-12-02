"""Read-only inventory. No writes, seeds, DDL, activation or model imports."""
from __future__ import annotations

import hashlib
import json
from collections import Counter
from datetime import datetime, timezone
from pathlib import Path

from bson import json_util
from pymongo import MongoClient

from .config import topology_capabilities

ROOT = Path(__file__).resolve().parents[3]


def collection_snapshot(db, names):
    result = {}
    for name in names:
        hasher = hashlib.sha256()
        count = 0
        fields = Counter()
        for row in db[name].find().sort("_id", 1):
            count += 1
            fields.update(row.keys())
            hasher.update(json_util.dumps(row, sort_keys=True, json_options=json_util.CANONICAL_JSON_OPTIONS).encode())
            hasher.update(b"\n")
        result[name] = {"count": count, "sha256": hasher.hexdigest(), "field_counts": dict(fields)}
    return result


def scan_legacy(config, environ, root=ROOT):
    """Use each legacy module's real precedence, not the target database name."""
    report = {"schema_version": 1, "read_only": True, "mode": config.mode,
              "scanned_at": datetime.now(timezone.utc).isoformat(),
              "consistency": "read_only_non_atomic_scan", "databases": {}, "files": {}}
    supply_host = environ.get("MONGO_HOST") or "127.0.0.1"
    supply_port = int(environ.get("MONGO_PORT") or 27017)
    endpoints = [
        ("main", config.sync_client, config.database,
         ["work_orders", "machines_layout", "materials_inventory", "production_execution", "assembly_readiness"]),
        ("supply_chain", lambda: MongoClient(host=supply_host, port=supply_port,
            username=environ.get("MONGO_USERNAME") or None, password=environ.get("MONGO_PASSWORD") or None,
            authSource="admin", serverSelectionTimeoutMS=config.timeout_ms, connectTimeoutMS=config.timeout_ms),
         environ.get("MONGO_DB") or "schedule_flask",
         ["orderinfo", "order_items", "productinf", "customerinfo", "vehicleinf", "travel_time_matrix"]),
        ("delivery", lambda: MongoClient(environ.get("ZHENJIE_MONGO_URI") or environ.get("MONGO_URL")
             or environ.get("MONGO_URI") or "mongodb://127.0.0.1:27017",
             serverSelectionTimeoutMS=config.timeout_ms, connectTimeoutMS=config.timeout_ms),
         "zhenjie_vrp", ["orders"]),
    ]
    if config.mode == 'unified':
        endpoints[1:] = [
            ('supply_chain', config.sync_client, config.database, ['legacy_supply_' + name for name in
                ('orderinfo', 'order_items', 'productinf', 'customerinfo', 'vehicleinf', 'travel_time_matrix')]),
            ('delivery', config.sync_client, config.database, ['legacy_delivery_orders']),
            ('purchased_supply', config.sync_client, config.database, ['legacy_purchased_supply', 'outsourced_parts']),
        ]
    for label, factory, database, collections in endpoints:
        client = None
        try:
            client = factory()
            client.admin.command("ping")
            db = client[database]
            item = {"connected": True, "database": database,
                    **topology_capabilities(client.admin.command("hello")),
                    "collections": collection_snapshot(db, collections)}
            if label == "main":
                jobs = [job for doc in db.work_orders.find({}, {"jobs": 1})
                        for job in doc.get("jobs", []) if isinstance(job, dict)]
                item["jobs"] = {"count": len(jobs), "missing": {key: sum(
                    job.get(key) is None or job.get(key) == "" for job in jobs)
                    for key in ("job_id", "output_material_id", "quantity", "uom", "factory_id")}}
            report["databases"][label] = item
        except Exception as exc:
            report["databases"][label] = {"connected": False, "database": database, "error_type": type(exc).__name__}
        finally:
            if client is not None:
                client.close()
    for directory in ("data/integration", "data/module_history", "data/operations/baselines"):
        for path in sorted((Path(root) / directory).rglob("*.json")):
            relative = path.relative_to(root).as_posix()
            if not path.resolve().is_relative_to(Path(root).resolve()):
                report["files"][relative] = {"issue": "outside_workspace"}
                continue
            raw = path.read_bytes()
            row = {"size_bytes": len(raw), "sha256": hashlib.sha256(raw).hexdigest()}
            try:
                data = json.loads(raw)
                if path.name == "record.json":
                    if not isinstance(data, dict):
                        raise ValueError("历史元数据必须为对象")
                    payload_path = path.parent / "payload.json"
                    payload = json.loads(payload_path.read_text(encoding="utf-8"))
                    if not isinstance(payload, dict):
                        raise ValueError("历史内容必须为对象")
                    row.update(compatible=data.get("compatible"), test_case=data.get("test_case", False),
                               has_chain_config=bool(payload.get("chain_config")))
            except (ValueError, OSError):
                row["issue"] = "invalid_or_missing_json"
            report["files"][relative] = row
    from zhenjie.result_versions import status
    publication = status(Path(root) / "zhenjie")
    report["delivery_publication"] = {key: publication.get(key) for key in ("verified", "message")}
    return report

