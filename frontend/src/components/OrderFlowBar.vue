<template>
  <div class="order-flow-bar">
    <span>订单计划</span>
    <el-select v-model="selected" filterable placeholder="选择订单总体计划" style="width:290px" :loading="busy">
      <el-option v-for="p in programs" :key="p.id" :value="p.id" :label="`${p.name} · ${p.units}台`" />
    </el-select>
    <el-button :loading="busy" :disabled="!selected" @click="associate">关联并载入需求</el-button>
    <el-tag v-if="status" :type="status==='ready'?'success':'warning'">{{ status==='ready'?'已保存排程':status==='partial'?'部分批次已排':'待排程' }}</el-tag>
    <el-button v-if="context?._id" link type="primary" @click="openRequirements">BOM与时间分配</el-button>
    <el-button v-if="stage==='assembly' && allowAssemblyConfig && context?.workflow_mode==='manual_stages'" type="primary" @click="openAssembly">配置组装并排程</el-button>
  </div>
  <el-dialog v-model="open" :title="editing?'组装工时与工位':'订单需求与建议时间'" width="960px" destroy-on-close>
    <el-alert v-if="error" :title="error" type="error" :closable="false" />
    <template v-if="requirements">
      <el-alert v-if="requirements.windows.some(w=>!w.feasible)" title="当前组装预留后生产时间不足，请调整工时、工位或总体期限" type="warning" :closable="false" />
      <el-table :data="requirements.windows" size="small" max-height="180">
        <el-table-column prop="name" label="批次" min-width="130" />
        <el-table-column label="生产建议最迟完工" min-width="155"><template #default="{row}">{{date(row.production_due_at)}}</template></el-table-column>
        <el-table-column label="组装建议开始" min-width="155"><template #default="{row}">{{date(row.assembly_start_at)}}</template></el-table-column>
        <el-table-column label="成品完成期限" min-width="155"><template #default="{row}">{{date(row.finished_due_at)}}</template></el-table-column>
        <el-table-column label="组装预计分钟" width="110"><template #default="{row}">{{row.assembly_minutes.toFixed(1)}}</template></el-table-column>
      </el-table>
      <p class="hint">按当前工时、工位和日历估算；正式排程以部件到齐时间为准，允许批次衔接。</p>
      <template v-if="editing">
        <el-table :data="requirements.operations" size="small">
          <el-table-column prop="name" label="组装工序" min-width="140" />
          <el-table-column label="工时（分钟/台）" width="200"><template #default="{row}"><el-input-number v-model="row.minutes" :min="0.001" :step="1" :precision="3" /></template></el-table-column>
          <el-table-column label="启用工位"><template #default="{row}"><el-select v-model="row.resources" multiple style="width:100%"><el-option v-for="r in row.allowedResources" :key="r" :value="r" :label="resourceName(r)" /></el-select></template></el-table-column>
        </el-table>
      </template>
      <el-table v-else :data="visibleParts" size="small" max-height="370">
        <el-table-column prop="product" label="成品" min-width="180" />
        <el-table-column prop="name" label="部件" min-width="140" />
        <el-table-column prop="per_unit" label="单台用量" width="90" />
        <el-table-column prop="quantity" label="总需求" width="90" />
        <el-table-column prop="uom" label="单位" width="60" />
        <el-table-column prop="source" label="来源" width="70" />
        <el-table-column prop="site" label="供给地点" min-width="150" />
      </el-table>
    </template>
    <template #footer><el-button @click="open=false">关闭</el-button><el-button v-if="editing" :loading="busy" @click="schedule(true)">保存参数与时间建议</el-button><el-button v-if="editing" type="primary" :loading="busy" @click="schedule(false)">计算并保存组装方案</el-button></template>
  </el-dialog>
</template>
<script setup>
import {computed,onMounted,onUnmounted,ref} from 'vue'
import {ElMessage} from 'element-plus'
import {api} from '../api/client'
const props=defineProps({stage:{type:String,default:'all'},allowAssemblyConfig:{type:Boolean,default:false}})
const emit=defineEmits(['context','updated','associated'])
const context=ref(null),busy=ref(false),programs=ref([]),selected=ref(''),open=ref(false),editing=ref(false),requirements=ref(null),error=ref('')
const status=computed(()=>context.value?.stages?.[props.stage]?.status)
const visibleParts=computed(()=>props.stage==='production'?requirements.value?.parts.filter(p=>p.source==='自制'):requirements.value?.parts||[])
const date=s=>new Date(s*1000).toLocaleString('zh-CN',{timeZone:'Asia/Shanghai',year:'numeric',month:'2-digit',day:'2-digit',hour:'2-digit',minute:'2-digit'})
const resourceName=id=>requirements.value?.resources.find(r=>r.id===id)?.name||id
let timer,stamp=''
async function refresh(){
  try{
    const {data}=await api.get('/api/order-flow');context.value=data
    if(!selected.value)selected.value=data._id||''
    const next=(data._id||'')+':'+(data.revision||'')+':'+(data.production_plan_ids||[]).join(',')
    if(next!==stamp){stamp=next;emit('context',data);emit('updated',data)}
  }catch{}
}
async function list(){try{programs.value=(await api.get('/api/order-flow/programs')).data.programs}catch{}}
async function associate(){
  busy.value=true
  try{const {data}=await api.post('/api/order-flow/associate',{program_id:selected.value,stage:props.stage});context.value=data;emit('associated',data);await refresh();ElMessage.success('已载入订单需求，请配置参数后排程')}
  catch(e){ElMessage.error(e.response?.data?.detail||'关联失败')}finally{busy.value=false}
}
async function loadRequirements(edit){
  editing.value=edit;open.value=true;error.value='';requirements.value=null
  try{const {data}=await api.get('/api/order-flow/requirements');for(const op of data.operations)op.allowedResources=[...(op.allowed_resources||op.resources)];requirements.value=data}
  catch(e){error.value=e.response?.data?.detail||'需求加载失败'}
}
const openRequirements=()=>loadRequirements(false),openAssembly=()=>loadRequirements(true)
async function schedule(configureOnly=false){
  if(!requirements.value)return
  busy.value=true;error.value=''
  try{await api.post('/api/order-flow/stages/assembly/configure-and-schedule',{program_id:requirements.value.program_id,revision:requirements.value.revision,configure_only:configureOnly,operations:requirements.value.operations.map(({id,minutes,resources})=>({id,minutes,resources}))});open.value=false;await refresh();ElMessage.success(configureOnly?'参数已保存，时间建议已更新；尚未生成组装排程':'组装方案已保存，请到物流配置车辆并计算')}
  catch(e){error.value=e.response?.data?.detail||'组装计算失败'}finally{busy.value=false}
}
onMounted(()=>{refresh();list();timer=setInterval(()=>{refresh();list()},10000)})
onUnmounted(()=>clearInterval(timer))
defineExpose({refresh})
</script>
<style scoped>
.order-flow-bar{display:flex;align-items:center;gap:12px;padding:10px 16px;background:#f0f6ff;border-bottom:1px solid #dce8f8;color:#526982;font-size:13px;flex-wrap:wrap}.hint{font-size:12px;color:#73849a}
</style>
