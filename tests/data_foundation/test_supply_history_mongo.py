from datetime import datetime, timezone

import numpy as np
import pytest

from test_mongo_integration import foundation
from test_supply_history import inputs, decoder
from metaforge.services import supply_history as history


def test_shared_database_history_preserves_snapshots_after_new_calculation(foundation):
    db = foundation.db
    first = inputs()
    solutions, selected = history.decoded_solutions(np.array([[100, .5, 100, 0], [200, 0, 0, 100]]), decoder, first)
    created = datetime(2026, 11, 26, tzinfo=timezone.utc)
    old = history.save(first, solutions, selected, key='first', name='原计划', database=db, created_at=created)
    first['orders'][0]['items'][0]['quantity'] = 8
    history.save(first, solutions, selected, key='second', name='新计划', database=db)
    loaded = history.detail(old['id'], db)
    assert loaded['payload']['orders'][0]['items'][0]['quantity'] == 5
    assert loaded['payload']['solutions'][0]['batches'][0]['return_at'] == '2026-11-27T18:00:00+08:00'
    assert history.catalog(page_size=1, database=db)['records'][0]['id'] == 'second'
    assert history.catalog(page=2, page_size=1, database=db)['records'][0]['id'] == 'first'
    assert history.catalog(keyword='1001', database=db)['total'] == 2
    assert history.catalog(keyword='原计划', database=db)['total'] == 1
    assert history.catalog(keyword='.*', database=db)['total'] == 0
    with pytest.raises(ValueError, match='不可覆盖'):
        history.save(first, solutions, selected, key='first', database=db)
    # Idempotent recovery does not duplicate the saved result.
    source = {k: v for k, v in loaded['payload'].items() if k not in {'solutions', 'selected_solution_id', 'provenance'}}
    assert history.save(source, solutions, selected, key='first', database=db)['id'] == 'first'
    db.supply_schedule_runs.update_one({'_id': 'first'}, {'$set': {'payload.orders.0.items.0.quantity': 99}})
    with pytest.raises(ValueError, match='校验失败'):
        history.detail('first', db)
