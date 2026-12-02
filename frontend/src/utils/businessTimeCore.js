/* Shared by the Vue workbench and the three embedded applications. */
;(function (root) {
  const DAY = 86400000
  const factors = { hours: 60, minutes: 1, seconds: 1 / 60 }
  const context = { origin: Math.floor((Date.now() + 8 * 3600000) / DAY) * DAY / 1000, unit: 'hours' }
  const number = value => value == null || value === '' || !Number.isFinite(Number(value)) ? null : Number(value)
  function minutes(value, unit = 'hours') { const n = number(value); if (n == null) return null; if (!(unit in factors)) throw Error('未知时间单位：' + unit); return n * factors[unit] }
  function fromMinutes(value, unit = 'hours') { const n = number(value); if (n == null) return null; if (!(unit in factors)) throw Error('未知时间单位：' + unit); return n / factors[unit] }
  function formatMinutes(value, unit = 'hours', precision = 3) { const n = minutes(value, unit); return n == null ? '—' : String(Number(n.toFixed(precision))) }
  function timestamp(value) {
    if (value == null || value === '') return null
    if (typeof value === 'number') return Number.isFinite(value) ? value : null
    let text = String(value)
    if (/^\d{4}-\d\d-\d\d[T ]\d\d:\d\d(?::\d\d(?:\.\d+)?)?$/.test(text)) text += '+08:00'
    const ms = Date.parse(text); return Number.isFinite(ms) ? ms / 1000 : null
  }
  function originOf(plan = {}) {
    return timestamp(plan.shared_origin_at ?? plan.origin_at ?? plan.time_origin_at ?? plan.start_at ?? plan.created_at) ?? context.origin
  }
  function setContext(plan = {}) { context.origin = originOf(plan); context.unit = plan.time_unit || 'hours'; return { ...context } }
  function dateTime(value, { seconds = false, full = false } = {}) {
    const at = timestamp(value); if (at == null) return '—'
    const parts = new Intl.DateTimeFormat('en-GB', { timeZone: 'Asia/Shanghai', year: 'numeric', month: '2-digit', day: '2-digit', hour: '2-digit', minute: '2-digit', ...(seconds ? { second: '2-digit' } : {}), hourCycle: 'h23' }).formatToParts(at * 1000)
    const p = Object.fromEntries(parts.map(v => [v.type, v.value]))
    return `${full ? p.year + '-' : ''}${p.month}-${p.day} ${p.hour}:${p.minute}${seconds ? ':' + p.second : ''}`
  }
  function at(offset, unit = 'hours', origin = context.origin, options = {}) {
    const n = minutes(offset, unit); const start = timestamp(origin); return n == null || start == null ? '—' : dateTime(start + n * 60, options)
  }
  function localInput(offset, unit = 'hours', origin = context.origin) {
    const n = minutes(offset, unit); const start = timestamp(origin)
    return n == null || start == null ? '' : new Date((start + n * 60) * 1000 + 8 * 3600000).toISOString().slice(0, 16)
  }
  function offsetFromLocal(value, unit = 'hours', origin = context.origin) {
    const target = timestamp(value); const start = timestamp(origin)
    return target == null || start == null ? null : fromMinutes((target - start) / 60, unit)
  }
  function axis(unit = 'hours', origin = context.origin) {
    return { name: '北京时间', nameLocation: 'middle', nameGap: 34, axisLabel: { formatter: value => at(value, unit, origin).replace(' ', '\n'), hideOverlap: true } }
  }
  function convertJobs(jobs, from = 'hours', to = 'minutes') {
    const result = JSON.parse(JSON.stringify(jobs))
    const fields = ['due_date','material_arrival','release_time','duration','setup_time','unit_time','agv_time']
    function walk(value) {
      if (!value || typeof value !== 'object') return
      for (const [key, item] of Object.entries(value)) {
        if (fields.includes(key) && number(item) != null) value[key] = fromMinutes(minutes(item, from), to)
        else if (item && typeof item === 'object') walk(item)
      }
    }
    walk(result); return result
  }
  function minuteDocument(value, sourceUnit = 'hours', origin = context.origin) {
    const result = JSON.parse(JSON.stringify(value))
    const fields = new Set(['makespan','previous_makespan','r0_makespan','r1_makespan','r2_makespan','max_delay','total_delay','delay','delay_hours','tardiness','weighted_tardiness','weighted_tardiness_total','makespan_delta','tardiness_delta','breakdown_start','breakdown_end','breakdown_duration','freeze_time','trigger_at','predicted_completion','old_due_date','new_due_date','due_date','start','end','duration','setup_time','unit_time','agv_time'])
    function walk(object) {
      if (!object || typeof object !== 'object') return
      for (const [key,item] of Object.entries(object)) {
        if (fields.has(key) && number(item) != null) object[key] = minutes(item, sourceUnit)
        else if (item && typeof item === 'object') walk(item)
      }
    }
    walk(result)
    return { ...result, time_unit:'minutes', origin_at:new Date(origin*1000).toISOString(), timezone:'Asia/Shanghai' }
  }
  root.MetaForgeTime = Object.freeze({ minutes, fromMinutes, formatMinutes, timestamp, originOf, setContext, dateTime, at, localInput, offsetFromLocal, axis, context, convertJobs, minuteDocument })
})(globalThis)
