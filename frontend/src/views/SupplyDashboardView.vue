<template>
  <div class="supply-dashboard">
    <div class="kpis">
      <el-card v-for="item in kpis" :key="item.label" shadow="never"><div class="kpi-label">{{item.label}} <el-tooltip v-if="item.cost" content="产运模型成本：生产成本＋库存等待成本＋车辆固定费用＋运输变动费用。按保存时的参数计算，算法结果可能取整；不代表实际财务结算成本。" placement="bottom"><span tabindex="0" aria-label="成本说明">ⓘ</span></el-tooltip></div><div class="kpi-value">{{item.value}}</div></el-card>
    </div>

    <el-card shadow="never" class="plan-card">
      <template #header><div class="card-header"><b>订单计划</b><div class="header-actions"><el-button size="small" :loading="plansLoading" @click="fetchPlans()">刷新列表</el-button></div></div></template>
      <el-alert v-if="error" :title="error" type="error" :closable="false" show-icon class="error" />
      <div class="plan-controls">
        <div class="plan-field"><label>数据中心计划</label><el-select v-model="draftId" filterable remote :remote-method="fetchPlans" :loading="plansLoading" placeholder="选择已保存计划" aria-label="数据中心计划" @change="selectDraft"><el-option v-for="p in planOptions" :key="p.id" :label="`${p.name} · ${p.units}台`" :value="p.id" /></el-select></div>
        <div class="solution-field"><label>优化方案</label><el-select v-model="draftSolutionId" :disabled="!draftRecord || recordLoading" placeholder="选择方案" aria-label="优化方案"><el-option v-for="s in draftRecord?.payload.solutions || []" :key="s.id" :value="s.id" :label="`方案${s.id}${s.id===draftRecord.payload.selected_solution_id?' · 默认方案':''}`" /></el-select></div>
        <div class="load-actions"><el-button type="primary" :loading="recordLoading" :disabled="!draftRecord || !draftSolutionId" @click="applyDraft">加载计划</el-button><el-button @click="router.push('/home/supply-chain/database')">数据中心</el-button><el-button :disabled="!loadedRecord" :loading="unbinding" @click="unbindPlan">解除加载</el-button></div>
      </div>
      <el-empty v-if="!loadedRecord && !plansLoading && !recordLoading" :image-size="65" description="请选择已保存的订单计划" />
    </el-card>

    <template v-if="loadedRecord && solution">
      <el-card shadow="never" class="timeline-card">
        <template #header><div class="card-header"><b>产运计划</b><div class="header-actions"><el-button size="small" @click="detailsOpen=true">方案详情</el-button><el-button size="small" @click="download">导出快照</el-button></div></div></template>
        <SavedResultTimeline :key="loadedRecord.id+':'+loadedSolutionId" :rows="solution.timeline" :origin-at="origin" :current-time="previewTime" static-preview :initial-grain="0" full-plan-only :show-hints="false" />
        <el-table :data="solution.batches" stripe size="small" class="batch-table">
          <el-table-column prop="batch" label="批次" width="65" />
          <el-table-column label="订单" min-width="135"><template #default="{row}">{{row.order_ids.join('、')}}</template></el-table-column>
          <el-table-column prop="vehicle_id" label="车辆" width="65" />
          <el-table-column label="生产与组装时段" min-width="175"><template #default="{row}">{{date(row.production_start_at)}}<br>{{date(row.production_end_at)}}</template></el-table-column>
          <el-table-column label="出发时间" min-width="165"><template #default="{row}">{{date(row.dispatch_at)}}</template></el-table-column>
          <el-table-column label="返场截止" min-width="165"><template #default="{row}">{{date(row.return_at)}}</template></el-table-column>
        </el-table>
      </el-card>
      <el-card shadow="never" class="orders-card">
        <template #header><b>交付订单</b></template>
        <el-table :data="payload.orders" stripe>
          <el-table-column prop="order_id" label="订单" min-width="100" />
          <el-table-column prop="customer_name" label="客户" min-width="140" />
          <el-table-column label="产品与数量" min-width="190"><template #default="{row}"><div v-for="item in row.items" :key="item.product_id">{{item.product_name}} × {{item.quantity}}</div></template></el-table-column>
          <el-table-column label="最早交付" min-width="170"><template #default="{row}">{{date(row.window_start)}}</template></el-table-column>
          <el-table-column label="交付截止" min-width="170"><template #default="{row}">{{date(row.window_end)}}</template></el-table-column>
        </el-table>
      </el-card>
    </template>
    <el-dialog v-model="detailsOpen" :title="loadedRecord?.name || '方案详情'" width="min(1200px,96vw)" top="5vh" destroy-on-close><div class="detail-scroll"><SupplyHistoryResult v-if="loadedRecord" :record="loadedRecord" :initial-solution-id="loadedSolutionId" /></div><template #footer><el-button @click="detailsOpen=false">关闭</el-button></template></el-dialog>
  </div>
