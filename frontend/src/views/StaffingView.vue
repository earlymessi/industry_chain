<template>
  <el-card shadow="never">
    <template #header>
      <div class="row">
        <div class="h">人员负荷与排班</div>
        <div class="spacer" />
        <el-select v-model="selectedAlgo" style="width:260px">
          <el-option v-for="r in sortedResults" :key="r.id" :label="r.name" :value="r.id" />
        </el-select>
        <el-button type="primary" :disabled="!hasResults" @click="refreshStaffing">负荷分析</el-button>
        <el-button :disabled="!hasResults" @click="previewDispatch">排班预览</el-button>
      </div>
    </template>

    <el-alert v-if="!hasResults" type="info" show-icon title="暂无排程结果，请先在排程中心运行算法" />

    <div class="gap-summary">
      <div><span>峰值需求</span><b>{{analysisReady ? `${stats.max_peak} 人` : '—'}}</b></div>
      <div><span>在岗可操作</span><b>{{skilledActive}} 人</b></div>
      <div :class="{'gap-danger':analysisReady && peakShortage>0}"><span>最大缺口</span><b>{{analysisReady ? `${peakShortage} 人` : '—'}}</b></div>
      <div><span>缺人时长</span><b>{{analysisReady ? `${Number(stats.shortage_minutes||0).toFixed(1)} 分钟` : '—'}}</b></div>
    </div>
    <el-alert v-if="analysisReady" :type="peakShortage>0?'error':'success'" :closable="false" show-icon class="mb" :title="peakShortage>0 ? `人力不足：峰值需要${stats.max_peak}人，可用${skilledActive}人，缺${peakShortage}人` : '当前在岗人员可覆盖本方案的机台需求'" />
    <div>
      <el-row :gutter="12">
        <el-col :lg="12" :md="24">
          <el-card shadow="never">
            <template #header><div class="row"><div class="h2">员工花名册</div><div class="spacer" /><el-button type="primary" size="small" @click="openStaff()">新增人员</el-button></div></template>
            <div class="mb">在岗可操作: <b>{{ skilledActive }}</b> 人</div>
            <el-table :data="staffList" size="small" max-height="320">
              <el-table-column prop="id" label="ID" width="56" />
              <el-table-column prop="name" label="姓名" width="72" />
              <el-table-column prop="role" label="角色" width="72" />
              <el-table-column label="技能" min-width="120">
                <template #default="{ row }">
                  <el-tag v-for="sk in row.skills || []" :key="sk" size="small" class="skill-tag">{{ sk }}</el-tag>
                </template>
              </el-table-column>
              <el-table-column label="在岗" width="72">
                <template #default="{ row }">
                  <el-switch v-model="row.is_active" @change="toggleStaff(row)" />
                </template>
              </el-table-column>
              <el-table-column label="操作" width="120" fixed="right"><template #default="{row}"><el-button link type="primary" @click="openStaff(row)">编辑</el-button><el-button link type="danger" @click="removeStaff(row)">删除</el-button></template></el-table-column>
            </el-table>
          </el-card>
        </el-col>
        <el-col :lg="12" :md="24">
          <el-card shadow="never">
            <template #header><div class="row"><div class="h2">人力需求与缺口</div><div class="spacer" /><el-button size="small" :disabled="!analysisReady" @click="locatePeak">定位峰值</el-button></div></template>
            <div ref="chartRef" class="chart"></div>
            <el-descriptions :column="4" border size="small">
              <el-descriptions-item label="峰值需求">{{ stats.max_peak || 0 }}</el-descriptions-item>
              <el-descriptions-item label="平均">{{ stats.avg_load || 0 }}</el-descriptions-item>
              <el-descriptions-item label="总工时（分钟）">{{ $minutes(stats.total_hours || 0) }}</el-descriptions-item>
              <el-descriptions-item label="缺口工作量（人·分钟）">{{ Number(stats.shortage_person_minutes||0).toFixed(1) }}</el-descriptions-item>
            </el-descriptions>
          </el-card>
        </el-col>
      </el-row>

      <el-card v-if="shortagePeriods.length" shadow="never" class="mt">
        <template #header><div class="h2">缺人时段</div></template>
        <el-table :data="shortagePeriods" size="small" max-height="240">
          <el-table-column label="开始时间" min-width="165"><template #default="{row}">{{$at(row.time)}}</template></el-table-column>
          <el-table-column label="结束时间" min-width="165"><template #default="{row}">{{$at(row.end)}}</template></el-table-column>
          <el-table-column prop="count" label="需求人数" width="95" />
          <el-table-column prop="available" label="可用人数" width="95" />
          <el-table-column label="缺口人数" width="95"><template #default="{row}"><b class="warn">{{row.shortage}}</b></template></el-table-column>
          <el-table-column label="运行机台" min-width="160"><template #default="{row}">{{row.machines.map(m=>'M'+m).join('、')}}</template></el-table-column>
          <el-table-column width="80"><template #default="{row}"><el-button link type="primary" @click="locate(row.time)">查看派工</el-button></template></el-table-column>
        </el-table>
      </el-card>
      <el-card shadow="never" class="mt">
        <template #header>
          <div class="row">
            <div class="h2">排班预览（与数字孪生同步）</div>
            <div class="spacer" />
            <span class="sim-label">仿真时刻 {{ $at(previewSimTime) }}</span>
            <el-slider v-model="previewSimTime" :min="0" :max="previewMaxTime" :step="1/60" style="width:220px" @change="previewDispatch" />
          </div>
        </template>
        <el-descriptions v-if="dispatchStats" :column="4" border size="small" class="mb">
          <el-descriptions-item label="运行机台">{{ dispatchStats.running_machines }}</el-descriptions-item>
          <el-descriptions-item label="已派工">{{ dispatchStats.assigned }}</el-descriptions-item>
          <el-descriptions-item label="缺人机台">{{ dispatchStats.shortage }}</el-descriptions-item>
          <el-descriptions-item label="在岗可操作">{{ dispatchStats.skilled_active }}</el-descriptions-item>
        </el-descriptions>
        <el-alert
          v-if="unassignedMachines.length"
          type="warning"
          :closable="false"
          show-icon
          class="mb"
          :title="`以下机台运行中但暂无操作员：M${unassignedMachines.join('、M')}`"
        />
        <el-table :data="dispatchRows" size="small" max-height="280" empty-text="当前时刻无运行机台或未派工">
          <el-table-column prop="name" label="姓名" width="90" />
          <el-table-column prop="role" label="角色" width="80" />
          <el-table-column label="技能" min-width="140">
            <template #default="{ row }">
              <el-tag v-for="sk in row.skills || []" :key="sk" size="small" class="skill-tag">{{ sk }}</el-tag>
            </template>
          </el-table-column>
          <el-table-column label="派工机台" min-width="140">
            <template #default="{ row }">M{{ row.machine_id }} · {{ row.job_name || '加工中' }}</template>
          </el-table-column>
          <el-table-column label="位置" width="120">
            <template #default="{ row }"><span v-if="row.position_known!==false">({{ row.x }}, {{ row.z }})</span><span v-else>未设置布局</span></template>
          </el-table-column>
        </el-table>
      </el-card>
    </div>
    <el-dialog v-model="staffOpen" :title="staffId==null?'新增人员':'编辑人员'" width="min(520px,94vw)" destroy-on-close>
      <el-form label-width="75px"><el-form-item label="姓名"><el-input v-model="staffForm.name" maxlength="60" /></el-form-item><el-form-item label="角色"><el-select v-model="staffForm.role" filterable allow-create default-first-option><el-option v-for="role in ['操作员','组长','质检','实习生']" :key="role" :value="role" /></el-select></el-form-item><el-form-item label="技能"><el-select v-model="staffForm.skills" multiple filterable allow-create default-first-option><el-option v-for="skill in ['数控','装配','磨床','管理','质检','辅助']" :key="skill" :value="skill" /></el-select></el-form-item><el-form-item label="班次"><el-input v-model="staffForm.shift" /></el-form-item><el-form-item label="等级"><el-select v-model="staffForm.level"><el-option v-for="level in ['L1','L2','L3']" :key="level" :value="level" /></el-select></el-form-item><el-form-item label="在岗"><el-switch v-model="staffForm.is_active" /></el-form-item></el-form><template #footer><el-button @click="staffOpen=false">取消</el-button><el-button type="primary" :loading="staffSaving" @click="saveStaff">保存</el-button></template>
    </el-dialog>
  </el-card>
