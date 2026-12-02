"""Optional local replica set, isolated from the existing Windows MongoDB service."""
import os
from pathlib import Path
import subprocess
import time

from pymongo import MongoClient
from pymongo.errors import PyMongoError

ROOT = Path(__file__).resolve().parents[3]


def start_local(binary, directory=None, port=27018):
    binary = Path(binary).resolve(strict=True)
    directory = Path(directory or ROOT / "data/data_foundation/mongodb").resolve()
    allowed = (ROOT / "data/data_foundation").resolve()
    if not directory.is_relative_to(allowed):
        raise ValueError("本地副本集目录必须位于项目data/data_foundation中")
    uri = f"mongodb://127.0.0.1:{int(port)}/?directConnection=true"
    client = MongoClient(uri, serverSelectionTimeoutMS=500, connectTimeoutMS=500)
    try:
        try:
            hello = client.admin.command("hello")
        except PyMongoError:
            hello = None
        if hello:
            if hello.get("setName") != "metaforge_local":
                raise RuntimeError("目标端口已被其他MongoDB占用，不会修改该实例")
            return {"uri": uri, "directory": str(directory), "already_running": True}
        directory.mkdir(parents=True, exist_ok=True)
        log = directory / "mongod.log"
        process = subprocess.Popen([str(binary), "--dbpath", str(directory), "--bind_ip", "127.0.0.1", "--port", str(port),
            "--replSet", "metaforge_local", "--oplogSize", "128", "--logpath", str(log), "--logappend"],
            stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
            creationflags=subprocess.CREATE_NO_WINDOW if os.name == "nt" else 0)
        deadline = time.monotonic() + 30
        while True:
            if process.poll() is not None:
                raise RuntimeError("本地副本集启动失败，查看" + str(log))
            try:
                hello = client.admin.command("hello")
                break
            except PyMongoError:
                if time.monotonic() >= deadline:
                    raise TimeoutError("本地副本集连接超时")
        if not hello.get("setName"):
            client.admin.command("replSetInitiate", {"_id": "metaforge_local", "members": [{"_id": 0, "host": f"127.0.0.1:{port}"}]})
        while not client.admin.command("hello").get("isWritablePrimary"):
            if time.monotonic() >= deadline:
                raise TimeoutError("本地副本集选主超时")
            time.sleep(.1)
        return {"uri": uri, "directory": str(directory), "pid": process.pid, "already_running": False}
    finally:
        client.close()


def ensure_from_env():
    if os.getenv("DATA_FOUNDATION_MANAGED_MONGO", "0") != "1":
        return
    binary = os.getenv("DATA_FOUNDATION_MONGOD", "")
    if not binary:
        raise RuntimeError("启用本地副本集时必须配置DATA_FOUNDATION_MONGOD")
    start_local(binary, port=int(os.getenv("DATA_FOUNDATION_MONGO_PORT", "27018")))