</template>

<script setup>
import {computed,onBeforeUnmount,onMounted,ref,watch} from 'vue'
import {useRoute,useRouter} from 'vue-router'
import {api} from '../api/client'
import {dateTime,formatMinutes,timestamp} from '../utils/businessTime'
import {chooseSupplySolution,readSupplySelection,saveSupplySelection} from '../utils/supplyDashboardSelection'
import SavedResultTimeline from '../components/operations/SavedResultTimeline.vue'
import SupplyHistoryResult from '../components/SupplyHistoryResult.vue'

const route=useRoute(),router=useRouter(),endpoint='/scheduletool/schedulePage/history'
const plans=ref([]),plansLoading=ref(false),recordLoading=ref(false),error=ref('')
const draftId=ref(''),draftRecord=ref(null),draftSolutionId=ref(null)
const unbinding=ref(false)
const loadedRecord=ref(null),loadedSolutionId=ref(null),detailsOpen=ref(false)
const payload=computed(()=>loadedRecord.value?.payload)
const solution=computed(()=>payload.value?.solutions.find(s=>s.id===loadedSolutionId.value))
const origin=computed(()=>timestamp(payload.value?.origin_at))
const previewTime=computed(()=>origin.value+Math.min(...(solution.value?.timeline || []).map(t=>t.start))*60)
const date=value=>dateTime(value,{full:true})
const kpis=computed(()=>[
  {label:'订单总数',value:loadedRecord.value?.order_count ?? '—'},
  {label:'产品数量（台）',value:loadedRecord.value?.units ?? '—'},
  {label:'方案总成本（元）',cost:true,value:solution.value?Number(solution.value.cost).toLocaleString('zh-CN',{maximumFractionDigits:2}):'—'},
  {label:'交付惩罚时间（分钟）',value:solution.value?formatMinutes(solution.value.penalty_minutes,'minutes'):'—'},
])
const planOptions=computed(()=>{
  const result=[...plans.value]
  for(const p of [draftRecord.value,loadedRecord.value])if(p&&!result.some(r=>r.id===p.id))result.unshift(p)
  return result
})
let listRequest=0,detailRequest=0,routeRequest=0,ready=false,active=true
function storage(){try{return window.localStorage}catch{return null}}
async function fetchPlans(keyword=''){
  const request=++listRequest;plansLoading.value=true;error.value=''
  try{const {data}=await api.get(endpoint,{params:{page_size:100,keyword:typeof keyword==='string'?keyword:''}});if(request===listRequest)plans.value=data.records}
  catch(e){if(request===listRequest)error.value=String(e.response?.data?.message||e.message)}
  finally{if(request===listRequest)plansLoading.value=false}
}
async function selectDraft(key,preferred){
  const request=++detailRequest;draftRecord.value=null;draftSolutionId.value=null;error.value='';recordLoading.value=true
  try{
    const {data}=await api.get(`${endpoint}/${encodeURIComponent(key)}`)
    if(request!==detailRequest)return false
    draftRecord.value=data;draftSolutionId.value=chooseSupplySolution(data,preferred)
    return true
  }catch(e){if(request===detailRequest)error.value=String(e.response?.data?.message||e.message);return false}
  finally{if(request===detailRequest)recordLoading.value=false}
}
async function applyDraft(){
  if(!active || !draftRecord.value || !draftSolutionId.value)return
  loadedRecord.value=draftRecord.value;loadedSolutionId.value=draftSolutionId.value;detailsOpen.value=false
  saveSupplySelection(storage(),loadedRecord.value.id,loadedSolutionId.value)
  try{await api.post('/api/order-flow/bind',{history_id:loadedRecord.value.id})}catch{}
  const query={record:loadedRecord.value.id,solution:String(loadedSolutionId.value)}
  if(route.query.record!==query.record || route.query.solution!==query.solution)await router.replace({path:'/home/supply-chain/dashboard',query})
}
async function unbindPlan(){
  unbinding.value=true
  try{
    await api.post('/api/order-flow/unbind')
    loadedRecord.value=null;loadedSolutionId.value=null;draftId.value='';draftRecord.value=null;draftSolutionId.value=null
    try{storage()?.removeItem('metaforge.supply-dashboard.selection.v1')}catch{}
    if(route.query.record || route.query.solution)await router.replace({path:'/home/supply-chain/dashboard'})
  }catch(e){error.value=String(e.response?.data?.detail||e.message)}
  finally{unbinding.value=false}
}
async function loadRouteSelection(){
  if(!active)return
  const request=++routeRequest
  const saved=readSupplySelection(storage())
  const explicit=typeof route.query.record==='string'?route.query.record:''
  const key=explicit || saved?.recordId || plans.value[0]?.id
  if(!key)return
  const preferred=route.query.solution || (saved?.recordId===key?saved.solutionId:null)
  if(loadedRecord.value?.id===key && loadedSolutionId.value===chooseSupplySolution(loadedRecord.value,preferred))return
  draftId.value=key
  const found=await selectDraft(key,preferred)
  if(request!==routeRequest)return
  if(found){await applyDraft();return}
  // An explicit invalid bookmark remains an error. A stale local preference can recover.
  if(!explicit && plans.value[0] && key!==plans.value[0].id){draftId.value=plans.value[0].id;if(await selectDraft(draftId.value))await applyDraft()}
}
function download(){
  const result={...loadedRecord.value,viewed_solution_id:loadedSolutionId.value}
  const url=URL.createObjectURL(new Blob([JSON.stringify(result,null,2)],{type:'application/json'}))
  const a=document.createElement('a');a.href=url;a.download=`supply-plan-${loadedRecord.value.id}.json`;a.click();setTimeout(()=>URL.revokeObjectURL(url),1000)
}
watch(()=>[route.query.record,route.query.solution],()=>{if(ready)loadRouteSelection()})
onMounted(async()=>{await fetchPlans();if(!active)return;await loadRouteSelection();if(active)ready=true})
onBeforeUnmount(()=>{active=false;ready=false;listRequest++;detailRequest++;routeRequest++})
</script>

