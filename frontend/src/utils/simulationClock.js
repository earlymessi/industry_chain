import {advanceMotionClock} from './motionClock.js'
/** One monotonic display clock, calibrated to MES snapshots; all values are hours. */
export function createSimulationClock(){
  let snapshot={status:'idle'},anchor=0,at=0,identity=''
  function sample(now){
    const total=Math.max(0,Number(snapshot.makespan)||0)
    if(snapshot.status==='completed')return total
    return snapshot.status==='running'?advanceMotionClock(anchor,Math.max(0,now-at)/1000,Math.max(0,Number(snapshot.sim_speed)||0),snapshot.motion_windows||[],total):Math.min(total,Math.max(0,anchor))
  }
  return {sample,update(next,now,latencyMs=0){
    const key=String(next.plan_id||'')+':'+String(next.started_at_wall||'')
    const prior=sample(now)
    let time=Number(next.sim_time)||0
    if(next.status==='running')time+=Math.max(0,Math.min(1000,latencyMs))/7200000*Math.max(0,Number(next.sim_speed)||0)
    anchor=next.status==='running'&&snapshot.status==='running'&&identity===key?Math.max(prior,time):time
    snapshot={...next};at=now;identity=key
    return sample(now)
  }}
}
