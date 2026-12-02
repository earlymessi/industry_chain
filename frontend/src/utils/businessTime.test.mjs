import test from 'node:test'
import assert from 'node:assert/strict'
import { minutes, fromMinutes, formatMinutes, at, dateTime, localInput, offsetFromLocal, originOf, setContext, context, convertJobs, minuteDocument } from './businessTime.js'

const origin = '2026-11-26T00:00:00Z'
test('hour and second boundaries round-trip fractional process minutes', () => {
  assert.equal(minutes(1.5), 90)
  assert.equal(minutes(30, 'seconds'), .5)
  assert.equal(fromMinutes(6), .1)
  assert.equal(fromMinutes(.5, 'seconds'), 30)
  assert.equal(formatMinutes(null), '—')
  assert.equal(formatMinutes(.125), '7.5')
  assert.throws(() => minutes(1, 'unknown'))
})
test('a saved origin survives date selection, midnight and unit conversion', () => {
  assert.equal(at(18.7, 'hours', origin), '11-27 02:42')
  assert.equal(at(1122, 'minutes', origin), '11-27 02:42')
  assert.equal(localInput(18.7, 'hours', origin), '2026-11-27T02:42')
  assert.equal(offsetFromLocal('2026-11-27T02:42', 'hours', origin), 18.7)
  assert.equal(dateTime('2026-11-27T00:15:00+08:00'), '11-27 00:15')
  setContext({ shared_origin_at: origin, created_at:'2026-11-27T00:00:00Z' })
  assert.equal(originOf({ shared_origin_at:origin }), Date.parse(origin)/1000)
  assert.equal(originOf({}), context.origin)
})
test('minute job files reimport without rescaling quantity, priorities or BOM rates', () => {
  const jobs=[{quantity:10,priority:100,due_date:10,material_arrival:0,tasks:[{duration:1,setup_time:0,unit_time:.1,quantity:10}],bom:[{quantity_per_unit:60,consume_mode:'per_hour'}]}]
  const converted=convertJobs(jobs)
  assert.equal(converted[0].tasks[0].duration,60)
  assert.equal(converted[0].tasks[0].unit_time,6)
  assert.equal(converted[0].quantity,10)
  assert.equal(converted[0].bom[0].quantity_per_unit,60)
  assert.deepEqual(convertJobs(converted,'minutes','hours'),jobs)
  assert.equal(jobs[0].tasks[0].duration,1)
})
test('report exports convert only temporal fields and declare the calendar', () => {
  const native={score:.7,runtime_sec:2,metrics:{makespan:1.5},gantt:{r0:[{start:.5,end:1.5,job_id:3}]}}
  const output=minuteDocument(native,'hours',Date.parse(origin)/1000)
  assert.equal(output.metrics.makespan,90)
  assert.equal(output.gantt.r0[0].start,30)
  assert.equal(output.score,.7)
  assert.equal(output.runtime_sec,2)
  assert.equal(output.time_unit,'minutes')
  assert.equal(output.origin_at,'2026-11-26T00:00:00.000Z')
  assert.equal(native.metrics.makespan,1.5)
})
