import test from 'node:test'
import assert from 'node:assert/strict'
import fs from 'node:fs'
import * as echarts from 'echarts'
import {axis,at,context} from './businessTime.js'

// Exercise the actual page's setOption/render path with ECharts, not just template compilation.
const source=fs.readFileSync(new URL('../views/StaffingView.vue',import.meta.url),'utf8')
const render=source.slice(source.indexOf('function renderChart()'),source.indexOf('function resizeChart()'))
const run=new Function('echarts','chartRef','chartData','skilledActive','axis','at','context',
  `let chart;${render};renderChart();return chart;`)

for(const [name,capacity,counts] of [
  ['zero available operators',0,[1,3,0]],
  ['operator shortage',1,[1,3,0]],
  ['enough operators',10,[1,3,0]],
  ['zero demand and capacity',0,[0]],
  ['single demand point',1,[1]],
  ['constant shortage',0,[3,3,3]],
]){
  test(`staffing chart renders with ${name}`,()=>{
    let instance
    try{
      const chart=run({init:()=>instance=echarts.init(null,null,{renderer:'svg',ssr:true,width:640,height:320})},
        {value:{}},{value:counts.map((count,time)=>({time,count}))},{value:capacity},axis,at,context)
      const svg=chart.renderToSVGString()
      assert.match(svg,/<svg/)
      assert.match(svg,/需求人数/)
      assert.match(svg,/在岗可操作/)
      assert.doesNotMatch(svg,/NaN/)
    }finally{instance?.dispose()}
  })
}
