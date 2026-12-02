import json
from pathlib import Path
from uuid import uuid4

import pytest
from pymongo.errors import PyMongoError
from metaforge.data_foundation.config import FoundationConfig
from metaforge.services import assembly_history
from metaforge.operations import history
from metaforge.operations.sources import fingerprint


@pytest.fixture
def database():
    config=FoundationConfig.from_env()
    assert config.database.startswith('metaforge_pytest_')
    client=config.sync_client()
    try:
        client.admin.command('ping')
    except PyMongoError:
        client.close();pytest.skip('需要隔离MongoDB')
    yield client[config.database]
    client.close()


def test_saved_result_uses_shared_database_without_creating_local_files(database,tmp_path,monkeypatch):
    monkeypatch.setattr(history,'_assembly_database',lambda module:database if module=='assembly' else None)
    monkeypatch.setattr(history,'DIRECTORY',tmp_path)
    key='qa-'+uuid4().hex
    result={'n_agents':1,'gantt':[[[0,1,0,0,0]]],'makespans':[1]}
    saved=history.archive_assembly(result,context={'plan_name':'统一组装计划','origin_at':'2026-11-27T08:00:00+08:00','model_num':'10'})
    assert database.assembly_schedule_runs.find_one({'_id':saved['id']})
    assert not list(tmp_path.iterdir())
    assert history.read_record('assembly',saved['id'])['payload']['input']['model_num']=='10'
    assert saved['id'] in {r['id'] for r in history.records('assembly')}
    payload=history.read_record('assembly',saved['id'])['payload']
    payload['units']=2
    with pytest.raises(ValueError,match='不可覆盖'):
        history.save_record('assembly','修改旧计划',payload,key=saved['id'])
    assert history.read_record('assembly',saved['id'])['payload']['units']==1


def test_legacy_import_is_once_only_and_preserves_record_ids(database,tmp_path):
    key='qa-import-'+uuid4().hex;directory=tmp_path/'assembly'/key;directory.mkdir(parents=True)
    payload={'units':1,'episodes':[[[0,1,0,0,0]]]}
    row={'id':key,'module':'assembly','name':'旧组装计划','created_at':'2026-11-27T00:00:00+00:00','version':fingerprint(payload)}
    (directory/'record.json').write_text(json.dumps(row),encoding='utf-8')
    (directory/'payload.json').write_text(json.dumps(payload),encoding='utf-8')
    database.system_settings.delete_one({'_id':assembly_history.MIGRATION_ID})
    result=assembly_history.migrate(database,tmp_path)
    assert result['imported']==1
    assert assembly_history.read(database,key)['payload']==payload
    assert (directory/'payload.json').is_file()
    # Once migrated, source files are only backups, not a live second database.
    (directory/'payload.json').write_text('{}',encoding='utf-8')
    assert assembly_history.migrate(database,tmp_path)['already_migrated']
    assert assembly_history.read(database,key)['payload']==payload
