"""Content-addressed attachments; database publication is a separate transaction."""
from __future__ import annotations

import hashlib
import os
import json
from io import BytesIO
from pathlib import Path
from uuid import uuid4


class ArtifactStore:
    def __init__(self, root, max_bytes=64 * 1024 * 1024):
        self.root = Path(root).resolve()
        self.max_bytes = max_bytes

    def _path(self, digest):
        import re
        if not re.fullmatch(r"[0-9a-f]{64}", digest):
            raise ValueError("无效附件摘要")
        path = (self.root / digest[:2] / digest).resolve()
        if not path.is_relative_to(self.root):
            raise ValueError("附件路径超出受管目录")
        return path


    def put(self, stream):
        self.root.mkdir(parents=True, exist_ok=True)
        temporary = self.root / (".pending-" + uuid4().hex)
        digest = hashlib.sha256()
        size = 0
        try:
            with temporary.open("xb") as output:
                while chunk := stream.read(1024 * 1024):
                    size += len(chunk)
                    if size > self.max_bytes:
                        raise ValueError("附件超过允许大小")
                    digest.update(chunk)
                    output.write(chunk)
                output.flush()
                os.fsync(output.fileno())
            key = digest.hexdigest()
            target = self._path(key)
            target.parent.mkdir(parents=True, exist_ok=True)
            if target.exists():
                self.verify(key)
            else:
                os.replace(temporary, target)
            return {"sha256": key, "size_bytes": size, "relative_path": target.relative_to(self.root).as_posix(),
                    "status": "ready"}
        finally:
            temporary.unlink(missing_ok=True)

    def verify(self, digest):
        path = self._path(digest)
        hasher = hashlib.sha256()
        with path.open("rb") as stream:
            while chunk := stream.read(1024 * 1024):
                hasher.update(chunk)
        if hasher.hexdigest() != digest:
            raise ValueError("附件内容与摘要不一致，拒绝复用")
        return path



def compact_validation(store, report, max_inline_bytes=1024*1024):
    """Keep every check, without exceeding MongoDB's single-document limit."""
    raw=json.dumps(report,ensure_ascii=False,allow_nan=False,separators=(',',':')).encode()
    if len(raw)<=max_inline_bytes:return report
    reference=store.put(BytesIO(raw))
    return {**{key:value for key,value in report.items() if key!='checks'},'details_artifact':reference}


def validation_details(store, report):
    reference=report.get('details_artifact')
    if not reference:return report
    restored=json.loads(store.verify(reference['sha256']).read_text(encoding='utf-8'))
    if any(restored.get(key)!=report.get(key) for key in ('passed','status','checked_count','violations')):
        raise ValueError('校验明细与保存摘要不一致')
    return restored

