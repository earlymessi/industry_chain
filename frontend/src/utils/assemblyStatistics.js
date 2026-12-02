export function assemblyStatistics(record,episode=1){
  const rows=record?.payload?.episodes?.[episode-1] || record?.assembly?.rows || []
  const names=new Map((record?.processes||[]).map(p=>[Number(p.id),p.name]))
  const station=new Map(),process=new Map(),units=new Set()
  let begin=Infinity,end=-Infinity,total=0
  for(const row of rows){
    const [start,duration,ws,unit,pid]=row.map(Number)
    if(!Number.isFinite(start)||!Number.isFinite(duration)||duration<=0)continue
    begin=Math.min(begin,start);end=Math.max(end,start+duration);total+=duration;units.add(unit)
    const s=station.get(ws)||{id:ws,name:'工位'+ws,minutes:0,tasks:0};s.minutes+=duration;s.tasks++;station.set(ws,s)
    if(Number.isFinite(pid)){
      const p=process.get(pid)||{id:pid,name:names.get(pid)||`工序${pid}`,minutes:0,tasks:0};p.minutes+=duration;p.tasks++;process.set(pid,p)
    }
  }
  const span=Number.isFinite(end)?end-begin:null
  return {units:record?.payload?.units??record?.units??units.size,span,total:span==null?null:total,
    stations:[...station.values()].sort((a,b)=>a.id-b.id).map(s=>({...s,load:span>0?s.minutes/span:0})),
    processes:[...process.values()].sort((a,b)=>a.id-b.id),episodeCount:record?.payload?.episodes?.length||0}
}
