"""Immutable KDCEA input/output snapshots in the shared business database."""
from __future__ import annotations

import copy
import hashlib
import json
import re
from datetime import datetime, timedelta, timezone
from uuid import uuid4

import numpy as np
from pymongo.errors import DuplicateKeyError

from metaforge.services.order_dates import absolute_date, delivery_window


def plain(value):
    if isinstance(value, dict):
        return {str(k): plain(v) for k, v in value.items() if k != '_id'}
    if isinstance(value, (list, tuple)):
        return [plain(v) for v in value]
    if isinstance(value, datetime):
        return value.isoformat()
    if hasattr(value, 'tolist'):
        return plain(value.tolist())
    if hasattr(value, 'item'):
        return value.item()
    return value


def fingerprint(payload):
    return hashlib.sha256(json.dumps(payload, ensure_ascii=False, sort_keys=True,
                                     separators=(',', ':'), allow_nan=False).encode()).hexdigest()


def input_snapshot(order_pairs, items, products, vehicles, customers, travel_rows, origin, solver):
    """Capture inputs before calculation; later source edits cannot rewrite history."""
    products = sorted(copy.deepcopy(products), key=lambda p: str(p.get('product_id', '')))
    vehicles = sorted(copy.deepcopy(vehicles), key=lambda p: str(p.get('vehicle_id', '')))
    names = {str(p['product_id']): p['product_name'] for p in products}
    customer_names = {str(c['customer_id']): c['customer_name'] for c in customers}
    orders = []
    for oid, order in order_pairs:
        start, end = delivery_window(order['order_time_start'], order['order_time_end'])
        orders.append(dict(order_id=str(oid), customer_id=str(order['customer_id']),
            customer_name=customer_names.get(str(order['customer_id']), str(order['customer_id'])),
            window_start=start, window_end=end,
            items=[dict(product_id=str(it['product_id']), product_name=names.get(str(it['product_id']), str(it['product_id'])),
                        quantity=int(it['quantity'])) for it in items.get(str(oid), [])]))
    return plain(dict(schema_version=1, time_unit='minutes', timezone='Asia/Shanghai',
        origin_at=absolute_date(origin).isoformat(timespec='minutes'), orders=orders,
        parameters=dict(products=[dict(product_id=p['product_id'], name=p['product_name'],
            takt_minutes=float(p['takt']) * 60, production_cost=float(p['pc']), pallet=float(p['pallet'])) for p in products],
            vehicles=[dict(vehicle_id=v['vehicle_id'], capacity=float(v['capacity']),
                fixed_cost=float(v['constcost']), variable_cost=float(v['varcost']),
                available_at=v.get('available_at'), name=v.get('vehicle_name'),
                availability_note=v.get('availability_note')) for v in vehicles],
            travel_customer_ids=[o['customer_id'] for o in orders],
            travel_minutes=np.asarray(travel_rows, dtype=float) * 60, solver=copy.deepcopy(solver))))


def vehicle_batches_compatible(batches):
    intervals={}
    for batch in batches:
        if 'vehicle_id' not in batch:continue
        start=float(batch['dispatch_start_h']) if 'dispatch_start_h' in batch else absolute_date(batch['dispatch_at']).timestamp()
        end=float(batch['return_end_h']) if 'return_end_h' in batch else absolute_date(batch['return_at']).timestamp()
        intervals.setdefault(str(batch['vehicle_id']),[]).append((start,end))
    return all(all(a[1]<=b[0]+1e-7 for a,b in zip(sorted(rows),sorted(rows)[1:])) for rows in intervals.values())


def select_solution(metrics,solutions=None):
    """Hard delivery windows take precedence over the cost/penalty display rank."""
    objectives=np.asarray(metrics,dtype=float)[:,:2]
    feasible=np.flatnonzero(objectives[:,1]<=1e-7)
    if solutions is not None:
        feasible=np.asarray([i for i in feasible if vehicle_batches_compatible(solutions[i]['batches'])],dtype=int)
    if len(feasible):return int(feasible[np.argmin(objectives[feasible,0])])
    return int(np.lexsort((objectives[:,0],objectives[:,1]))[0])


