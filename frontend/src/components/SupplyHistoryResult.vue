<template>
  <div class="supply-result">
    <div class="result-header">
      <span>计划开始：{{date(payload.origin_at)}}</span>
      <span>数量：{{record.units}}台 · KDCEA · {{record.solution_count}}个方案</span>
      <el-button size="small" @click="download">导出快照</el-button>
    </div>
    <el-table :data="payload.orders" size="small" stripe>
      <el-table-column prop="order_id" label="订单" min-width="110" />
      <el-table-column prop="customer_name" label="客户" min-width="130" />
      <el-table-column label="产品与数量" min-width="180"><template #default="{row}"><div v-for="item in row.items" :key="item.product_id">{{item.product_name}} × {{item.quantity}}</div></template></el-table-column>
      <el-table-column label="最早交付" min-width="165"><template #default="{row}">{{date(row.window_start)}}</template></el-table-column>
      <el-table-column label="交付截止" min-width="165"><template #default="{row}">{{date(row.window_end)}}</template></el-table-column>
    </el-table>
    <div class="scheme-header">
      <el-select v-model="selectedId" style="width:215px" aria-label="选择历史优化方案"><el-option v-for="s in payload.solutions" :key="s.id" :value="s.id" :label="`方案${s.id}${s.id===payload.selected_solution_id?' · 默认方案':''}`" /></el-select>
      <span>总成本 <b>¥{{money(solution.cost)}}</b></span>
      <span>交付惩罚时间 <b>{{formatMinutes(solution.penalty_minutes,'minutes')}}分钟</b></span>
    </div>
    <div ref="chartElement" class="pareto-chart" aria-label="历史Pareto方案图" />
    <p class="note">共 {{payload.solutions.length}} 个方案，对应 {{objectiveGroups.length}} 个不同目标点。同一点下的方案成本与交付惩罚相同，车辆分配或排产可能不同；可在上方选择方案查看。</p>
    <SavedResultTimeline :key="record.id" :rows="solution.timeline" :origin-at="origin" :current-time="previewTime" />
    <el-table :data="solution.batches" size="small" stripe>
      <el-table-column prop="batch" label="批次" width="65" />
      <el-table-column label="订单" min-width="130"><template #default="{row}">{{row.order_ids.join('、')}}</template></el-table-column>
      <el-table-column prop="vehicle_id" label="车辆" width="65" />
      <el-table-column label="生产预算时段" min-width="190"><template #default="{row}">{{date(row.production_start_at)}}<br>{{date(row.production_end_at)}}</template></el-table-column>
      <el-table-column label="出发时间" min-width="165"><template #default="{row}">{{date(row.dispatch_at)}}</template></el-table-column>
      <el-table-column label="返场截止" min-width="165"><template #default="{row}">{{date(row.return_at)}}</template></el-table-column>
    </el-table>
    <el-collapse class="parameters">
      <el-collapse-item title="计算参数" name="parameters">
        <div class="solver">随机种子 {{payload.parameters.solver.seed ?? '—'}} · 迭代次数 {{payload.parameters.solver.max_iteration ?? '—'}} · 种群规模 {{payload.parameters.solver.population_num ?? '—'}}</div>
        <el-table :data="payload.parameters.products" size="small"><el-table-column prop="name" label="产品" min-width="170" /><el-table-column prop="takt_minutes" label="生产节拍（分钟/件）" min-width="170" /><el-table-column prop="production_cost" label="生产成本参数" /><el-table-column prop="pallet" label="托盘占用" /></el-table>
        <el-table :data="payload.parameters.vehicles" size="small"><el-table-column prop="vehicle_id" label="车辆" /><el-table-column prop="name" label="名称" min-width="120" /><el-table-column prop="capacity" label="容量" /><el-table-column prop="fixed_cost" label="固定成本" /><el-table-column prop="variable_cost" label="变动成本参数" /><el-table-column label="可用时间" min-width="175"><template #default="{row}">{{row.available_at?date(row.available_at):'随时可用'}}</template></el-table-column><el-table-column prop="availability_note" label="运力说明" min-width="190" /></el-table>
        <p class="note">运输时间矩阵与订单顺序一同保存在导出快照中，单位为分钟。</p>
      </el-collapse-item>
    </el-collapse>
  </div>