</template>

<script setup>
import { at, formatMinutes, minutes, originOf, axis, context } from '../utils/businessTime'
import { computed, nextTick, onMounted, onUnmounted, ref, watch } from 'vue'
import * as echarts from 'echarts'
import { ElMessage, ElMessageBox } from 'element-plus'
import { api } from '../api/client'
import { useResultsStore } from '../stores/useResultsStore'

const store = useResultsStore()
const selectedAlgo = ref('')
const staffList = ref([])
const staffOpen=ref(false),staffSaving=ref(false),staffId=ref(null),staffForm=ref({})
function openStaff(row){staffId.value=row?.id??null;staffForm.value=row?{name:row.name,role:row.role,skills:[...(row.skills||[])],shift:row.shift||'早班',level:row.level||'L1',is_active:row.is_active!==false}:{name:'',role:'操作员',skills:['数控'],shift:'早班',level:'L1',is_active:true};staffOpen.value=true}
async function refreshStaffing(){await fetchStaff();if(await analyze())await previewDispatch()}
async function saveStaff(){if(!staffForm.value.name?.trim()||!staffForm.value.role?.trim()){ElMessage.warning('请填写姓名和角色');return}staffSaving.value=true;try{if(staffId.value==null)await api.post('/api/staff',staffForm.value);else await api.put(`/api/staff/${staffId.value}`,staffForm.value);staffOpen.value=false;await refreshStaffing();ElMessage.success('人员已保存')}catch(e){ElMessage.error(e.response?.data?.detail||e.message)}finally{staffSaving.value=false}}
async function removeStaff(row){try{await ElMessageBox.confirm(`删除人员“${row.name}”？`,'删除人员',{type:'warning',confirmButtonText:'删除',cancelButtonText:'取消'});await api.delete(`/api/staff/${row.id}`);await refreshStaffing();ElMessage.success('人员已删除')}catch(e){if(e!=='cancel'&&e!=='close')ElMessage.error(e.response?.data?.detail||e.message)}}
const chartData = ref([])
const stats = ref({}),shortagePeriods=ref([]),analysisReady=ref(false)
let analysisRevision=0,previewRevision=0
const dispatchRows = ref([])
const dispatchStats = ref(null)
const unassignedMachines = ref([])
const previewSimTime = ref(0)
const chartRef = ref(null)
let chart = null

