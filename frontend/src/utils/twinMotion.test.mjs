import test from 'node:test'
import assert from 'node:assert/strict'
import {samplePath,sampleActor,makeWorkshopRouter,buildTwinMotion,pathLength} from './twinMotion.js'
import {createSimulationClock} from './simulationClock.js'

test('simulation clock advances within polling intervals and follows speed',()=>{
  const c=createSimulationClock();c.update({status:'running',plan_id:'a',started_at_wall:'epoch',sim_time:1,sim_speed:60,makespan:10},1000)
  assert.equal(c.sample(1500),1+1/120)
  c.update({status:'paused',plan_id:'a',started_at_wall:'epoch',sim_time:1.1,sim_speed:60,makespan:10},2000)
  assert.equal(c.sample(5000),1.1)
  c.update({status:'running',plan_id:'a',started_at_wall:'epoch2',sim_time:1.1,sim_speed:300,makespan:10},5000)
  assert.equal(c.sample(6000),1.1+1/12)
  c.update({status:'completed',sim_time:10,makespan:10},7000);assert.equal(c.sample(9000),10)
})
test('late running snapshot does not rewind the current execution',()=>{
  const c=createSimulationClock(),state={status:'running',plan_id:'a',started_at_wall:'epoch',sim_time:1,sim_speed:60,makespan:10}
  c.update(state,0);const before=c.sample(1000);c.update(state,1000);assert.ok(c.sample(1000)>=before)
  c.update({...state,plan_id:'b',sim_time:0},1100);assert.equal(c.sample(1100),0)
})
test('positions use travelled path length rather than endpoint interpolation',()=>{
  const path=[{x:0,z:0},{x:10,z:0},{x:10,z:30}]
  assert.equal(pathLength(path),40)
  const pose=samplePath(path,.5);assert.equal(pose.x,10);assert.equal(pose.z,10)
})
test('workshop route avoids device footprint including turning clearance',()=>{
  const router=makeWorkshopRouter([{id:0,x:0,z:0}])
  const path=router({x:-30,z:0},{x:30,z:0});assert.ok(path.length>3)
  for(let i=0;i<=100;i++){const p=samplePath(path,i/100);assert.ok(!(Math.abs(p.x)<13&&Math.abs(p.z)<16))}
  assert.deepEqual(path[0],{x:-30,z:0});assert.deepEqual(path.at(-1),{x:30,z:0})
})
test('AGV load, motion, heading and completed trail share one simulation time',()=>{
  const actor={id:1,home:{x:0,z:0},segments:[{id:'move',start:1,end:2,path:[{x:0,z:0},{x:60,z:0}],kind:'loaded'}]}
  const a=sampleActor(actor,1.25),b=sampleActor(actor,1.5)
  assert.equal(a.x,15);assert.equal(b.x,30);assert.equal(b.loaded,true);assert.equal(b.heading,Math.PI/2)
  assert.deepEqual(sampleActor(actor,1.5),b)
  assert.equal(sampleActor(actor,2).x,60);assert.equal(sampleActor(actor,2).loaded,false)
})
test('empty reposition is scheduled before the next pickup without teleportation',()=>{
  const machines=[{id:0,x:0,z:0},{id:1,x:60,z:0}]
  const tasks=[{id:'a',from_machine:0,to_machine:1,assigned_agv:1,planned_pickup:.1,arrival_time:.2},
    {id:'b',from_machine:0,to_machine:1,assigned_agv:1,planned_pickup:.5,arrival_time:.6}]
  const model=buildTwinMotion([],machines,{fleet:[{agv_id:1}],tasks,conflict_count:0},[],[{from_machine:1,to_machine:0,travel_minutes:6}])
  assert.equal(model.agvs[0].segments.length,3)
  const pose=sampleActor(model.agvs[0],.45);assert.ok(pose.x>0&&pose.x<60);assert.equal(pose.loaded,false);assert.equal(pose.moving,true)
})
test('missing transfer allowance stays a visible planning issue',()=>{
  const model=buildTwinMotion([],[{id:0,x:0,z:0},{id:1,x:60,z:0}],{fleet:[{agv_id:1}],conflict_count:1,tasks:[{id:'bad',from_machine:0,to_machine:1,assigned_agv:null,conflict:true}]},[])
  assert.equal(model.agvs[0].segments.length,0);assert.ok(model.notices.length)
})
