export function masterPlanRows(plan,stage='all') {
  return (plan?.batches || []).flatMap(batch=>(batch.rows || [])
    .filter(row=>stage==='all' || row.stage===stage || row.stage==='budget' && ['production','assembly'].includes(stage))
    .map(row=>({...row,batchName:batch.name})))
}

export function masterPlanWindow(plan) {
  const rows=masterPlanRows(plan),times=rows.flatMap(row=>[row.start_at,row.end_at,row.window_start,row.window_end]).filter(Number.isFinite)
  if(!times.length)return {begin:plan.origin_at,end:plan.origin_at+86400}
  const begin=Math.min(...times),end=Math.max(...times),padding=Math.max(60,(end-begin)*.025)
  return {begin:begin-padding,end:Math.max(begin+3600,end)+padding}
}