const hasResults = computed(() => !!(store.results && Object.keys(store.results).length))
const sortedResults = computed(() => (store.results ? Object.values(store.results).sort((a, b) => a.best_score - b.best_score) : []))
const skilledActive = computed(() => stats.value.skilled_active ?? staffList.value.filter((s) => s.is_active && (s.skills || []).includes('数控')).length)
const peakShortage = computed(() => stats.value.peak_shortage ?? 0)

const previewMaxTime = computed(() => {
  const gantt = store.results?.[selectedAlgo.value]?.gantt_data || []
  if (!gantt.length) return 50
  return Math.ceil(Math.max(...gantt.map((t) => Number(t.end) || 0)))
})

async function fetchStaff() {
  try {
    const { data } = await api.get('/api/staff/list')
    staffList.value = Array.isArray(data) ? data : []
  } catch (e) {
    ElMessage.error(`获取员工失败: ${e}`)
  }
}

async function toggleStaff(staff) {
  try {
    await api.post(`/api/staff/toggle/${staff.id}`, { is_active: staff.is_active })
    if(await analyze())await previewDispatch()
  } catch (e) {
    staff.is_active = !staff.is_active
    ElMessage.error(`更新员工状态失败: ${e}`)
  }
}

async function analyze() {
  if (!selectedAlgo.value) return false
  const turn=++analysisRevision
  analysisReady.value=false
  try {
    const gantt = store.results[selectedAlgo.value]?.gantt_data || []
    const { data } = await api.post('/api/staffing/analyze', gantt)
    if(turn!==analysisRevision)return false
    const intervals=data.intervals||[]
    chartData.value = intervals.length ? [...intervals,{time:intervals.at(-1).end,count:0}] : data.timeline||[]
    stats.value = data.stats || {}
    shortagePeriods.value=data.shortages||[]
    analysisReady.value=!!gantt.length
    previewSimTime.value=Number(data.stats?.peak_time||0)
    await nextTick()
    try {
      renderChart()
    } catch (chartErr) {
      console.error(chartErr)
      ElMessage.warning('负荷数据已加载，但图表渲染失败，请刷新页面重试')
    }
    return true
  } catch (e) {
    if(turn!==analysisRevision)return false
    chartData.value=[];stats.value={};shortagePeriods.value=[];chart?.clear()
    ElMessage.error(`人力分析失败: ${e?.response?.data?.detail || e?.message || e}`)
  }
}

async function locate(time){previewSimTime.value=Number(time);await previewDispatch()}
const locatePeak=()=>locate(stats.value.peak_time||0)

