"""Inspect or --apply the verified example fleet repair, with a full backup.

Does not change orders, quantities, delivery windows, product parameters or
immutable histories. Recalculation goes through the normal batch API.
"""
from __future__ import annotations

import argparse
from datetime import datetime, timezone
import json
from pathlib import Path
import shutil
import sys
from uuid import uuid4

ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT/'src'), str(ROOT/'Scheduletool')]
from dotenv import load_dotenv
load_dotenv(ROOT/'.env', override=False)
from bson import json_util
from metaforge.data_foundation.runtime import configured
from metaforge.services.supply_demo import SCENARIO, reserved_fleet, correct_seed_travel


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument('--apply', action='store_true')
    args = parser.parse_args()
    foundation = configured()
    if foundation is None:
        raise ValueError('统一数据库未就绪')
    database = foundation.db
    ids = json.loads((ROOT/'Scheduletool/Scheduletool/result/excel/last_batch_order_ids.json').read_text(encoding='utf-8'))
    orders = list(database.legacy_supply_orderinfo.find({'order_id':{'$in':ids}}))
    items = list(database.legacy_supply_order_items.find({'order_id':{'$in':ids}}))
    if len(orders) != 5 or any(row.get('seed_tag') != 'fridge_chain_clean_v1' for row in orders):
        raise ValueError('当前数据不是已核实的5单冰箱示例，拒绝自动修改')
    if len(items) != 5 or sum(int(row['quantity']) for row in items) != 400:
        raise ValueError('示例需求已变化，拒绝自动覆盖')
    from metaforge.services.order_flow import current
    program = current(foundation)
    if not program or not program.get('origin_at'):
        raise ValueError('缺少原计划起点，不能猜测车辆可用日期')
    origin = program['origin_at']
    old_fleet = list(database.legacy_supply_vehicleinf.find())
    if old_fleet and all(row.get('scenario') == SCENARIO for row in old_fleet):
        print(json.dumps(dict(already_applied=True, order_ids=ids, origin_at=origin)))
        return
    matrix = database.legacy_supply_travel_time_matrix.find_one({'matrix_id':'default'})
    new_fleet, new_matrix = reserved_fleet(old_fleet, origin), correct_seed_travel(matrix)
    summary = dict(scenario=SCENARIO, order_ids=ids, order_count=5, total_units=400,
        window_days=12, origin_at=origin, objective_names=['total_cost','delivery_penalty'],
        vehicles=[{k:r.get(k) for k in ('vehicle_id','vehicle_name','capacity','constcost','varcost','available_at','availability_note')} for r in new_fleet])
    if not args.apply:
        print(json.dumps(summary, ensure_ascii=False, indent=2))
        return
    folder = ROOT/'.integration'/('pareto-recovery-backup-'+datetime.now(timezone.utc).strftime('%Y%m%dT%H%M%SZ')+'-'+uuid4().hex[:6])
    folder.mkdir(parents=True)
    backup = dict(orders=orders, items=items, vehicles=old_fleet, matrix=matrix,
        solver_settings=list(database.supply_solver_settings.find()),
        flow_settings=list(database.order_flow_settings.find()))
    (folder/'database.json').write_text(json_util.dumps(backup, ensure_ascii=False, indent=2), encoding='utf-8')
    shutil.copytree(ROOT/'Scheduletool/Scheduletool/result', folder/'native_result')
    with database.client.start_session() as mongo_session:
        with mongo_session.start_transaction():
            for row in new_fleet:
                identity = row.pop('_id')
                database.legacy_supply_vehicleinf.update_one({'_id':identity}, {'$set':row}, session=mongo_session)
            identity = new_matrix.pop('_id')
            database.legacy_supply_travel_time_matrix.update_one({'_id':identity}, {'$set':new_matrix}, session=mongo_session)
            database.supply_solver_settings.update_one({'_id':'active'},
                {'$set':{'settings':{'seed':42,'max_iteration':100,'population_num':500}}}, upsert=True, session=mongo_session)
    summary['backup_directory'] = str(folder)
    (ROOT/'.integration/pareto-recovery-applied.json').write_text(json.dumps(summary, ensure_ascii=False, indent=2), encoding='utf-8')
    print(json.dumps(summary, ensure_ascii=False, indent=2))


if __name__ == '__main__':
    main()
