import test from 'node:test'
import assert from 'node:assert/strict'
import {assemblyStatistics} from './assemblyStatistics.js'
test('assembly statistics use saved schedule times and workload rather than invented rewards',()=>{
 const result=assemblyStatistics({payload:{units:2,episodes:[[[30,5,0,0,3],[35,10,0,1,3],[30,10,1,0,4]]]},processes:[{id:3,name:'压缩机安装'},{id:4,name:'管路焊接'}]})
 assert.equal(result.span,15);assert.equal(result.total,25);assert.equal(result.units,2)
 assert.equal(result.stations[0].load,1);assert.equal(result.processes[0].name,'压缩机安装')
})
test('empty evaluation does not become a fabricated zero-length assembly plan',()=>{
 assert.equal(assemblyStatistics({payload:{units:8,evaluation:{avg_reward:10}}}).span,null)
})

test('legacy four-column history keeps workload without inventing a process identity',()=>{
 const result=assemblyStatistics({payload:{units:1,episodes:[[[30,5,2,0]]]}})
 assert.equal(result.total,5);assert.equal(result.stations[0].minutes,5)
 assert.deepEqual(result.processes,[])
})
