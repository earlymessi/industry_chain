<template>
  <div class="agv-page">
    <el-card shadow="never"><template #header><div class="row"><b>机台间转运时间</b><div class="spacer"/><el-button size="small" @click="routes.push({from_machine:null,to_machine:null,travel_minutes:5})">新增路线</el-button><el-button type="primary" size="small" :loading="saving" @click="saveRoutes">保存路线</el-button></div></template>
      <el-table :data="routes" size="small" empty-text="添加需要转运的有向路线，反向路线可单独配置">
        <el-table-column v-for="field in ['from_machine','to_machine']" :key="field" :label="field==='from_machine'?'起点设备':'终点设备'" min-width="180"><template #default="{row}"><el-select v-model="row[field]" filterable><el-option v-for="m in machines" :key="m.id" :value="m.id" :label="`M${m.id} · ${m.name||'设备'}`" /></el-select></template></el-table-column>
        <el-table-column label="转运时间（分钟）" min-width="160"><template #default="{row}"><el-input-number v-model="row.travel_minutes" :min="0" :precision="3" controls-position="right" /></template></el-table-column>
        <el-table-column label="操作" width="75"><template #default="{$index}"><el-button link type="danger" @click="routes.splice($index,1)">删除</el-button></template></el-table-column>
      </el-table><p class="hint">保存后，在智能排产同步AGV时间并重新排程，转运耗时计入接收工序。</p>
    </el-card>
    <el-card shadow="never"><template #header><div class="row"><b>计划AGV调度</b><div class="spacer"/><el-select v-model="selectedAlgo" placeholder="选择排程方案" style="width:240px"><el-option v-for="r in results" :key="r.id" :value="r.id" :label="r.name" /></el-select><el-button type="primary" :loading="loading" :disabled="!selectedAlgo" @click="generate">生成计划</el-button></div></template>
      <el-alert v-if="!results.length" title="请先加载或计算生产排程方案" type="info" :closable="false" />
      <template v-if="plan"><div class="summary"><span>搬运任务 <b>{{plan.task_count}}</b></span><span>AGV <b>{{plan.fleet.length}}</b></span><span>总转运 <b>{{Number(plan.total_travel_minutes.toFixed(3))}}分钟</b></span><el-tag :type="plan.conflict_count?'warning':'success'">{{plan.conflict_count?`${plan.conflict_count}项待调整`:'时间可衔接'}}</el-tag></div>
        <el-table :data="plan.tasks" size="small" stripe empty-text="此方案没有跨设备搬运任务"><el-table-column prop="job_name" label="工单" min-width="135"/><el-table-column label="路线" width="100"><template #default="{row}">M{{row.from_machine}} → M{{row.to_machine}}</template></el-table-column><el-table-column prop="assigned_agv" label="AGV" width="60"/><el-table-column v-for="field in timeFields" :key="field.key" :label="field.label" min-width="150"><template #default="{row}">{{time(row[field.key])}}</template></el-table-column><el-table-column label="转运（分钟）" width="110"><template #default="{row}">{{row.travel_time==null?'未配置':formatMinutes(row.travel_time)}}</template></el-table-column><el-table-column prop="reason" label="计划检查" min-width="190"/></el-table>
      </template><el-empty v-else-if="results.length" description="选择方案生成AGV计划" :image-size="65" />
    </el-card>
  </div>
</template>
<script setup>
import {computed,onMounted,ref,watch} from 'vue'
import {ElMessage} from 'element-plus'
import {api} from '../api/client'
import {at,formatMinutes} from '../utils/businessTime'
import {useResultsStore} from '../stores/useResultsStore'
const store=useResultsStore(),routes=ref([]),machines=ref([]),selectedAlgo=ref(''),plan=ref(null),loading=ref(false),saving=ref(false)
const results=computed(()=>Object.values(store.results||{}).sort((a,b)=>a.best_score-b.best_score))
const time=value=>value==null?'—':at(value)
const timeFields=[{key:'planned_pickup',label:'计划取货'},{key:'arrival_time',label:'预计到达'},{key:'delivery_deadline',label:'最晚到达'}]
async function saveRoutes(){const keys=new Set();for(const r of routes.value){const key=r.from_machine+':'+r.to_machine;if(r.from_machine==null||r.to_machine==null||r.travel_minutes==null||!Number.isFinite(Number(r.travel_minutes))||r.travel_minutes<0||keys.has(key)){ElMessage.warning('请填写完整的路线和时间，路线不能重复');return}keys.add(key)}saving.value=true;try{const {data}=await api.patch('/api/resources/config',{agv_travel_times:routes.value});routes.value=data.config.agv_travel_times;plan.value=null;ElMessage.success('路线已保存，请同步AGV工时并重新排产')}catch(e){ElMessage.error(e.response?.data?.detail||e.message)}finally{saving.value=false}}
async function generate(){if(!selectedAlgo.value)return;loading.value=true;try{plan.value=(await api.post('/api/logistics/plan',store.results[selectedAlgo.value]?.gantt_data||[])).data}catch(e){ElMessage.error(e.response?.data?.detail||e.message)}finally{loading.value=false}}
watch(selectedAlgo,()=>{plan.value=null})
watch(()=>store.results,()=>{plan.value=null;if(!results.value.some(r=>r.id===selectedAlgo.value))selectedAlgo.value=results.value[0]?.id||''},{deep:true})
onMounted(async()=>{try{const [config,layout]=await Promise.all([api.get('/api/resources/config'),api.get('/api/logistics/layout')]);routes.value=config.data.agv_travel_times||[];machines.value=layout.data.machines||[];selectedAlgo.value=results.value[0]?.id||'';if(selectedAlgo.value)await generate()}catch(e){ElMessage.error(e.response?.data?.detail||e.message)}})
</script>
<style scoped>.agv-page{display:flex;flex-direction:column;gap:14px}.row,.summary{display:flex;align-items:center;gap:12px;flex-wrap:wrap}.spacer{flex:1}.summary{margin-bottom:16px;color:#65778e}.hint{font-size:12px;color:#7c8b9d;margin:12px 0 0}.el-select{width:100%}.el-input-number{max-width:100%}</style>
