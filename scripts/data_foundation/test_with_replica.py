"""Run transaction tests against an owned, temporary loopback-only mongod."""
import argparse
import os
from pathlib import Path
import shutil
import socket
import subprocess
import sys
import tempfile
import time

from pymongo import MongoClient
from pymongo.errors import PyMongoError

ROOT = Path(__file__).resolve().parents[2]


def main():
    parser = argparse.ArgumentParser(description="使用独立临时MongoDB副本集运行底座测试，不修改现有数据库")
    parser.add_argument("--mongod", required=True, type=Path)
    parser.add_argument("--test-target", default="tests/data_foundation")
    parser.add_argument("--native-source", action="store_true", help="只读复制现有模块数据以验证原工艺模板适配")
    args = parser.parse_args()
    binary = args.mongod.resolve(strict=True)
    integration = (ROOT / ".integration").resolve()
    integration.mkdir(exist_ok=True)
    directory = Path(tempfile.mkdtemp(prefix="df-replica-", dir=integration)).resolve()
    assert directory.is_relative_to(integration) and directory.name.startswith("df-replica-")
    data = directory / "db"
    data.mkdir()
    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        port = sock.getsockname()[1]
    uri = f"mongodb://127.0.0.1:{port}/?directConnection=true"
    process = None
    client = MongoClient(uri, serverSelectionTimeoutMS=1500, connectTimeoutMS=1500)
    try:
        process = subprocess.Popen([str(binary), "--dbpath", str(data), "--bind_ip", "127.0.0.1",
            "--port", str(port), "--replSet", "df_test", "--logpath", str(directory / "mongod.log"),
            "--oplogSize", "128", "--wiredTigerCacheSizeGB", "0.25"], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
            creationflags=subprocess.CREATE_NO_WINDOW if os.name == "nt" else 0)
        deadline = time.monotonic() + 60
        while True:
            if process.poll() is not None:
                raise RuntimeError("临时mongod启动失败，请检查" + str(directory / "mongod.log"))
            try:
                client.admin.command("ping")
                break
            except PyMongoError:
                if time.monotonic() > deadline:
                    raise TimeoutError("临时mongod连接超时")
        client.admin.command("replSetInitiate", {"_id": "df_test", "members": [{"_id": 0, "host": f"127.0.0.1:{port}"}]})
        while not client.admin.command("hello").get("isWritablePrimary"):
            if time.monotonic() > deadline:
                raise TimeoutError("临时副本集选主超时")
            time.sleep(.1)
        env = {**os.environ, "DF_TEST_MONGO_URI": uri}
        if args.native_source:
            from dotenv import dotenv_values
            values = dotenv_values(ROOT / ".env")
            env["DF_NATIVE_SOURCE_URI"] = values.get("MONGO_URL") or "mongodb://localhost:27017"
            env["DF_NATIVE_SOURCE_DB"] = values.get("MONGO_DB_NAME") or "metaforge_mes"
        return subprocess.run([sys.executable, "-m", "pytest", args.test_target, "-q", "--tb=short"],
                              cwd=ROOT, env=env).returncode
    finally:
        if process and process.poll() is None:
            try:
                client.admin.command("shutdown", force=True)
            except PyMongoError:
                pass
            try:
                process.wait(timeout=15)
            except subprocess.TimeoutExpired:
                process.terminate()
                process.wait(timeout=10)
        client.close()
        # Only the verified directory created by this invocation may be removed.
        target = directory.resolve()
        if target.is_relative_to(integration) and target.name.startswith("df-replica-"):
            if (target / 'mongod.log').exists():
                shutil.copy2(target / 'mongod.log', integration / 'data-foundation-last-test-mongod.log')
            shutil.rmtree(target)


if __name__ == "__main__":
    raise SystemExit(main())