<style scoped>
.supply-dashboard{display:flex;flex-direction:column;gap:14px;min-width:0}.kpis{display:grid;grid-template-columns:repeat(4,minmax(0,1fr));gap:12px}.kpi-label{font-size:13px;color:#7b899d}.kpi-value{font-size:27px;font-weight:650;line-height:1.6;color:#243a53}.card-header{display:flex;align-items:center;justify-content:space-between;gap:12px}.card-header b{font-size:15px}.header-actions{display:flex;align-items:center;gap:10px}.plan-controls{display:flex;align-items:flex-end;gap:14px;flex-wrap:wrap}.plan-controls label{display:block;font-size:12px;color:#738398;margin-bottom:7px}.plan-field{flex:2;min-width:250px}.solution-field{flex:1;min-width:180px;max-width:280px}.plan-controls .el-select{width:100%}.load-actions{display:flex;gap:8px;padding-bottom:1px}.loaded-context{display:flex;align-items:center;gap:10px 24px;flex-wrap:wrap;margin-top:16px;font-size:12px;color:#7c8b9d}.loaded-context b{color:#526780;font-weight:500}.error{margin-bottom:14px}.batch-table{margin-top:18px}.detail-scroll{max-height:calc(100vh - 240px);overflow:auto;min-height:160px}@media(max-width:900px){.kpis{grid-template-columns:repeat(2,minmax(0,1fr))}.plan-field{min-width:220px}.load-actions{width:100%}}@media(max-width:520px){.kpi-value{font-size:23px}.plan-field,.solution-field{min-width:0;flex:1 1 100%;max-width:none}.header-actions{gap:5px}}
</style>
