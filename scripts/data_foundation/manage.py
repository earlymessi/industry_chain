"""Explicit foundation preparation; legacy collections are never modified."""
import argparse
import json
import sys
from dataclasses import replace
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "src"))
sys.path.insert(0, str(ROOT))

from dotenv import load_dotenv

from metaforge.data_foundation.config import FoundationConfig
from metaforge.data_foundation.indexes import ensure_indexes
from metaforge.data_foundation.scan import scan_legacy
from metaforge.data_foundation.service import FoundationService


def main():
    parser = argparse.ArgumentParser(description="统一数据底座：健康检查、只读扫描和显式索引初始化")
    parser.add_argument("command", choices=["health", "scan", "init-indexes"])
    parser.add_argument("--output", type=Path)
    parser.add_argument("--mode", choices=["legacy", "shadow"], help="仅覆盖本次准备命令，不更改应用配置")
    args = parser.parse_args()
    load_dotenv(ROOT / ".env", override=True)
    config = FoundationConfig.from_env()
    if args.mode:
        config = replace(config, mode=args.mode)
    if args.command == "scan":
        import os
        result = scan_legacy(config, os.environ)
    else:
        with config.sync_client() as client:
            if args.command == "init-indexes":
                # Explicit DDL is deliberately separate from health and legacy reads.
                if config.mode != "shadow":
                    parser.error("索引初始化仅在DATA_FOUNDATION_MODE=shadow时允许；不会修改旧集合")
                result = {"database": config.database, "indexes": ensure_indexes(client[config.database])}
            else:
                result = FoundationService(config, client).health()
    text = json.dumps(result, ensure_ascii=False, indent=2)
    if args.output:
        args.output.parent.mkdir(parents=True, exist_ok=True)
        args.output.write_text(text + "\n", encoding="utf-8")
    else:
        print(text)
    return 1 if result.get("connected") is False or any(
        not item["connected"] for item in result.get("databases", {}).values()) else 0


if __name__ == "__main__":
    raise SystemExit(main())

