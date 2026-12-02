import test from 'node:test'
import assert from 'node:assert/strict'
import {routeAllowance,changeAgvAllowance} from './agvTiming.js'
test('route-derived AGV time includes all alternative-machine pairs',()=>{
  const a={machine_id:0},b={machine_id:1,machine_options_text:'1,2'}
  const routes=[{from_machine:0,to_machine:1,travel_minutes:5},{from_machine:0,to_machine:2,travel_minutes:10}]
  assert.equal(routeAllowance(a,b,routes),1/6)
  assert.equal(routeAllowance(a,b,routes.slice(0,1)),null)
})
test('manual total and parameter-derived total add AGV only once',()=>{
  const row={duration:1,agv_time:.25};changeAgvAllowance(row,{},0);assert.equal(row.duration,1.25)
  row.agv_time=.5;changeAgvAllowance(row,{},.25);assert.equal(row.duration,1.5)
  const auto={duration:9,setup_time:.5,unit_time:.1,agv_time:.25}
  changeAgvAllowance(auto,{quantity:10},0);assert.equal(auto.duration,1.75)
})
test('route changes preserve manually entered total even with process parameters retained',()=>{
  const row={duration:2,setup_time:.5,unit_time:.1,agv_time:.5,duration_input_mode:'manual'}
  changeAgvAllowance(row,{quantity:10},.25)
  assert.equal(row.duration,2.25)
  row.duration_input_mode='parameters'
  changeAgvAllowance(row,{quantity:10},.5)
  assert.equal(row.duration,2)
})
