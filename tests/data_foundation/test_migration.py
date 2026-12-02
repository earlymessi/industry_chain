"""Restore verification uses the isolated replica fixture, never the active store."""
import hashlib

from bson import BSON
import pytest

from scripts.data_foundation.migrate import restore_collection
from test_mongo_integration import foundation


def test_resume_restores_missing_rows_and_refuses_changed_or_extra_data(foundation, tmp_path):
    rows = [{'_id':1, 'value':'first'}, {'_id':2, 'value':'second'}]
    raw = b''.join(BSON.encode(row) for row in rows)
    (tmp_path/'source.bson').write_bytes(raw)
    entry = {'file':'source.bson', 'sha256':hashlib.sha256(raw).hexdigest(), 'count':2,
             'target_collection':'legacy_restore_test', 'indexes':[]}
    collection = foundation.db.legacy_restore_test
    collection.insert_one(rows[0])
    restore_collection(foundation.db, entry, tmp_path)
    restore_collection(foundation.db, entry, tmp_path)
    assert collection.count_documents({}) == 2
    collection.update_one({'_id':1},{'$set':{'value':'modified'}})
    with pytest.raises(RuntimeError, match='已被修改'):
        restore_collection(foundation.db, entry, tmp_path)
    assert collection.find_one({'_id':1})['value'] == 'modified'
    collection.replace_one({'_id':1},rows[0])
    collection.insert_one({'_id':3})
    with pytest.raises(RuntimeError, match='数量不一致'):
        restore_collection(foundation.db, entry, tmp_path)
    (tmp_path/'source.bson').write_bytes(raw+b'corruption')
    with pytest.raises(RuntimeError, match='备份摘要'):
        restore_collection(foundation.db, entry, tmp_path)