</template>

<script setup>
import {computed,nextTick,onBeforeUnmount,onMounted,ref,watch} from 'vue'
import * as echarts from 'echarts'
import SavedResultTimeline from './operations/SavedResultTimeline.vue'
import {dateTime,formatMinutes,timestamp} from '../utils/businessTime'

const props=defineProps({record:{type:Object,required:true},initialSolutionId:{type:Number,default:null}})
const payload=computed(()=>props.record.payload)
const selectedId=ref(props.initialSolutionId ?? payload.value.selected_solution_id)
const solution=computed(()=>payload.value.solutions.find(s=>s.id===selectedId.value)||payload.value.solutions[0])
const origin=computed(()=>timestamp(payload.value.origin_at))
const previewTime=computed(()=>origin.value+Math.min(...solution.value.timeline.map(t=>t.start))*60)
const date=value=>dateTime(value,{full:true})
const money=value=>Number(value).toLocaleString('zh-CN',{maximumFractionDigits:2})
const objectiveGroups=computed(()=>{
  const groups=new Map()
  for(const s of payload.value.solutions){
    const key=JSON.stringify([Number(s.cost),Number(s.penalty_minutes)])
    if(!groups.has(key))groups.set(key,{cost:Number(s.cost),penalty:Number(s.penalty_minutes),ids:[]})
    groups.get(key).ids.push(s.id)
  }
  return [...groups.values()]
})
const chartElement=ref(null)
let chart,observer
function renderChart(){
  if(!chart)return
  chart.setOption({grid:{left:70,right:35,top:25,bottom:45},tooltip:{formatter:p=>`此目标点包含 ${p.data.count} 个方案<br>当前代表：方案${p.value[2]}<br>成本 ¥${money(p.value[0])}<br>交付惩罚时间 ${p.value[1]}分钟<br>可在上方选择同指标的其他方案`},
    xAxis:{type:'value',name:'总成本（元）',scale:true},yAxis:{type:'value',name:'交付惩罚时间（分钟）',scale:true},
    series:[{type:'scatter',symbolSize:14,label:{show:true,position:'top',formatter:p=>p.data.count>1?`${p.data.count}个方案`:''},data:objectiveGroups.value.map(g=>({
      value:[g.cost,g.penalty,g.ids.includes(selectedId.value)?selectedId.value:g.ids[0]],count:g.ids.length,
      itemStyle:{color:g.ids.includes(selectedId.value)?'#e99937':'#409eff'}
    }))}]})
}
function download(){
  const url=URL.createObjectURL(new Blob([JSON.stringify(props.record,null,2)],{type:'application/json'}))
  const a=document.createElement('a');a.href=url;a.download=`supply-plan-${props.record.id}.json`;a.click();setTimeout(()=>URL.revokeObjectURL(url),1000)
}
watch(()=>props.record.id,()=>{selectedId.value=payload.value.selected_solution_id;nextTick(renderChart)})
watch(selectedId,renderChart)
onMounted(()=>{chart=echarts.init(chartElement.value);chart.on('click',p=>{selectedId.value=p.data.value[2]});renderChart();observer=new ResizeObserver(()=>chart?.resize());observer.observe(chartElement.value)})
onBeforeUnmount(()=>{observer?.disconnect();chart?.dispose();chart=null})
</script>

<style scoped>
.supply-result{min-width:0}.result-header,.scheme-header{display:flex;align-items:center;gap:18px;flex-wrap:wrap;margin:8px 0 16px}.result-header{font-size:13px;color:#61748c}.result-header .el-button{margin-left:auto}.scheme-header{margin-top:22px;font-size:14px}.pareto-chart{height:235px;width:100%}.parameters{margin-top:20px}.solver,.note{color:#7a899d;font-size:12px;margin:10px 0}
</style>
