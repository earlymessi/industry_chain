const distance=(a,b)=>Math.hypot(b.x-a.x,b.z-a.z)
const point=(x,z)=>({x:Number(x),z:Number(z)})
const same=(a,b)=>distance(a,b)<1e-7
export const pathLength=path=>path.slice(1).reduce((n,p,i)=>n+distance(path[i],p),0)

export function makeWorkshopRouter(machines){
  const obstacles=machines.map(m=>({left:Number(m.x)-14,right:Number(m.x)+14,top:Number(m.z)-17,bottom:Number(m.z)+17}))
  const cache=new Map()
  const blocked=(a,b)=>obstacles.some(r=>Math.abs(a.z-b.z)<1e-8
    ? a.z>r.top&&a.z<r.bottom&&Math.max(a.x,b.x)>r.left&&Math.min(a.x,b.x)<r.right
    : a.x>r.left&&a.x<r.right&&Math.max(a.z,b.z)>r.top&&Math.min(a.z,b.z)<r.bottom)
  return (from,to)=>{
    if(same(from,to))return [from]
    const key=JSON.stringify([from,to]);if(cache.has(key))return cache.get(key)
    const xs=[...new Set([from.x,to.x,...obstacles.flatMap(r=>[r.left-2,r.right+2])])].sort((a,b)=>a-b)
    const zs=[...new Set([from.z,to.z,...obstacles.flatMap(r=>[r.top-2,r.bottom+2])])].sort((a,b)=>a-b)
    const width=xs.length,index=(x,z)=>zs.indexOf(z)*width+xs.indexOf(x)
    const start=index(from.x,from.z),end=index(to.x,to.z),open=new Set([start]),cost=new Map([[start,0]]),prev=new Map()
    const coords=id=>point(xs[id%width],zs[Math.floor(id/width)])
    while(open.size){
      let current=[...open].reduce((a,b)=>cost.get(a)+distance(coords(a),to)<=cost.get(b)+distance(coords(b),to)?a:b)
      if(current===end){
        const path=[];while(current!==undefined){path.unshift(coords(current));current=prev.get(current)}
        const clean=path.filter((p,i)=>!i||i===path.length-1||!((path[i-1].x===p.x&&path[i+1].x===p.x)||(path[i-1].z===p.z&&path[i+1].z===p.z)))
        const rounded=[clean[0]]
        for(let i=1;i<clean.length-1;i++){
          const a=clean[i-1],b=clean[i],c=clean[i+1],radius=Math.min(2,distance(a,b)/3,distance(b,c)/3)
          const q=point(b.x+(a.x-b.x)*radius/distance(a,b),b.z+(a.z-b.z)*radius/distance(a,b))
          const r=point(b.x+(c.x-b.x)*radius/distance(b,c),b.z+(c.z-b.z)*radius/distance(b,c))
          rounded.push(q);for(let j=1;j<=6;j++){const t=j/6;rounded.push(point((1-t)**2*q.x+2*(1-t)*t*b.x+t*t*r.x,(1-t)**2*q.z+2*(1-t)*t*b.z+t*t*r.z))}
        }
        rounded.push(clean.at(-1));cache.set(key,rounded);return rounded
      }
      open.delete(current)
      const x=current%width,z=Math.floor(current/width)
      for(const [nx,nz] of [[x-1,z],[x+1,z],[x,z-1],[x,z+1]]){
        if(nx<0||nx>=width||nz<0||nz>=zs.length)continue
        const next=nz*width+nx,a=coords(current),b=coords(next)
        if(blocked(a,b))continue
        const value=cost.get(current)+distance(a,b)
        if(value<(cost.get(next)??Infinity)){cost.set(next,value);prev.set(next,current);open.add(next)}
      }
    }
    cache.set(key,null);return null
  }
}

export function samplePath(path,progress){
  const length=pathLength(path),target=Math.max(0,Math.min(1,progress))*length
  let travelled=0
  for(let i=1;i<path.length;i++){
    const a=path[i-1],b=path[i],segment=distance(a,b)
    if(travelled+segment>=target&&segment>0){const t=(target-travelled)/segment;return {x:a.x+(b.x-a.x)*t,z:a.z+(b.z-a.z)*t,heading:Math.atan2(b.x-a.x,b.z-a.z),distance:target,trail:[...path.slice(0,i),point(a.x+(b.x-a.x)*t,a.z+(b.z-a.z)*t)]}}
    travelled+=segment
  }
  return {...path.at(-1),heading:0,distance:target,trail:path}
}

export function sampleActor(actor,time){
  const {segments,...metadata}=actor
  let position={...actor.home,heading:0},travelled=0,last=null
  for(const segment of segments){
    if(time<segment.start)break
    const duration=segment.end-segment.start
    if(time<segment.end&&duration>0){
      const progress=(time-segment.start)/duration
      const kind=segment.choreography?(progress<.15?'loading':progress>.85?'unloading':'loaded'):segment.kind
      const phaseProgress=segment.choreography?(progress<.15?progress/.15:progress>.85?(progress-.85)/.15:(progress-.15)/.7):progress
      const pose=samplePath(segment.path,segment.choreography?Math.max(0,Math.min(1,(progress-.15)/.7)):progress)
      return {...metadata,...segment,...pose,kind,phaseProgress,heading:segment.heading??pose.heading,distance:travelled+pose.distance,status:kind==='work'?'working':kind==='walk'?'walking':kind==='loading'?'loading':kind==='unloading'?'unloading':'moving',loaded:['loaded','loading','unloading'].includes(kind),trailKind:kind,activePath:segment.path,motionKey:segment.id,moving:['loaded','empty','walk'].includes(kind)}
    }
    travelled+=pathLength(segment.path);position={...samplePath(segment.path,1),...(segment.heading!=null?{heading:segment.heading}:{})};last=segment
  }
  return {...metadata,...position,distance:travelled,status:'idle',loaded:false,moving:false,trailKind:last?.kind,activePath:last?.path||[],trail:last?.path||[],motionKey:last?.id||''}
}

