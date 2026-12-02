import { minutes } from './businessTime.js'

// Average kW in each minute; integrate fractional occupancy before converting to kWh.
export function energyMinuteSeries(gantt, powerFor, priceFor) {
  if (!gantt?.length) return {timeline:[],power:[],energy:0,cost:0}
  const count=Math.max(0,Math.ceil(Math.max(...gantt.map(r=>minutes(r.end)))))
  const power=Array(count).fill(0)
  for (const row of gantt) {
    const start=minutes(row.start),end=minutes(row.end),kw=powerFor(row.machine_id)
    for(let t=Math.max(0,Math.floor(start));t<Math.ceil(end)&&t<count;t++)power[t]+=kw*Math.max(0,Math.min(end,t+1)-Math.max(start,t))
  }
  let energy=0,cost=0
  power.forEach((kw,t)=>{energy+=kw/60;cost+=kw/60*priceFor(t/60)})
  return {timeline:power.map((_,i)=>i),power,energy,cost}
}
