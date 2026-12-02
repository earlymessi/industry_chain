"""Back up and copy legacy stores into one owned local replica; no source deletion."""
import argparse
import hashlib
import json
import os
from pathlib import Path
import shutil
import socket
import sys
from uuid import uuid4

ROOT = Path(__file__).resolve().parents[2]
sys.path[:0] = [str(ROOT / "src"), str(ROOT)]

from bson import BSON, decode_file_iter
from dotenv import load_dotenv, set_key
from pymongo import MongoClient

from metaforge.data_foundation.config import FoundationConfig
from metaforge.data_foundation.indexes import ensure_indexes
from metaforge.data_foundation.managed_mongo import start_local


def file_hash(path):
    digest = hashlib.sha256()
    with Path(path).open("rb") as stream:
        while chunk := stream.read(1024 * 1024):
            digest.update(chunk)
    return digest.hexdigest()


def restore_collection(db, entry, backup):
    """Resume without replacing any previously restored or subsequently edited row."""
    backup = Path(backup).resolve()
    path = (backup / entry['file']).resolve()
    if not path.is_relative_to(backup) or file_hash(path) != entry['sha256']:
        raise RuntimeError('备份摘要或路径不一致，停止恢复')
    collection = db[entry['target_collection']]
    with path.open('rb') as stream:
        batch_rows = []
        for doc in decode_file_iter(stream):
            previous = collection.find_one({'_id': doc['_id']})
            if previous is not None:
                if BSON.encode(previous) != BSON.encode(doc):
                    raise RuntimeError('目标文档已被修改，不能覆盖：' + entry['target_collection'])
                continue
            batch_rows.append(doc)
            if len(batch_rows) == 100:
                collection.insert_many(batch_rows); batch_rows = []
        if batch_rows:
            collection.insert_many(batch_rows)
    if collection.count_documents({}) != entry['count']:
        raise RuntimeError('迁移数量不一致：' + entry['target_collection'])
    digest = hashlib.sha256()
    for doc in collection.find().sort('_id', 1):
        digest.update(BSON.encode(doc))
    if digest.hexdigest() != entry['sha256']:
        raise RuntimeError('恢复摘要不一致：' + entry['target_collection'])
    for index in entry['indexes']:
        if index['name'] != '_id_':
            options = {k: v for k, v in index.items() if k not in {'v', 'key', 'ns'}}
            collection.create_index(list(index['key'].items()), **options)


def activate(managed, database, binary):
    for key, value in {'MONGO_URL': managed['uri'], 'MONGO_DB_NAME': database, 'DATA_FOUNDATION_MODE': 'unified',
        'DATA_FOUNDATION_MANAGED_MONGO': '1', 'DATA_FOUNDATION_MONGOD': str(binary.resolve()), 'DATA_FOUNDATION_MONGO_PORT': '27018'}.items():
        set_key(str(ROOT / '.env'), key, value)


