import copy
import math
import pytest
from metaforge.data_foundation.compiler import solve
from metaforge.data_foundation.errors import FoundationError


def case():
    origin=1800000000.0
    plan=dict(id='precision',name='precision',source='test',start_at=origin,mode='simulation',
        orders=[dict(id='O',name='O',quantity=1,priority=10,due_at=None,fulfillment_stage='production',completion_task_ids=['T'])],
        resources=[dict(id=m,name=m,kind='production',capacity=1,location='F',working_windows=[[origin,origin+100]]) for m in ['M1','M2']],
        tasks=[dict(id='T',name='T',kind='production',order_id='O',quantity=1,release_at=origin,duration_mode='batch',
            alternatives=[dict(resource_id=m,duration_seconds=10) for m in ['M1','M2']],predecessors=[],inputs=[],outputs=[])],
        stock=[],supplies=[],routes=[],route_groups=[],travel_seconds={},
        schedule=[dict(task_id='T',resource_id='M1',start_at=origin,end_at=origin+10)])
    return plan,dict(chain={'_id':'C'},source_hash='precision')


def test_sub_microsecond_epoch_rounding_keeps_exact_published_times():
    plan,snapshot=case()
    row=plan['schedule'][0];row['end_at']=math.nextafter(row['end_at'],math.inf)
    old=copy.deepcopy(row)
    solved,report=solve(plan,snapshot,'original',[old])
    assert report['passed']
    assert solved['schedule'][0]['start_at']==old['start_at']
    assert solved['schedule'][0]['end_at']==old['end_at']


@pytest.mark.parametrize('change',['second','machine','overlap'])
def test_real_changes_and_machine_conflicts_are_still_rejected(change):
    plan,snapshot=case();frozen=copy.deepcopy(plan['schedule'])
    if change=='second':frozen[0]['end_at']+=1
    elif change=='machine':frozen[0]['resource_id']='M2'
    else:
        task=copy.deepcopy(plan['tasks'][0]);task['id']='T2';plan['tasks'].append(task)
        row={**frozen[0],'task_id':'T2'};plan['schedule'].append(row);frozen.append(row)
    with pytest.raises(FoundationError) as err:solve(plan,snapshot,'original',frozen)
    assert err.value.code==('SCHEDULE_INVALID' if change=='overlap' else 'UPSTREAM_FROZEN')


def material_case(produced=20):
    plan,snapshot=case();origin=plan['start_at']
    plan['resources']+=[dict(id='V',name='V',kind='vehicle',capacity=20,capacity_uom='件',location='F',working_windows=[[origin,origin+100]]),
        dict(id='S',name='S',kind='assembly',capacity=1,location='A',working_windows=[[origin,origin+100]])]
    plan['tasks'][0]['outputs']=[dict(material_id='P',location='F',quantity=produced)]
    plan['schedule'][0]['end_at']=math.nextafter(origin+10,math.inf)
    plan['orders'].append(dict(id='O2',name='assembly',quantity=1,priority=10,due_at=None,fulfillment_stage='production',completion_task_ids=['ASM']))
    plan['tasks']+=[dict(id='SHIP',name='入厂运输',kind='transport',quantity=20,release_at=origin,duration_mode='batch',
        alternatives=[dict(resource_id='V',duration_seconds=5)],predecessors=['T'],from_node='F',to_node='A',load_units=20,load_uom='件',
        inputs=[dict(material_id='P',location='F',quantity=20)],outputs=[dict(material_id='P',location='A',quantity=20)]),
        dict(id='ASM',name='组装',kind='assembly',order_id='O2',quantity=1,release_at=origin,duration_mode='batch',
        alternatives=[dict(resource_id='S',duration_seconds=5)],predecessors=['SHIP'],
        inputs=[dict(material_id='P',location='A',quantity=20)],outputs=[])]
    return plan,snapshot


def test_transport_waits_for_exact_published_completion_not_recomputed_float():
    plan,snapshot=material_case();frozen=copy.deepcopy(plan['schedule'])
    result,report=solve(plan,snapshot,'original',frozen)
    rows={r['task_id']:r for r in result['schedule']}
    assert report['passed']
    assert rows['T']['end_at']==frozen[0]['end_at']
    assert rows['SHIP']['start_at']>=rows['T']['end_at']
    assert rows['ASM']['start_at']>=rows['SHIP']['end_at']


def test_published_short_supply_still_blocks_transport():
    plan,snapshot=material_case(produced=19)
    with pytest.raises(ValueError,match='缺少可分配物料'):solve(plan,snapshot,'original',plan['schedule'])


def test_near_future_receipt_cannot_be_spent_before_its_timestamp():
    from metaforge.operations.coordinator import _material_ready
    task=dict(inputs=[dict(material_id='P',location='F',quantity=20)])
    assert _material_ready(task,'M',1-5e-8,{}, {'F|P':[(1,20)]})==1
