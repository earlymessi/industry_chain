export function routeAllowance(previous,current,routes){
  const candidates=t=>[...new Set([...(t.machine_options_text?String(t.machine_options_text).split(',').filter(v=>v.trim()!==''):(t.machine_options||[])),t.machine_id].filter(v=>v!=null&&v!=='').map(Number))]
  const values=[]
  for(const from of candidates(previous))for(const to of candidates(current)){
    if(from===to){values.push(0);continue}
    const row=routes.find(r=>Number(r.from_machine)===from&&Number(r.to_machine)===to)
    if(!row)return null
    values.push(Number(row.travel_minutes)/60)
  }
  return values.length?Math.max(...values):null
}

export function totalWithAgv(row,quantity){
  if(row.duration_input_mode==='manual')return null
  if(row.setup_time!=null&&row.setup_time!==''&&row.unit_time!=null&&row.unit_time!==''&&Number(quantity)>0)return Number(row.setup_time)+Number(row.unit_time)*Number(quantity)+Number(row.agv_time||0)
  return null
}

export function changeAgvAllowance(row,job,previous=0){
  const total=totalWithAgv(row,row.quantity??job?.quantity)
  row.duration=total??(Number(row.duration||0)-Number(previous||0)+Number(row.agv_time||0))
}
