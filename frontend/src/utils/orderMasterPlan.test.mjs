import test from 'node:test'
import assert from 'node:assert/strict'
import {masterPlanRows,masterPlanWindow} from './orderMasterPlan.js'

const plan={origin_at:1000,batches:[{name:'ORDER-1',rows:[
  {id:'budget',stage:'budget',status:'window',start_at:2000,end_at:10000},
  {id:'production',stage:'production',status:'scheduled',start_at:2300,end_at:4000},
  {id:'assembly',stage:'assembly',status:'pending',start_at:null,end_at:null},
  {id:'delivery',stage:'delivery',status:'pending',start_at:null,end_at:null,window_start:11000,window_end:13000}]}]}

test('pending stages stay visible without inventing production/assembly allocations',()=>{
  const rows=masterPlanRows(plan)
  assert.equal(rows.length,4)
  assert.equal(rows.find(r=>r.stage==='assembly').start_at,null)
  assert.equal(rows.find(r=>r.stage==='budget').end_at,10000)
  assert.ok(rows.every(r=>r.batchName==='ORDER-1'))
})
test('stage filters retain its overall manufacturing window',()=>{
  assert.deepEqual(masterPlanRows(plan,'assembly').map(r=>r.id),['budget','assembly'])
  assert.deepEqual(masterPlanRows(plan,'delivery').map(r=>r.id),['delivery'])
})
test('default range covers original absolute plan dates, including unplanned delivery window',()=>{
  const range=masterPlanWindow(plan)
  assert.ok(range.begin<2000 && range.end>13000)
  assert.ok(range.end<20000)
})
