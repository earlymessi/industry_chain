"""Convert historical supply-order windows to absolute dates, with verified backup.

Dry run by default. --apply updates only order delivery fields; saved plans and
ongoing executions retain their dates, versions and progress.
"""
import argparse
import hashlib
import json
import sys
from datetime import datetime, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT / 'src'), str(ROOT)]
from bson import json_util
from dotenv import load_dotenv
from metaforge.data_foundation.config import FoundationConfig
from metaforge.services.order_dates import BEIJING, absolute_date, migrate_window


def order_origin(order, programs, active_id):
    linked = [p for p in programs if any(str(o['order_id']) == str(order['order_id']) for o in p.get('orders', []))]
    linked.sort(key=lambda p: (p['_id'] == active_id, str(p.get('created_at', ''))), reverse=True)
    if linked:
        origin = linked[0]['origin_at']
        # MongoDB datetime values are UTC, even when returned without tzinfo.
        if isinstance(origin, datetime) and origin.tzinfo is None:
            origin = origin.replace(tzinfo=timezone.utc)
        return absolute_date(origin), 'saved_program:' + linked[0]['_id']
    created = order.get('created_at')
    if not isinstance(created, datetime):
        raise ValueError('未排程订单缺少创建日期，无法可靠迁移：' + str(order['order_id']))
    # Legacy db.create encoded Beijing datetime.now() as BSON UTC without conversion.
    # Keep its stored calendar day even when the client decodes it as aware UTC.
    day = created.replace(tzinfo=BEIJING)
    return day.replace(hour=8, minute=0, second=0, microsecond=0), 'unscheduled_creation_day_08:00_Beijing'


def changes_for(order, programs, active_id):
    try:
        start, end = migrate_window({**order, 'delivery_time_type': 'datetime'}, None)
        metadata = {}
    except ValueError:
        origin, basis = order_origin(order, programs, active_id)
        start, end = migrate_window(order, origin)
        metadata = {'absolute_delivery_migration': dict(origin_at=origin.isoformat(), basis=basis,
                    original_start_hours=order['order_time_start'], original_end_hours=order['order_time_end'])}
    values = dict(order_time_start=start, order_time_end=end, delivery_time_type='datetime', **metadata)
    return values if any(order.get(k) != v for k, v in values.items()) else None


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--apply', action='store_true')
    args = parser.parse_args()
    load_dotenv(ROOT / '.env', override=True)
    config = FoundationConfig.from_env()
    with config.sync_client() as client:
        db = client[config.database]
        orders = list(db.legacy_supply_orderinfo.find())
        programs = list(db.order_flow_programs.find({}, {'orders': 1, 'origin_at': 1, 'created_at': 1}))
        active = db.order_flow_settings.find_one({'_id': 'active'}) or {}
        changes = [(order, changes_for(order, programs, active.get('program_id'))) for order in orders]
        changes = [(order, fields) for order, fields in changes if fields]
        report = {'dry_run': not args.apply, 'orders': len(changes), 'windows': [dict(order_id=o['order_id'], **v) for o, v in changes]}
        if args.apply and changes:
            backup = ROOT / '.integration' / ('absolute-order-dates-' + datetime.now().strftime('%Y%m%d-%H%M%S-%f') + '.json')
            backup.parent.mkdir(exist_ok=True)
            raw = json_util.dumps(dict(orders=orders, programs=programs, active=active), ensure_ascii=False, indent=2).encode('utf-8')
            backup.write_bytes(raw)
            if hashlib.sha256(backup.read_bytes()).digest() != hashlib.sha256(raw).digest():
                raise RuntimeError('备份校验失败，未修改数据')
            with client.start_session() as session, session.start_transaction():
                for old, fields in changes:
                    result = db.legacy_supply_orderinfo.update_one(
                        {'_id': old['_id'], 'order_time_start': old['order_time_start'], 'order_time_end': old['order_time_end']},
                        {'$set': fields}, session=session)
                    if result.matched_count != 1:
                        raise RuntimeError('迁移期间订单发生变化，事务已回滚')
            report['backup'] = str(backup.relative_to(ROOT))
        print(json.dumps(report, ensure_ascii=False, indent=2))


if __name__ == '__main__':
    main()
