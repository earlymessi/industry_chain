"""Transactional commands, lifecycle and notifications for the data foundation."""
from __future__ import annotations

import hashlib
import json
from datetime import datetime, timezone
from uuid import uuid4
from pathlib import Path

from pymongo.errors import DuplicateKeyError
from pymongo.read_concern import ReadConcern
from pymongo.write_concern import WriteConcern

from .config import FoundationConfig, topology_capabilities
from .errors import FoundationError
from .indexes import indexes_ready
from .repository import COLLECTIONS, Repository, bson_value, json_value


class FoundationService:
    def __init__(self, config: FoundationConfig, client):
        self.config = config
        self.client = client
        self.db = client[config.database]
        self.repository = Repository(self.db)
        self.closed = False
        self._background = None
        self._stop_background = None
        self.consumer_error = None
        self.artifact_root = Path(__file__).resolve().parents[3] / "data/data_foundation/artifacts"

    @property
    def workflow(self):
        from .workflow import Workflow
        return Workflow(self)

    def open(self):
        """The same ASGI app may enter more than one lifespan in tests/tools."""
        if self.closed:
            self.client = self.config.sync_client()
            self.db = self.client[self.config.database]
            self.repository = Repository(self.db)
            self.closed = False

    def close(self):
        if not self.closed:
            self.client.close()
            self.closed = True

    async def start_background(self):
        import asyncio
        self._stop_background = asyncio.Event()
        async def loop():
            from .outbox import deliver_one
            from .notifications import consume
            while not self._stop_background.is_set():
                if self.config.mode in {"shadow", "unified"}:
                    try:
                        await asyncio.to_thread(deliver_one, self.db.df_outbox, lambda event: consume(self, event))
                        self.consumer_error = None
                    except Exception as exc:
                        self.consumer_error = type(exc).__name__
                try:
                    await asyncio.wait_for(self._stop_background.wait(), timeout=1)
                except asyncio.TimeoutError:
                    pass
        self._background = asyncio.create_task(loop())

    async def stop_background(self):
        if self._stop_background:
            self._stop_background.set()
        if self._background:
            await self._background
            self._background = None

    def health(self):
        result = {"mode": self.config.mode, "database": self.config.database,
                  "connected": False, "transactions_supported": False,
                  "indexes_ready": False, "isolated_writes_available": False,
                  "unified_ready": False, "implemented": ["scan", "datasets", "materials", "sites", "resources", "boms", "routings", "orders", "chains", "plans", "baselines"]}
        try:
            self.client.admin.command("ping")
            result.update(connected=True, **topology_capabilities(self.client.admin.command("hello")))
            result["indexes_ready"] = indexes_ready(self.db)
            result["isolated_writes_available"] = (self.config.mode in {"shadow", "unified"}
                and result["transactions_supported"] and result["indexes_ready"])
            result["unified_ready"] = self.config.mode == "unified" and result["isolated_writes_available"]
        except Exception as exc:
            # Never include driver errors: they may contain authenticated URIs.
            result["error_type"] = type(exc).__name__
        if not result["connected"]:
            result["next_action"] = "检查数据库连接；未切换到本地文件或内存"
        elif not result["transactions_supported"]:
            result["next_action"] = "当前实例不支持事务；可只读扫描，不开放底座跨集合写入"
        elif not result["indexes_ready"]:
            result["next_action"] = "先运行底座索引初始化命令"
        else:
            result["next_action"] = "在原供应链页面计算订单，下游自动使用同一批工单、物料与交付窗口"
        return result

    def _check_writable(self, dataset_id):
        if self.config.mode not in {"shadow", "unified"} or not dataset_id.startswith(("sim_", "legacy_import_")):
            raise FoundationError("MODE_READ_ONLY", "请在shadow或unified模式中使用隔离数据集；现场数据尚未接入", 503)
        dataset = self.db.df_datasets.find_one({'_id':dataset_id}, {'execution_owner':1})
        if dataset and dataset.get('execution_owner'):
            raise FoundationError('RUN_DATASET_IMMUTABLE', '执行副本由运维维护，请登记运行变化，不直接改写主数据或需求', 409)
        health = self.health()
        if not health["isolated_writes_available"]:
            raise FoundationError("FOUNDATION_NOT_READY", health["next_action"], 503)

    def _execute(self, command, actor, operation, mutation):
        dataset_id = command.dataset_id
        self._check_writable(dataset_id)
        payload = command.model_dump(mode="json")
        input_hash = hashlib.sha256(json.dumps({"operation": operation, "payload": payload, "actor": actor},
            sort_keys=True, separators=(",", ":"), ensure_ascii=False).encode()).hexdigest()
        key = {"dataset_id": dataset_id, "request_id": command.request_id}
        # BSON Date stores milliseconds. First replies and idempotent replays
        # must return identical values, including timestamps.
        instant = datetime.now(timezone.utc)
        now = instant.replace(microsecond=(instant.microsecond // 1000) * 1000)
        event_id = "ev_" + uuid4().hex

        def transaction(session):
            old = self.db.df_commands.find_one(key, session=session)
            if old:
                if old["input_hash"] != input_hash:
                    raise FoundationError("IDEMPOTENCY_CONFLICT", "相同request_id已用于其他内容或操作", 409)
                return old["result"]
            result = bson_value(mutation(session, now))
            self.db.df_commands.insert_one({**key, "input_hash": input_hash, "status": "done",
                "operation": operation, "result": result, "created_at": now}, session=session)
            self.db.df_audit_logs.insert_one({"dataset_id": dataset_id, "request_id": command.request_id,
                "operation": operation, "actor": actor, "reason": command.reason,
                "object_id": result["_id"], "created_at": now}, session=session)
            self.db.df_outbox.insert_one({"event_id": event_id, "dataset_id": dataset_id,
                "type": operation, "aggregate_id": result["_id"], "aggregate_revision": 1,
                "status": "pending", "attempts": 0, "next_attempt_at": now, "occurred_at": now,
                "payload_ref": {"object_id": result["_id"]}}, session=session)
            return result

        try:
            with self.client.start_session() as session:
                result = session.with_transaction(transaction, read_concern=ReadConcern("snapshot"),
                                                   write_concern=WriteConcern("majority", wtimeout=30000), max_commit_time_ms=30000)
            return json_value(result)
        except DuplicateKeyError as exc:
            # A concurrent identical request may have won the unique-key race.
            old = self.db.df_commands.find_one(key)
            if old and old["input_hash"] == input_hash:
                return json_value(old["result"])
            raise FoundationError("DUPLICATE_IDENTITY", "请求键、编码或物理资源身份已存在，请重新读取核对", 409) from exc

    def replay(self, command, actor, operation):
        payload = command.model_dump(mode="json")
        expected = hashlib.sha256(json.dumps({"operation": operation, "payload": payload, "actor": actor},
            sort_keys=True, separators=(",", ":"), ensure_ascii=False).encode()).hexdigest()
        old = self.db.df_commands.find_one({"dataset_id": command.dataset_id, "request_id": command.request_id})
        if old:
            if old["input_hash"] != expected:
                raise FoundationError("IDEMPOTENCY_CONFLICT", "相同request_id已用于不同内容", 409)
            return json_value(old["result"])
        return None

    def create_dataset(self, command, actor):
        def mutation(session, now):
            doc = {"_id": command.dataset_id, "dataset_id": command.dataset_id,
                "schema_version": 1, "revision": 1, "mode": command.mode, "name": command.name,
                "status": "active", "created_at": now, "updated_at": now, "created_by": actor}
            self.db.df_datasets.insert_one(doc, session=session)
            return doc
        return self._execute(command, actor, "dataset.created", mutation)

    def create_master(self, kind, command, actor):
        prefix = {"materials": "mat", "sites": "site", "resources": "res"}[kind]
        object_id = prefix + "_" + uuid4().hex

        def mutation(session, now):
            dataset = self.db.df_datasets.find_one({"dataset_id": command.dataset_id, "status": "active"}, session=session)
            if not dataset:
                raise FoundationError("DATASET_NOT_FOUND", "请先创建有效的隔离数据集", 404)
            if kind == "resources" and not self.repository.get("sites", command.dataset_id, command.site_id, session=session):
                raise FoundationError("SITE_NOT_FOUND", "资源所属地点不存在或不属于当前数据集", 422)
            body = command.model_dump(exclude={"request_id", "reason"})
            doc = bson_value({**body, "_id": object_id, "schema_version": 1, "revision": 1,
                             "created_at": now, "updated_at": now, "created_by": actor})
            self.db[COLLECTIONS[kind]].insert_one(doc, session=session)
            return doc
        return self._execute(command, actor, kind + ".created", mutation)

