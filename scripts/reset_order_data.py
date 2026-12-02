"""Back up active business data, clear old results, and seed one consistent order set."""
import argparse,hashlib,json,shutil,socket,sys
from datetime import datetime,timezone
from pathlib import Path
ROOT=Path(__file__).resolve().parents[1];sys.path[:0]=[str(ROOT/'src'),str(ROOT)]
from dotenv import load_dotenv,set_key
from bson import BSON,json_util
from metaforge.data_foundation.config import FoundationConfig
from metaforge.data_foundation.indexes import ensure_indexes
from metaforge.services.order_flow import road_seconds


def main():
    parser=argparse.ArgumentParser();parser.add_argument('--apply',action='store_true');args=parser.parse_args()
    load_dotenv(ROOT/'.env',override=True);config=FoundationConfig.from_env()
    with config.sync_client() as c:
        db=c[config.database]
        targets=[n for n in db.list_collection_names() if n.startswith(('df_','operations_','order_flow_','legacy_')) and n not in {'legacy_supply_users','df_migration_batches'}]
        targets += [n for n in ('work_orders','production_execution','assembly_readiness','orchestrator_sessions','hitl_pending','resource_config','maintenance_orders','schedule_tasks','agv_tasks') if n in db.list_collection_names()]
        if not args.apply:
            print(json.dumps({'dry_run':True,'collections':targets,'database':db.name},ensure_ascii=False));return
        with socket.socket() as probe:
            if probe.connect_ex(('127.0.0.1',8008))==0:raise RuntimeError('请先停止主后端，备份和清理期间不能有业务写入')
        backup=ROOT/'.integration'/('order-data-backup-'+datetime.now().strftime('%Y%m%d-%H%M%S'));backup.mkdir(parents=True)
        manifest={'collections':[],'files':[],'purpose':'用户授权清理旧结果，统一为共用订单数据'}
        for name in sorted(set(targets+['machines_layout','materials_inventory'])):
            path=backup/(name+'.bson');hasher=hashlib.sha256();count=0
            with path.open('xb') as stream:
                for row in db[name].find().sort('_id',1):
                    raw=BSON.encode(row);stream.write(raw);hasher.update(raw);count+=1
            with path.open('rb') as saved:
                if hashlib.file_digest(saved,'sha256').hexdigest()!=hasher.hexdigest():raise RuntimeError('备份校验失败，未执行删除')
            manifest['collections'].append({'collection':name,'count':count,'sha256':hasher.hexdigest(),'indexes':list(db[name].list_indexes())})
        for relative in ('data/module_history','data/integration','Scheduletool/Scheduletool/result','MASA-QMIX/my_data_and_graph/historydata','MASA-QMIX/visual_outputs'):
            source=(ROOT/relative).resolve()
            if not source.is_relative_to(ROOT.resolve()):raise RuntimeError('备份路径越界')
            if source.is_dir():shutil.copytree(source,backup/'files'/relative)
        # These are generated result artifacts; the UI HTML, code, weights and knowledge base are retained.
        import zhenjie.app as logistics
        generated=[p for p in (ROOT/'zhenjie').iterdir() if p.is_file() and (p.name.startswith('customers_day') and p.suffix=='.csv' or p.name in {logistics.engine.CFG[k] for k in logistics.OUTPUT_PATH_KEYS} or p.name in {'operations_result_manifest.json','road_matrices.json'})]
        for file in generated:
            dest=backup/'files/zhenjie'/file.name;dest.parent.mkdir(parents=True,exist_ok=True);shutil.copy2(file,dest)
            manifest['files'].append(str(file.relative_to(ROOT)))
        (backup/'manifest.json').write_text(json_util.dumps(manifest,ensure_ascii=False,indent=2),encoding='utf-8')
        for name in targets:db[name].delete_many({})
        for relative in ('data/module_history','MASA-QMIX/my_data_and_graph/historydata','MASA-QMIX/visual_outputs'):
            path=(ROOT/relative).resolve()
            assert path.is_relative_to(ROOT.resolve()) and path!=ROOT.resolve()
            if path.is_dir():shutil.rmtree(path)
        for file in generated:
            assert file.resolve().is_relative_to((ROOT/'zhenjie').resolve());file.unlink()
        output=(ROOT/'Scheduletool/Scheduletool/result').resolve()
        for file in output.rglob('*'):
            if file.is_file() and file.suffix.lower() in {'.xlsx','.npy','.json','.csv','.png','.npz'}:
                assert file.resolve().is_relative_to(output);file.unlink()
        now=datetime.now(timezone.utc)
        db.order_flow_settings.insert_one({'_id':'active','enabled':True,'created_at':now})
        customers=[dict(customer_id='0',customer_name='嘉兴冰箱总装厂',address_X=121.12,address_Y=30.75,is_factory=True),
            dict(customer_id='101',customer_name='上海经销商',address_X=121.47,address_Y=31.23,is_factory=False),
            dict(customer_id='102',customer_name='苏州经销商',address_X=120.59,address_Y=31.30,is_factory=False)]
        db.legacy_supply_customerinfo.insert_many(customers)
        db.legacy_supply_productinf.insert_one(dict(product_id='1',product_name='320L双门冰箱',takt=1.0,pc=100,pallet=1))
        db.legacy_supply_vehicleinf.insert_many([dict(vehicle_id=str(i),capacity=20,constcost=200,varcost=10) for i in (1,2)])
        for oid,cid in [('1001','101'),('1002','102')]:
            from metaforge.services.order_dates import BEIJING
            from datetime import timedelta
            origin=now.astimezone(BEIJING).replace(hour=8,minute=0,second=0,microsecond=0)
            db.legacy_supply_orderinfo.insert_one(dict(order_id=oid,customer_id=cid,
                order_time_start=(origin+timedelta(hours=30)).isoformat(timespec='minutes'),
                order_time_end=(origin+timedelta(hours=34)).isoformat(timespec='minutes'),delivery_time_type='datetime',created_at=now))
            db.legacy_supply_order_items.insert_one(dict(order_id=oid,product_id='1',quantity=5))
        coords=[dict(lon=c['address_X'],lat=c['address_Y']) for c in customers[1:]];factory=dict(lon=121.12,lat=30.75)
        def triple(a,b):
            t=road_seconds(a,b)/3600;return [round(t*.85,5),round(t,5),round(t*1.15,5)]
        db.legacy_supply_travel_time_matrix.insert_one(dict(matrix_id='default',customer_ids=['101','102'],factory_to=[triple(factory,c) for c in coords],
            retail_to=[[[0,0,0] if i==j else triple(a,b) for j,b in enumerate(coords)] for i,a in enumerate(coords)]))
        from metaforge.services.assembly_readiness import load_purchased_parts_catalog
        state={'materials':{p['id']:{'on_hand':100} for p in load_purchased_parts_catalog()['parts']},'deliveries':[],'updated_at':now.isoformat()}
        state['materials']['foam_corner']={'on_hand':100}
        db.legacy_purchased_supply.insert_one({'_id':'state','state':state})
        # Keep original layout/health attributes, use four production devices matching the new routing.
        db.machines_layout.delete_many({'id':{'$gte':4}})
        for index,name in enumerate(('箱体成型设备','箱体精加工设备','门体成型设备','门体精加工设备')):
            db.machines_layout.update_one({'id':index},{'$set':{'name':name,'group':'MFG','status':'idle'},'$setOnInsert':{'x':index*60,'y':0,'z':0}},upsert=True)
        from metaforge.services.resource_config import default_resource_config
        db.resource_config.replace_one({'_id':'global_config'},default_resource_config(),upsert=True)
        db.agv_fleet.update_many({}, {'$set':{'status':'idle','location':-1}})
        ensure_indexes(db)
        set_key(str(ROOT/'.env'),'SCHEDULETOOL_ITERATIONS','10');set_key(str(ROOT/'.env'),'SCHEDULETOOL_POPULATION','50')
        print(json.dumps({'backup':str(backup),'cleared_collections':len(targets),'orders':2,'product':'320L双门冰箱','units':10},ensure_ascii=False))

if __name__=='__main__':main()