export function buildTwinMotion(gantt,machines,plan,staff,routes=[]){
  const byMachine=new Map(machines.map(m=>[Number(m.id),m])),router=makeWorkshopRouter(machines)
  const zs=machines.map(m=>Number(m.z)),center=zs.length?(Math.min(...zs)+Math.max(...zs))/2:0
  const port=id=>{const m=byMachine.get(Number(id));return m?point(m.x,Number(m.z)+(Number(m.z)<=center?21:-21)):null}
  const parking=index=>point(Math.min(0,...machines.map(m=>Number(m.x)))-32-Math.floor(index/6)*13,center+(index%6-2.5)*13)
  const agvs=(plan.fleet||[]).map((a,i)=>({id:a.agv_id,home:parking(i),segments:[]})),paths=[],notices=[]
  const lookup=new Map(agvs.map(a=>[a.id,a]))
  for(const task of plan.tasks||[]){
    const a=port(task.from_machine),b=port(task.to_machine)
    if(!a||!b){notices.push('搬运路线缺少设备布局');continue}
    const path=router(a,b)
    if(!path){notices.push('搬运路线被设备遮挡');continue}
    paths.push({id:task.id,path,conflict:task.conflict})
    const actor=lookup.get(task.assigned_agv)
    if(!actor||task.planned_pickup==null||task.arrival_time==null)continue
    const last=actor.segments.at(-1)
    if(!last)actor.home=a
    else if(!same(last.path.at(-1),a)){
      const empty=router(last.path.at(-1),a)
      const minutes=routes.find(r=>Number(r.from_machine)===last.toMachine&&Number(r.to_machine)===Number(task.from_machine))?.travel_minutes
      const start=task.planned_pickup-Number(minutes||0)/60
      if(empty&&start>=last.end-1e-8&&start<task.planned_pickup)actor.segments.push({id:task.id+':empty',start,end:task.planned_pickup,path:empty,kind:'empty',job_name:'空驶取货'})
      else {notices.push('AGV空驶衔接时间不足');continue}
    }
    actor.segments.push({id:task.id,start:task.planned_pickup,end:task.arrival_time,path,kind:'loaded',choreography:true,job_name:task.job_name,toMachine:Number(task.to_machine),conflict:task.conflict})
  }
  const people=staff.filter(s=>s.is_active&&((s.skills||[]).some(v=>v==='数控'||v==='管理')||(['组长','操作员'].includes(s.role)&&!(s.skills||[]).includes('辅助')))).sort((a,b)=>{
    const rank=s=>(s.role==='组长'||s.skills?.includes('管理')?0:1)*10-Number(String(s.level||'L1').slice(1));return rank(a)-rank(b)||a.id-b.id
  }).map((s,i)=>({...s,home:parking(i+7),segments:[]}))
  const boundaries=[...new Set(gantt.flatMap(r=>[Number(r.start)+Number(r.agv_time||0),Number(r.end)]))].sort((a,b)=>a-b)
  for(let i=0;i<boundaries.length-1;i++){
    const start=boundaries[i],end=boundaries[i+1],t=(start+end)/2
    const running=[...new Map(gantt.filter(r=>Number(r.start)+Number(r.agv_time||0)<=t&&t<Number(r.end)).map(r=>[Number(r.machine_id),r])).values()].sort((a,b)=>a.machine_id-b.machine_id)
    running.forEach((operation,j)=>{
      const actor=people[j],machine=byMachine.get(Number(operation.machine_id));if(!actor||!machine)return
      const target=port(operation.machine_id);target.x-=7
      const last=actor.segments.at(-1)
      let workStart=start
      const previous=last?.path.at(-1)||actor.home
      if(!same(previous,target)){
        const path=router(previous,target)
        if(path){const walk=Math.min(pathLength(path)/14400,(end-start)/3),begin=Math.max(last?.end||0,start-walk);workStart=Math.max(start,begin+walk);actor.segments.push({id:`walk-${i}-${actor.id}`,start:begin,end:begin+walk,path,kind:'walk',machine_id:operation.machine_id,job_name:operation.job_name})}
      }
      if(end>workStart)actor.segments.push({id:`work-${i}-${actor.id}`,start:workStart,end,path:[target],kind:'work',heading:Math.atan2(Number(machine.x)-target.x,Number(machine.z)-target.z),machine_id:operation.machine_id,job_name:operation.job_name})
    })
  }
  if(plan.conflict_count)notices.push(`${plan.conflict_count}项搬运计划需补齐路线或预留AGV工时`)
  return {agvs,staff:people,paths,notices:[...new Set(notices)]}
}
