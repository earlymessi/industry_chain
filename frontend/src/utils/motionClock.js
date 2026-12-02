export function advanceMotionClock(start, seconds, speed, windows=[], limit=Infinity) {
  let current=start, remaining=Math.max(0,seconds)
  const edges=[...new Set(windows.flatMap(w=>[w.start,w.end]).filter(t=>t>start&&t<limit))].sort((a,b)=>a-b)
  edges.push(limit)
  for(const end of edges){
    const rate=windows.reduce((v,w)=>w.start<end&&w.end>current?Math.min(v,(w.end-w.start)*3600/w.seconds):v,speed)
    const duration=(end-current)*3600/rate
    if(remaining<=duration)return Math.min(limit,current+remaining*rate/3600)
    remaining-=duration;current=end
  }
  return limit
}

export function motionWindows(model){
  return [...model.agvs,...model.staff].flatMap(a=>a.segments.filter(s=>['loaded','empty','walk'].includes(s.kind)&&s.end>s.start)
    .map(s=>({start:s.start,end:s.end,seconds:s.kind==='loaded'?8:s.kind==='walk'?4:5})))
}
