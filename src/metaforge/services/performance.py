"""Small, process-safe performance journal; never writes request bodies or secrets."""
from __future__ import annotations

import json
import math
import os
import threading
import time
from contextlib import contextmanager
from datetime import datetime, timezone
from pathlib import Path
from uuid import uuid4

LABELS = {
    'kitting.query': '齐套查询', 'order.solve': '订单算法求解',
    'production.solve': '生产算法运算', 'production.reschedule': '故障/异常重排',
    'logistics.experiment': '物流实验', 'analysis.render': '报表分析',
    'assistant.qa': '智能助手问答', 'knowledge.qa': '知识库检索与总结',
    'knowledge.chat': '知识库完整问答', 'knowledge.retrieve': '知识库检索',
    'knowledge.summarize': '知识库模型总结',
}
_FIELDS = {'solver', 'jobs', 'operations', 'orders', 'units', 'rows', 'matched',
           'score', 'benchmark_score', 'improvement_pct', 'baseline_objective', 'makespan',
           'seed', 'iterations', 'population', 'stop_reason', 'runs', 'documents',
           'event_type', 'method', 'http_status', 'tab', 'parameter_profile', 'model',
           'max_seconds', 'fitness_evaluations', 'samples', 'phase',
           'device', 'cpu_threads', 'training_episodes'}
_lock = threading.Lock()


def directory():
    return Path(os.getenv('METAFORGE_PERFORMANCE_DIR') or
                Path(__file__).resolve().parents[3] / 'logs' / 'performance')


def _metadata(values):
    result = {}
    for key, value in (values or {}).items():
        if key not in _FIELDS:
            continue
        if isinstance(value, (bool, int)) or value is None:
            result[key] = value
        elif isinstance(value, float) and math.isfinite(value):
            result[key] = value
        elif isinstance(value, str):
            result[key] = value[:120]
    return result


def record(action, duration_sec, *, scope='compute', status='ok', metadata=None, run_id=None):
    """Best-effort metrics must never make a business operation fail."""
    try:
        seconds = float(duration_sec)
        if action not in LABELS or not math.isfinite(seconds) or seconds < 0:
            return None
        now = datetime.now(timezone.utc)
        entry = dict(id=uuid4().hex, timestamp=now.isoformat(), action=action,
                     label=LABELS[action], scope=scope, status=status,
                     duration_sec=round(seconds, 6), metadata=_metadata(metadata),
                     run_id=run_id or os.getenv('METAFORGE_PERFORMANCE_RUN_ID', '')[:80])
        root = directory()
        with _lock:
            root.mkdir(parents=True, exist_ok=True)
            # One file per process/day avoids interprocess rotation and write races.
            with (root / f'performance-{now:%Y%m%d}-{os.getpid()}.jsonl').open('a', encoding='utf-8') as stream:
                stream.write(json.dumps(entry, ensure_ascii=False, allow_nan=False) + '\n')
        return entry
    except (OSError, ValueError, TypeError):
        return None


@contextmanager
def measure(action, *, scope='compute', metadata=None):
    started = time.perf_counter()
    state = dict(status='ok', metadata=dict(metadata or {}))
    try:
        yield state
    except BaseException as exc:
        state['status'] = 'cancelled' if isinstance(exc, InterruptedError) or 'Cancelled' in type(exc).__name__ else 'error'
        raise
    finally:
        state['duration_sec'] = time.perf_counter() - started
        state['entry'] = record(action, state['duration_sec'], scope=scope,
                                status=state['status'], metadata=state['metadata'])


def recent(limit=100, action=None, run_id=None):
    """Bounded tail reads; ignore an interrupted final write or malformed old record."""
    entries = []
    root = directory()
    if not root.is_dir():
        return []
    files = sorted(root.glob('performance-*.jsonl'), key=lambda p: p.stat().st_mtime, reverse=True)[:30]
    for path in files:
        try:
            with path.open('rb') as stream:
                size = stream.seek(0, 2)
                start = max(0, size - 1024 * 1024)
                stream.seek(start)
                if start:
                    stream.readline()
                lines = stream.read().decode('utf-8', errors='replace').splitlines()
            for line in lines:
                try:
                    row = json.loads(line)
                    if row.get('action') not in LABELS:
                        continue
                    if action and row['action'] != action:
                        continue
                    if run_id and row.get('run_id') != run_id:
                        continue
                    entries.append(row)
                except (ValueError, TypeError, AttributeError):
                    continue
        except OSError:
            continue
    return sorted(entries, key=lambda r: r.get('timestamp', ''), reverse=True)[:max(1, min(limit, 300))]


class PerformanceMiddleware:
    """ASGI completion timing includes the full streamed response, not only headers."""
    ROUTES = {
        '/api/orchestrator/stream': 'assistant.qa', '/api/orchestrator/run': 'assistant.qa',
        '/api/operations-tools/agent/run': 'assistant.qa', '/api/rag/chat': 'knowledge.chat',
        '/api/events/reschedule': 'production.reschedule',
        '/api/run': 'production.solve', '/api/run/async': 'production.solve',
        '/api/events/machine_breakdown_reschedule': 'production.reschedule',
        '/logistics-vrp/api/start': 'logistics.experiment',
        '/scheduletool/schedulePage/orders/batch_process': 'order.solve',
    }

    def __init__(self, app):
        self.app = app

    async def __call__(self, scope, receive, send):
        action = self.ROUTES.get(scope.get('path'))
        if scope['type'] != 'http' or scope.get('method') != 'POST' or not action:
            return await self.app(scope, receive, send)
        started = time.perf_counter()
        status_code = 500
        completed = False

        async def observed_send(message):
            nonlocal status_code, completed
            if message['type'] == 'http.response.start':
                status_code = message['status']
            await send(message)
            if message['type'] == 'http.response.body' and not message.get('more_body', False):
                completed = True

        try:
            await self.app(scope, receive, observed_send)
        except BaseException:
            completed = False
            raise
        finally:
            record(action, time.perf_counter() - started, scope='http',
                   status='ok' if completed and status_code < 400 else 'error',
                   metadata={'method': scope['method'], 'http_status': status_code})
