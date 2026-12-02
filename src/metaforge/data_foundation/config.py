"""Shared connection contract for canonical and compatibility stores."""
from __future__ import annotations

import os
from dataclasses import dataclass, field
from typing import Mapping

from motor.motor_asyncio import AsyncIOMotorClient
from pymongo import MongoClient


@dataclass(frozen=True)
class FoundationConfig:
    mongo_url: str = field(default="mongodb://localhost:27017", repr=False)
    database: str = "metaforge_mes"
    mode: str = "legacy"
    timeout_ms: int = 3000

    def __post_init__(self):
        if self.mode not in {"legacy", "shadow", "unified"}:
            raise ValueError("DATA_FOUNDATION_MODE必须为legacy、shadow或unified")
        if not self.mongo_url.startswith(("mongodb://", "mongodb+srv://")):
            raise ValueError("MONGO_URL必须为MongoDB连接地址")
        if not self.database or any(c in self.database for c in '/\\. "$\x00'):
            raise ValueError("MONGO_DB_NAME不是有效数据库名")
        if not 100 <= self.timeout_ms <= 30000:
            raise ValueError("数据库连接超时必须在100至30000毫秒之间")

    @classmethod
    def from_env(cls, environ: Mapping[str, str] | None = None):
        env = os.environ if environ is None else environ
        return cls(
            mongo_url=(env.get("MONGO_URL") or "mongodb://localhost:27017").strip(),
            database=(env.get("MONGO_DB_NAME") or "metaforge_mes").strip(),
            mode=(env.get("DATA_FOUNDATION_MODE") or "legacy").strip().lower(),
        )

    def sync_client(self):
        return MongoClient(self.mongo_url, serverSelectionTimeoutMS=self.timeout_ms,
                           connectTimeoutMS=self.timeout_ms, socketTimeoutMS=30000, tz_aware=True)

    def async_client(self):
        return AsyncIOMotorClient(self.mongo_url, serverSelectionTimeoutMS=self.timeout_ms,
                                  connectTimeoutMS=self.timeout_ms, socketTimeoutMS=30000, tz_aware=True)


def topology_capabilities(hello: dict) -> dict:
    """A ping is not proof that multi-document transactions are supported."""
    replica = bool(hello.get("setName"))
    sharded = hello.get("msg") == "isdbgrid"
    wire = hello.get("maxWireVersion", 0)
    sessions = hello.get("logicalSessionTimeoutMinutes") is not None
    supported = sessions and ((replica and wire >= 7) or (sharded and wire >= 8))
    return {"topology": "replica_set" if replica else "sharded" if sharded else "standalone",
            "transactions_supported": supported}

