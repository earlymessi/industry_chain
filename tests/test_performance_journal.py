import asyncio
import json
from concurrent.futures import ThreadPoolExecutor

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from metaforge.services import performance as perf
from metaforge.services.performance_api import router


@pytest.fixture(autouse=True)
def journal(tmp_path, monkeypatch):
    monkeypatch.setenv('METAFORGE_PERFORMANCE_DIR',str(tmp_path))


def test_safe_fields_only_and_failure_is_recorded():
    with pytest.raises(RuntimeError):
        with perf.measure('knowledge.qa',metadata={'documents':4,'api_key':'secret','question':'private'}):
            raise RuntimeError('private error')
    row=perf.recent()[0]
    assert row['status']=='error' and row['duration_sec']>=0
    assert row['metadata']=={'documents':4}
    assert 'private' not in json.dumps(row) and 'secret' not in json.dumps(row)


def test_concurrent_records_and_partial_last_line_are_readable(tmp_path):
    with ThreadPoolExecutor(max_workers=8) as pool:
        list(pool.map(lambda n:perf.record('production.solve',n/1000,metadata={'jobs':n}),range(40)))
    path=next(tmp_path.glob('*.jsonl'))
    with path.open('a') as stream:stream.write('{unfinished')
    assert len(perf.recent(100))==40
    assert len(perf.recent(7))==7
    assert perf.recent(action='knowledge.qa')==[]


def test_browser_api_rejects_invalid_measurements_and_exposes_log():
    app=FastAPI();app.include_router(router)
    client=TestClient(app)
    for body in [dict(action='unknown',duration_sec=1),dict(action='analysis.render',duration_sec=-1),
                 dict(action='analysis.render',duration_sec=4000)]:
        assert client.post('/api/performance/browser',json=body).status_code==422
    assert client.post('/api/performance/browser',json=dict(action='analysis.render',duration_sec=.1,rows=200)).json()['recorded']
    row=client.get('/api/performance/recent').json()['items'][0]
    assert row['scope']=='browser' and row['duration_sec']==.1 and row['metadata']['rows']==200


def test_full_sse_response_is_timed_not_just_headers(monkeypatch):
    clock=[10.0];monkeypatch.setattr(perf.time,'perf_counter',lambda:clock[0])
    async def app(scope,receive,send):
        await send({'type':'http.response.start','status':200,'headers':[]})
        clock[0]=11
        await send({'type':'http.response.body','body':b'data: thinking\n\n','more_body':True})
        clock[0]=14
        await send({'type':'http.response.body','body':b'data: done\n\n','more_body':False})
    async def nothing(*args):pass
    asyncio.run(perf.PerformanceMiddleware(app)({'type':'http','path':'/api/orchestrator/stream','method':'POST'},nothing,nothing))
    row=perf.recent()[0]
    assert row['duration_sec']==4 and row['status']=='ok'


def test_unwritable_log_does_not_break_operation(monkeypatch):
    monkeypatch.setattr(perf,'directory',lambda: (_ for _ in ()).throw(OSError('denied')))
    assert perf.record('knowledge.qa',.1) is None
    with perf.measure('knowledge.qa'):pass


def test_failed_last_stream_write_is_not_recorded_as_success():
    async def app(scope,receive,send):
        await send({'type':'http.response.start','status':200,'headers':[]})
        await send({'type':'http.response.body','body':b'answer','more_body':False})
    async def receive():return {'type':'http.disconnect'}
    async def broken_send(message):
        if message['type']=='http.response.body':raise OSError('client disconnected')
    with pytest.raises(OSError):
        asyncio.run(perf.PerformanceMiddleware(app)({'type':'http','path':'/api/orchestrator/stream','method':'POST'},receive,broken_send))
    assert perf.recent()[0]['status']=='error'
