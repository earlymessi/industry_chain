"""Immutable assembly inputs and results in the shared MongoDB database."""
import copy
import json
import re
from datetime import datetime, timezone

from pymongo.errors import DuplicateKeyError
from metaforge.operations.sources import fingerprint

MIGRATION_ID = 'assembly_history_unified_v1'


def read(database, key):
    row = database.assembly_schedule_runs.find_one({'_id': key})
    if not row:
        raise ValueError('组装历史结果不存在')
    row.pop('_id', None)
    if fingerprint(row['payload']) != row['version']:
        raise ValueError('组装历史结果校验失败')
    return row


def catalog(database):
    rows = list(database.assembly_schedule_runs.find({'deleted_at':{'$exists':False}}, {'_id': 0, 'payload': 0}))
    return sorted(rows, key=lambda r:(not r.get('test_case',False), r['name'], r['created_at']))


def save(database, metadata, payload):
    key = metadata['id']
    if not re.fullmatch(r'[A-Za-z0-9_-]{1,100}', key):
        raise ValueError('无效的组装历史标识')
    if fingerprint(payload) != metadata['version']:
        raise ValueError('组装历史结果校验失败')
    try:
        database.assembly_schedule_runs.insert_one({'_id':key, **copy.deepcopy(metadata), 'payload':copy.deepcopy(payload)})
    except DuplicateKeyError:
        existing = read(database, key)
        if existing['version'] != metadata['version']:
            raise ValueError('历史版本不可覆盖，请保存为新结果') from None
        return {k:v for k,v in existing.items() if k!='payload'}
    return copy.deepcopy(metadata)


def migrate(database, directory, *, force=False):
    """Import verified legacy snapshots once, retaining IDs and source files."""
    marker = database.system_settings.find_one({'_id':MIGRATION_ID})
    if marker and not force:
        return {'imported':0, 'already_migrated':True, 'total':database.assembly_schedule_runs.count_documents({})}
    pending=[]
    for path in sorted((directory/'assembly').glob('*/record.json')):
        metadata=json.loads(path.read_text(encoding='utf-8'))
        payload=json.loads((path.parent/'payload.json').read_text(encoding='utf-8'))
        if metadata.get('module')!='assembly' or metadata.get('id')!=path.parent.name or fingerprint(payload)!=metadata['version']:
            raise ValueError('组装旧历史校验失败：'+path.parent.name)
        existing=database.assembly_schedule_runs.find_one({'_id':metadata['id']})
        if existing and existing['version']!=metadata['version']:
            raise ValueError('组装历史ID冲突：'+metadata['id'])
        pending.append((metadata,payload))
    # Validate the whole import before writing; each immutable snapshot is atomic.
    for metadata,payload in pending:
        save(database,metadata,payload)
    result={'imported':len(pending),'total':database.assembly_schedule_runs.count_documents({}),
            'completed_at':datetime.now(timezone.utc).isoformat()}
    database.system_settings.replace_one({'_id':MIGRATION_ID},{'_id':MIGRATION_ID,**result},upsert=True)
    return result