async function previewDispatch() {
  if (!selectedAlgo.value) return
  const turn=++previewRevision
  try {
    const gantt = store.results[selectedAlgo.value]?.gantt_data || []
    const { data } = await api.post('/api/staffing/dispatch', {
      schedule_data: gantt,
      sim_time: previewSimTime.value,
    })
    if(turn!==previewRevision)return
    dispatchRows.value = data.assignments || []
    dispatchStats.value = data.stats || null
    unassignedMachines.value = data.unassigned_machines || []
  } catch (e) {
    const status = e?.response?.status
    if (status === 404) {
      ElMessage.error('排班预览接口未找到，请重启后端（cd tests && python main.py）后再试')
      return
    }
    ElMessage.error(`排班预览失败: ${e?.response?.data?.detail || e?.message || e}`)
  }
}

function renderChart() {
  if (!chartRef.value || !chartData.value.length) return
  if (chart) chart.dispose()
  chart = echarts.init(chartRef.value)

  const xData = chartData.value.map(d=>Number(d.time))
  const yData = chartData.value.map((d) => Number(d.count) || 0)
  const limit = Math.max(0, Number(skilledActive.value) || 0)
  const yMax = Math.max(...yData, limit, 1)

  chart.setOption({
    tooltip:{trigger:'axis',axisPointer:{label:{formatter:p=>at(p.value,'hours',context.origin,{seconds:true})}}},legend:{data:['需求人数','在岗可操作']},
    grid:{top:40,right:24,bottom:55,left:45,containLabel:true},
    dataZoom:[{type:'inside'},{type:'slider',height:16,bottom:5}],
    xAxis:{type:'value',min:0,...axis('hours')},
    yAxis:{type:'value',name:'人数',min:0,max:yMax+1,minInterval:1},
    visualMap:{type:'piecewise',show:false,seriesIndex:0,dimension:1,min:0,max:yMax+1,pieces:[{gte:0,lte:limit,color:'#67c23a'},{gt:limit,lte:yMax+1,color:'#f56c6c'}]},
    series:[{name:'需求人数',type:'line',step:'end',showSymbol:false,data:yData.map((v,i)=>[xData[i],v]),lineStyle:{width:3},areaStyle:{opacity:.15}},
      {name:'在岗可操作',type:'line',step:'end',showSymbol:false,data:xData.map(t=>[t,limit]),lineStyle:{color:'#909399',type:'dashed',width:2},itemStyle:{color:'#909399'}}],
  })
}

function resizeChart(){chart?.resize()}

watch([selectedAlgo,()=>store.results],async()=>{
  analysisRevision++;previewRevision++;analysisReady.value=false
  stats.value={};shortagePeriods.value=[];chartData.value=[];dispatchRows.value=[];dispatchStats.value=null;unassignedMachines.value=[];chart?.clear()
  if(selectedAlgo.value && await analyze())await previewDispatch()
})
watch(sortedResults,list=>{if(!list.some(r=>r.id===selectedAlgo.value))selectedAlgo.value=list[0]?.id||''},{immediate:true})
onMounted(async()=>{window.addEventListener('resize',resizeChart);await fetchStaff();if(await analyze())await previewDispatch()})

onUnmounted(() => {
  analysisRevision++;previewRevision++;window.removeEventListener('resize',resizeChart)
  if (chart) chart.dispose()
})
</script>

<style scoped>
.row { display:flex; align-items:center; gap: 12px; flex-wrap: wrap; }
.h, .h2 { font-weight: 700; }
.spacer { flex: 1; }
.chart { width: 100%; height: 320px; margin-bottom: 8px; }
.mb { margin-bottom: 8px; }
.mt { margin-top: 12px; }
.skill-tag { margin-right: 4px; margin-bottom: 2px; }
.sim-label { font-size: 13px; color: #606266; white-space: nowrap; }
.warn { color: #f56c6c; }
.gap-summary{display:grid;grid-template-columns:repeat(4,minmax(0,1fr));gap:12px;margin:12px 0}.gap-summary>div{padding:14px 18px;border:1px solid #ebeef5;border-radius:6px;background:#fafcff}.gap-summary span{display:block;color:#737e8c;font-size:13px;margin-bottom:6px}.gap-summary b{font-size:25px}.gap-summary .gap-danger{background:#fef0f0;border-color:#fab6b6;color:#c45656}@media(max-width:700px){.gap-summary{grid-template-columns:repeat(2,1fr)}}
</style>