def main():
    parser = argparse.ArgumentParser(description="备份、对账后迁入独立本地副本集；保留原服务和原库")
    parser.add_argument("--mongod", required=True, type=Path)
    parser.add_argument("--batch-id", default="migration-" + uuid4().hex)
    parser.add_argument("--apply", action="store_true")
    parser.add_argument("--activate", action="store_true")
    parser.add_argument("--resume", action="store_true", help="使用同批次完整备份恢复中断复制；不覆盖冲突数据")
    args = parser.parse_args()
    if not args.batch_id.replace("-", "").replace("_", "").isalnum():
        parser.error("迁移批次ID无效")
    load_dotenv(ROOT / ".env", override=True)
    source = FoundationConfig.from_env()
    backup = ROOT / ".integration" / "data-foundation-backups" / args.batch_id
    if not args.apply:
        print(json.dumps({"dry_run": True, "source_database": source.database, "backup_directory": str(backup),
            "target": "本地独立副本集27018/metaforge_mes", "source_deletions": False}, ensure_ascii=False))
        return 0
    if source.mode == 'unified' and not args.resume:
        raise RuntimeError('当前已使用统一底座；不能把活动目标再次当成旧库迁移')
    if args.apply:
        with socket.socket() as probe:
            if probe.connect_ex(("127.0.0.1", int(os.getenv("METAFORGE_PORT", "8008")))) == 0:
                raise RuntimeError("切换前必须先停止主后端，避免漏掉计算/执行增量；不会自动结束用户进程")
    existing_backup = backup.exists()
    if existing_backup and not args.resume:
        raise RuntimeError("该备份批次已存在，请使用--resume或选择新批次，不覆盖备份")
    if existing_backup and not (backup / "manifest.json").is_file():
        raise RuntimeError("该批备份尚未完整生成，保留原目录并选择新批次，不能以不完整备份恢复")
    if not existing_backup:
        backup.mkdir(parents=True)
    manifest = {"batch_id": args.batch_id, "source_database": source.database, "collections": [], "files": []}
    connections = []
    target = None
    try:
        main_client = source.sync_client()
        supply_client = MongoClient(host=os.getenv("MONGO_HOST", "127.0.0.1"), port=int(os.getenv("MONGO_PORT", "27017")),
            username=os.getenv("MONGO_USERNAME") or None, password=os.getenv("MONGO_PASSWORD") or None, serverSelectionTimeoutMS=3000)
        delivery_client = MongoClient(os.getenv("ZHENJIE_MONGO_URI") or source.mongo_url, serverSelectionTimeoutMS=3000)
        connections = [main_client, supply_client, delivery_client]
        stores = [(main_client[source.database], ""), (supply_client[os.getenv("MONGO_DB") or "schedule_flask"], "legacy_supply_"),
                  (delivery_client["zhenjie_vrp"], "legacy_delivery_")]
        if existing_backup:
            from bson import json_util
            manifest = json_util.loads((backup / "manifest.json").read_text(encoding="utf-8"))
        else:
            for number, (db, prefix) in enumerate(stores):
                for collection_name in db.list_collection_names():
                    path = backup / f"{number}-{collection_name}.bson"
                    count = 0
                    with path.open("xb") as stream:
                        for doc in db[collection_name].find().sort("_id", 1):
                            stream.write(BSON.encode(doc)); count += 1
                    manifest["collections"].append({"source_database": db.name, "source_collection": collection_name,
                        "target_collection": prefix + collection_name, "file": path.name, "count": count, "sha256": file_hash(path),
                        "indexes": list(db[collection_name].list_indexes())})
            for relative in ("data/integration", "data/module_history", "data/operations/baselines", ".env"):
                path = ROOT / relative
                files = [path] if path.is_file() else list(path.rglob("*"))
                for file in files:
                    if not file.is_file():
                        continue
                    rel = file.relative_to(ROOT)
                    dest = backup / "files" / rel
                    dest.parent.mkdir(parents=True, exist_ok=True)
                    shutil.copy2(file, dest)
                    manifest["files"].append({"file": rel.as_posix(), "sha256": file_hash(dest)})
            from bson import json_util
            (backup / "manifest.json").write_text(json_util.dumps(manifest, indent=2), encoding="utf-8")
        managed = start_local(args.mongod)
        target = MongoClient(managed["uri"], tz_aware=True)
        target_db = target[manifest['source_database']]
        batch = target_db.df_migration_batches.find_one({"batch_id":args.batch_id})
        if target_db.list_collection_names() and (not args.resume or batch is None):
            raise RuntimeError("目标库非空且不属于本迁移批次；已保留备份，不覆盖已有目标数据")
        if batch and batch.get("status") == "verified":
            if args.activate:
                activate(managed, manifest["source_database"], args.mongod)
            print(json.dumps({"verified":True,"already_completed":True,"activated":args.activate,"batch_id":args.batch_id,"source_retained":True}))
            return 0
        target_db.df_migration_batches.update_one({"batch_id":args.batch_id},{"$setOnInsert":{"status":"copying","backup_directory":str(backup)}},upsert=True)
        for entry in manifest["collections"]:
            restore_collection(target_db, entry, backup)
        # Read the frozen file backup rather than a possibly changed live file.
        supply_file = backup / "files/data/integration/purchased_supply_state.json"
        if supply_file.exists():
            saved = next((e for e in manifest['files'] if e['file']=='data/integration/purchased_supply_state.json'), None)
            if saved is None or file_hash(supply_file) != saved['sha256']:
                raise RuntimeError('外购状态备份摘要不一致')
            state = {'_id':'state','state':json.loads(supply_file.read_text(encoding='utf-8'))}
            old = target_db.legacy_purchased_supply.find_one({'_id':'state'})
            if old is not None and old != state:
                raise RuntimeError('目标外购状态已变化，不覆盖')
            target_db.legacy_purchased_supply.replace_one({'_id':'state'},state,upsert=True)
        ensure_indexes(target_db)
        target_db.df_migration_batches.update_one({"batch_id":args.batch_id},{"$set":{"status":"verified","backup_directory":str(backup),
            "collections":len(manifest["collections"]),"source_retained":True}})
        if args.activate:
            activate(managed, manifest['source_database'], args.mongod)
        print(json.dumps({"verified": True, "activated": args.activate, "batch_id": args.batch_id,
            "backup_directory": str(backup), "collections": len(manifest["collections"]), "source_retained": True}, ensure_ascii=False))
    finally:
        for connection in connections:
            connection.close()
        if target is not None:
            target.close()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

