import test from 'node:test'
import assert from 'node:assert/strict'
import { energyMinuteSeries } from './energyMinutes.js'

test('ten minutes at six kW consumes one kWh, not a rounded full hour',()=>{
  const r=energyMinuteSeries([{machine_id:0,start:0,end:1/6}],()=>6,()=>2)
  assert.equal(r.power.length,10)
  assert.ok(Math.abs(r.energy-1)<1e-10)
  assert.ok(Math.abs(r.cost-2)<1e-10)
})
test('fractional-minute operations and parallel equipment retain physical energy',()=>{
  const r=energyMinuteSeries([{machine_id:0,start:0,end:1/120},{machine_id:1,start:0,end:1/120}],()=>6,()=>1)
  assert.ok(Math.abs(r.energy-.1)<1e-10)
  assert.equal(r.power[0],6)
})