def decoded_solutions(metrics, decoder, inputs):
    """Store every sorted Pareto solution with the same IDs as the original UI."""
    origin = absolute_date(inputs['origin_at'])
    orders = inputs['orders']
    products = inputs['parameters']['products']
    vehicles = inputs['parameters']['vehicles']
    at = lambda hours: (origin + timedelta(hours=float(hours))).isoformat(timespec='seconds')
    solutions = []
    for index, scores in enumerate(metrics):
        decoded = decoder(index)
        windows, starts, ends, departures = decoded[2], decoded[6], decoded[7], decoded[8]
        timeline, batches = [], []
        for batch_index, nodes in enumerate(windows['nodes']):
            selected_orders = [orders[int(n)]['order_id'] for n in nodes]
            vehicle_index = int(windows['vehicle'][batch_index])
            vehicle = str(vehicles[vehicle_index]['vehicle_id'])
            release = float(np.mean(departures['start'][batch_index]))
            returned = float(np.max(departures['end'][batch_index]))
            batches.append(dict(batch=batch_index + 1, order_ids=selected_orders, vehicle_id=vehicle,
                production_start_at=at(np.min(starts[:, batch_index])),
                production_end_at=at(np.max(ends[:, batch_index])), dispatch_at=at(release), return_at=at(returned)))
            for product_index in range(starts.shape[0]):
                begin, end = float(starts[product_index, batch_index]), float(ends[product_index, batch_index])
                if end > begin:
                    name = str(products[product_index]['name'])
                    timeline.append(dict(id=f'p-{batch_index}-{product_index}', name=f'批次{batch_index + 1} · {name}',
                        resource='生产预算 · ' + name, start=begin * 60, end=end * 60))
            timeline.append(dict(id=f'd-{batch_index}', name='配送 · 订单' + '、'.join(selected_orders),
                resource='车辆' + vehicle, start=release * 60, end=returned * 60))
        solutions.append(dict(id=index + 1, cost=float(scores[0]), penalty_minutes=float(scores[1]) * 60,
            cost_rank=float(scores[2]), time_rank=float(scores[3]), batches=batches, timeline=timeline))
    if not solutions:
        raise ValueError('优化结果为空，无法保存历史')
    return solutions, select_solution(metrics,solutions) + 1


def collection(database=None):
    if database is None:
        from metaforge.data_foundation.runtime import configured
        service = configured()
        if service is None:
            raise ValueError('统一数据库未就绪，无法读取供应链历史')
        database = service.db
    return database.supply_schedule_runs


def save(inputs, solutions, selected_id, *, key=None, name=None, database=None, created_at=None, provenance='calculation'):
    payload = plain(dict(**copy.deepcopy(inputs), solutions=solutions, selected_solution_id=selected_id, provenance=provenance))
    if not payload['orders'] or not solutions or selected_id not in {s['id'] for s in solutions}:
        raise ValueError('历史结果缺少订单或有效方案')
    version = fingerprint(payload)
    created_at = created_at or datetime.now(timezone.utc)
    key = key or uuid4().hex
    coll = collection(database)
    old = coll.find_one({'_id': key})
    if old:
        if old['version'] != version:
            raise ValueError('历史快照不可覆盖')
        return metadata(old)
    selected = next(s for s in solutions if s['id'] == selected_id)
    row = dict(_id=key, name=name or '订单计划 ' + absolute_date(created_at).strftime('%Y%m%d %H%M%S'),
        created_at=created_at, origin_at=payload['origin_at'], order_ids=[o['order_id'] for o in payload['orders']],
        order_count=len(payload['orders']), units=sum(i['quantity'] for o in payload['orders'] for i in o['items']),
        solution_count=len(solutions), selected_solution_id=selected_id, cost=selected['cost'],
        penalty_minutes=selected['penalty_minutes'], version=version, payload=payload)
    try:
        coll.insert_one(row)
    except DuplicateKeyError:
        old = coll.find_one({'_id': key})
        if old is None or old['version'] != version:
            raise ValueError('历史快照不可覆盖') from None
        return metadata(old)
    return metadata(row)


def metadata(row):
    return plain(dict(id=str(row['_id']), **{k: v for k, v in row.items() if k not in {'_id', 'payload'}}))


def catalog(page=1, page_size=20, keyword='', database=None):
    if page < 1 or page_size < 1 or page_size > 100:
        raise ValueError('无效的分页参数')
    coll = collection(database)
    pattern = re.escape(keyword.strip()[:100])
    query = {'$or': [{'name': {'$regex': pattern, '$options': 'i'}}, {'order_ids': {'$regex': pattern}}]} if pattern else {}
    query['invalidated'] = {'$ne': True}
    query['deleted_at'] = {'$exists': False}
    rows = coll.find(query, {'payload': 0}).sort([('created_at', -1), ('_id', -1)]).skip((page - 1) * page_size).limit(page_size)
    return dict(records=[metadata(row) for row in rows], total=coll.count_documents(query))


def detail(key, database=None):
    if not re.fullmatch(r'[A-Za-z0-9_-]{1,100}', key):
        raise ValueError('无效的历史结果标识')
    row = collection(database).find_one({'_id': key})
    if row is None:
        raise ValueError('历史结果不存在')
    if row.get('invalidated'):
        raise ValueError('该历史结果经复核存在方案与目标值错配，已停用，请选择重新计算的结果')
    if fingerprint(row['payload']) != row['version']:
        raise ValueError('历史快照校验失败，拒绝加载')
    return dict(**metadata(row), payload=row['payload'])
