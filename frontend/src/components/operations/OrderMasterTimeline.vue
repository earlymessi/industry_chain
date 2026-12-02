<template>
  <div class="master-timeline">
    <div class="master-caption"><b>{{ plan.name }}</b><span>订单总计划 · 原始计划时间</span></div>
    <div class="master-legend"><span><i style="background:#e5eaf2"></i>总计划窗口</span><span v-for="(color, key) in colors" :key="key"><i :style="{background:color}"></i>{{names[key]}}</span></div>
    <div ref="element" class="master-scroll" :class="{'is-dragging':pan.state.dragging}" tabindex="0" aria-label="订单各环节甘特图，可左右拖动" @pointerdown="pan.start" @pointermove="pan.move" @pointerup="pan.end" @pointercancel="pan.end" @lostpointercapture="pan.end" @dblclick="reset" @wheel="pan.wheel" @keydown.left.prevent="pan.step(-1)" @keydown.right.prevent="pan.step(1)">
      <svg :viewBox="`0 0 ${width} ${rows.length*42+44}`" role="img" aria-label="订单总窗口及各环节起止时间">
        <text x="10" y="20" class="axis-label">订单 / 环节</text><text :x="width-217" y="20" class="axis-label">开始 — 结束（北京时间）</text>
        <g v-for="(tick,i) in ticks" :key="i"><line :x1="x(tick)" y1="30" :x2="x(tick)" :y2="rows.length*42+36" stroke="#e8edf4"/><text :x="x(tick)" y="20" :text-anchor="i===0?'start':i===ticks.length-1?'end':'middle'" class="axis-label">{{tickLabel(tick)}}</text></g>
        <g v-for="(row,i) in rows" :key="row.id">
          <line x1="0" :y1="i*42+72" :x2="width" :y2="i*42+72" stroke="#f0f3f7"/>
          <text x="10" :y="i*42+47" class="batch-label">{{row.batchName}}<title>{{row.batchName}}</title></text>
          <text x="10" :y="i*42+63" class="phase-label">{{row.name}}</text>
          <rect v-if="inside(row.window_start,row.window_end)" :x="x(row.window_start)" :y="i*42+40" :width="Math.max(2,x(row.window_end)-x(row.window_start))" height="24" rx="3" fill="#e5eaf2"><title>配送总窗口：{{fmt(row.window_start)}} — {{fmt(row.window_end)}}</title></rect>
          <rect v-if="inside(row.start_at,row.end_at)" :x="x(row.start_at)" :y="i*42+43" :width="Math.max(2,x(row.end_at)-x(row.start_at))" height="18" rx="3" :fill="colors[row.stage] || '#b6c3d7'"><title>{{row.batchName}} · {{row.name}}：{{fmt(row.start_at)}} — {{fmt(row.end_at)}}</title></rect>
          <text :x="width-217" :y="i*42+55" class="date-label" :class="{pending:row.status==='pending'}">{{row.status==='pending'?'待排程':`${fmt(row.start_at)} — ${fmt(row.end_at)}`}}</text>
        </g>
      </svg>
    </div>
  </div>
</template>
<script setup>
import {computed,ref,watch} from 'vue'
import {useTimelinePan} from '../../composables/useTimelinePan'
import {masterPlanRows,masterPlanWindow} from '../../utils/orderMasterPlan.js'
const props=defineProps({plan:{type:Object,required:true},stage:{type:String,default:'all'}})
const rows=computed(()=>masterPlanRows(props.plan,props.stage)),manual=ref(null)
const window=computed(()=>manual.value || masterPlanWindow(props.plan))
const pan=useTimelinePan(()=>window.value,value=>manual.value=value,180,235),element=pan.element
const width=computed(()=>Math.max(760,pan.state.width)),ticks=computed(()=>Array.from({length:5},(_,i)=>window.value.begin+(window.value.end-window.value.begin)*i/4))
const colors={material:'#9775c7',production:'#4e80e8',assembly:'#2aa899',delivery:'#e4a54b'}
const names={material:'来料',production:'生产',assembly:'组装',delivery:'配送'}
const x=at=>180+Math.max(0,Math.min(1,(at-window.value.begin)/(window.value.end-window.value.begin)))*(width.value-415)
const inside=(start,end)=>Number.isFinite(start)&&Number.isFinite(end)&&start<window.value.end&&end>=window.value.begin
const fmt=at=>new Date(at*1000).toLocaleString('zh-CN',{timeZone:'Asia/Shanghai',month:'2-digit',day:'2-digit',hour:'2-digit',minute:'2-digit',hour12:false})
const tickLabel=at=>new Date(at*1000).toLocaleString('zh-CN',{timeZone:'Asia/Shanghai',month:'2-digit',day:'2-digit',...(window.value.end-window.value.begin<172800?{hour:'2-digit',minute:'2-digit',hour12:false}:{})})
function reset(){manual.value=null}
watch(()=>props.plan,()=>{pan.end();reset()})
</script>
<style scoped>
.master-caption{display:flex;justify-content:space-between;gap:12px;align-items:center;margin:10px 0}.master-caption b{font-size:13px}.master-caption span,.master-legend{color:#8190a3;font-size:11px}.master-legend{display:flex;gap:14px;margin:10px 0;flex-wrap:wrap}.master-legend i{display:inline-block;width:11px;height:7px;margin-right:5px;border-radius:2px}.master-scroll{max-height:620px;overflow:auto;border:1px solid #edf1f6;border-radius:6px;touch-action:pan-y;cursor:grab;user-select:none}.master-scroll.is-dragging{cursor:grabbing}svg{width:100%;min-width:760px;display:block}.axis-label{font:10px sans-serif;fill:#8493a8}.batch-label{font:10px sans-serif;fill:#8897aa}.phase-label{font:12px sans-serif;fill:#344963}.date-label{font:10px sans-serif;fill:#526985}.date-label.pending{fill:#9da9b8}
</style>
