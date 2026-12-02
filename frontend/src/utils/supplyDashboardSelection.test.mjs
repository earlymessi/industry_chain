import test from 'node:test'
import assert from 'node:assert/strict'
import {chooseSupplySolution,readSupplySelection,saveSupplySelection,SUPPLY_SELECTION_KEY} from './supplyDashboardSelection.js'

test('loaded record and solution survive a later visit',()=>{
  const data=new Map(),storage={getItem:k=>data.get(k),setItem:(k,v)=>data.set(k,v)}
  saveSupplySelection(storage,'saved-plan',2)
  assert.deepEqual(readSupplySelection(storage),{recordId:'saved-plan',solutionId:2})
  assert.equal(JSON.parse(data.get(SUPPLY_SELECTION_KEY)).solutionId,2)
})

test('corrupt or unavailable storage does not prevent loading plans',()=>{
  for(const raw of ['broken','null','{"solutionId":1}','{"recordId":"../bad","solutionId":1}','{"recordId":"valid","solutionId":0}']){
    assert.equal(readSupplySelection({getItem:()=>raw}),null)
  }
  assert.equal(readSupplySelection(null),null)
  assert.doesNotThrow(()=>saveSupplySelection(null,'saved',1))
})

test('unknown saved solution falls back to the plan default',()=>{
  const record={payload:{selected_solution_id:2,solutions:[{id:1},{id:2}]}}
  assert.equal(chooseSupplySolution(record,'1'),1)
  assert.equal(chooseSupplySolution(record,999),2)
  assert.equal(chooseSupplySolution(record),2)
  assert.equal(chooseSupplySolution({payload:{selected_solution_id:99,solutions:[{id:1}]}},99),1)
})
