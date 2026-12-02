from datetime import datetime,timedelta,timezone
import copy
import numpy as np
from test_mongo_integration import foundation

from metaforge.services import order_flow


def projection_fixture(f):
    origin=datetime(2026,12,1,9,35,tzinfo=timezone.utc)
    f.db.df_order_lines.insert_one(dict(_id='L',product_id='M',source_ref={'order_id':'O','product_id':'3'}))
    program=dict(_id='P',dataset_id='D',status='ready',origin_at=origin,orders=[dict(order_id='O',customer_id='201')],chain_ids=['C'],
        global_batches=[dict(dispatch_start_h=30,return_end_h=200)],supply_parameters={'products':[dict(product_id='3',pallet=1.5)]})
    snapshot=dict(sites=[dict(_id='S',lon=121,lat=31,name='customer')],materials=[dict(_id='M',code='FRIDGE-520')],
        delivery_demands=[dict(_id='DD',order_line_id='L',batch_id='A',chain_id='C',destination_site_id='S',material_id='M',quantity='100',uom='台',
            window_start=origin+timedelta(hours=48),window_end=origin+timedelta(hours=240),service_seconds=300)])
    plan=dict(tasks=[dict(id='T',kind='assembly',order_id='A')],schedule=[dict(task_id='T',end_at=origin.timestamp()+29*3600)])
    return origin,program,snapshot,plan


def test_projection_keeps_multiday_windows_product_units_and_pallet_load(foundation):
    origin,program,snapshot,plan=projection_fixture(foundation)
    rows=order_flow.logistics_rows(foundation,program,snapshot,plan)
    assert len(rows)==1
    row=rows[0]
    assert row['time_origin_at']==origin
    assert row['tw_start']==48*60 and row['tw_end']==240*60
    assert row['demand']==100 and row['load_units']==150
    assert row['depart_not_before']==30*60+10
    assert row['return_not_after_min']==200*60
    assert foundation.db.legacy_delivery_orders.count_documents({})==0  # Reading is pure.


def test_saved_programs_do_not_conflict_on_same_customer_and_day(foundation):
    from metaforge.services.logistics_contract import ensure_order_indexes
    collection=foundation.db.legacy_delivery_orders
    collection.create_index([('day',1),('cust_id',1)],unique=True)
    ensure_order_indexes(collection)
    collection.insert_many([dict(shared_program_id='P1',day=1,cust_id=1),dict(shared_program_id='P2',day=1,cust_id=1)])
    assert collection.count_documents({})==2
    assert 'day_1_cust_id_1' not in collection.index_information()


def test_native_vehicle_route_keeps_departure_loading_window_and_weight():
    from zhenjie.shili_run2 import Customer,Depot,route_cost_and_stats,CFG
    customer=Customer(0,'C',121,31,100,5,(3000,9000),load_units=150,depart_not_before=2800,return_not_after=5000)
    depots=[Depot(0,121,30,(0,10000))]
    cost,stats=route_cost_and_stats(0,0,[0],depots,[customer],np.array([[10]]),np.zeros((1,1)),np.array([[10]]),
        np.array([[200]]),np.zeros((1,1)),np.array([[200]]),{**CFG,'VEHICLE_CAP':180},return_timeline=True)
    assert stats['start_time_min']==2800
    assert stats['timeline'][0]['finish_min']==2800
    assert stats['back_time']==3205
    assert stats['worktime_min']==405
    assert stats['load']==150 and stats['cap_excess']==0
    assert stats['tw_late_min']==stats['depot_late_min']==0


def test_native_input_keeps_plan_travel_times_and_quantities():
    import pandas as pd
    from zhenjie.shili_run2 import load_instance_and_matrices,CFG
    cfg={**CFG,'T':1,'N_DEPOTS':1,'DEPOT_COORDS':[(121,30)],'NETWORK_MODE':'simulation',
        'WORK_MINUTES':20000,'DEPOT_TW':(0,20000),'SHARED_PLAN':True,'SHARED_DEPOT_SITE':'D',
        'SHARED_TRAVEL_SECONDS':{'D|C':60000,'C|D':72000}}
    frame=pd.DataFrame([dict(cust_id=1,lon=121.1,lat=30.1,demand=100,service=5,tw_start=2000,tw_end=18000,
        load_units=150,depart_not_before=1100,return_not_after_min=19000,destination_site_id='C')])
    instance=load_instance_and_matrices(cfg,[frame])
    customer=instance['customers_days_active'][0][0]
    assert customer.demand==100 and customer.load_units==150
    assert instance['mats_days'][0]['time_dc_min'][0,0]==1000
    assert instance['mats_days'][0]['time_cd_min'][0,0]==1200


def test_vehicle_capacity_from_unified_decimal_is_never_replaced_by_twenty(foundation):
    from bson.decimal128 import Decimal128
    from metaforge.services.supply_params import fleet_specs
    foundation.db.df_resources.insert_one(dict(_id='R',name='vehicle',capacity=Decimal128('180'),capacity_uom='托盘'))
    program=dict(status='ready',delivery_vehicle_codes=['delivery_1'],resources={'delivery_1':'R'})
    assert fleet_specs(foundation=foundation,program=program)['VEHICLE_CAP']==180
