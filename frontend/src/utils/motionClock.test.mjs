import test from 'node:test'
import assert from 'node:assert/strict'
import {advanceMotionClock,motionWindows} from './motionClock.js'
import {createSimulationClock} from './simulationClock.js'
const windows=[{start:.1,end:.11,seconds:8}]
const near=(a,b)=>assert.ok(Math.abs(a-b)<1e-10,`${a} != ${b}`)
test('frontend follows the backend shared clock across speed boundaries',()=>{
  near(advanceMotionClock(0,1.2,300,windows,1),.1)
  near(advanceMotionClock(0,5.2,300,windows,1),.105)
  near(advanceMotionClock(0,9.2,300,windows,1),.11)
  near(advanceMotionClock(0,10.4,300,windows,1),.21)
})
test('snapshot interpolation retains motion slowdown and pause',()=>{
  const c=createSimulationClock()
  const state={status:'running',plan_id:'a',started_at_wall:'epoch',sim_time:.1,sim_speed:300,makespan:1,motion_windows:windows}
  c.update(state,0);near(c.sample(4000),.105)
  c.update({...state,status:'paused',sim_time:.105},4000);near(c.sample(9000),.105)
})
test('motion profile excludes idle and machining intervals',()=>{
  const model={agvs:[{segments:[{kind:'loaded',start:1,end:1.01}]}],staff:[{segments:[{kind:'walk',start:0,end:.01},{kind:'work',start:.01,end:1}]}]}
  assert.deepEqual(motionWindows(model),[{start:1,end:1.01,seconds:8},{start:0,end:.01,seconds:4}])
})
