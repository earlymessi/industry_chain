<template>
  <div class="page">
    <el-card shadow="never" class="top">
      <template #header>
        <div class="row">
          <div class="h">能耗负荷全景监控</div>
          <div class="spacer" />
          <el-button @click="refreshAll" :loading="loading">刷新数据</el-button>
        </div>
      </template>

      <el-descriptions :column="4" border>
        <el-descriptions-item label="当前时间">{{ $dateTime(Date.now()/1000) }}</el-descriptions-item>
        <el-descriptions-item label="当前电价">{{ currentPrice }} 元/kWh</el-descriptions-item>
        <el-descriptions-item label="最优能耗算法">{{ bestAlgoName }}</el-descriptions-item>
        <el-descriptions-item label="算法数量">{{ ranked.length }}</el-descriptions-item>
      </el-descriptions>
    </el-card>

    <div class="resource-panels">
    <el-card shadow="never" class="price-card">
      <template #header><div class="row"><div class="h">分时电价 <small>元/kWh · 北京时间</small></div><div class="spacer" /><el-button type="primary" size="small" :loading="savingPrices" @click="savePrices">保存电价</el-button></div></template>
      <table class="price-matrix" aria-label="24小时分时电价矩阵"><tbody><tr v-for="r in 4" :key="r"><td v-for="c in 6" :key="c"><label :for="`price-${(r-1)*6+c-1}`">{{String((r-1)*6+c-1).padStart(2,'0')}}:00</label><input :id="`price-${(r-1)*6+c-1}`" v-model.number="priceDraft[(r-1)*6+c-1]" type="number" min="0" step="0.001" :aria-label="`${(r-1)*6+c-1}时电价`" /></td></tr></tbody></table>
    </el-card>

    <el-card shadow="never" class="downtime-card">
      <template #header>
        <div class="row">
          <div class="h">停机 / 保养窗口</div>
          <div class="spacer" />
          <el-button size="small" @click="addDowntimeBlock">新增</el-button>
          <el-button type="primary" size="small" :loading="savingDowntime" @click="saveDowntimeBlocks">保存</el-button>
        </div>
      </template>
      <el-table :data="downtimeBlocks" size="small" max-height="220" border empty-text="暂无停机窗口">
        <el-table-column label="机台" width="85">
          <template #default="{ row }">
            <el-input-number v-model="row.machine_id" :min="0" :step="1" controls-position="right" />
          </template>
        </el-table-column>
        <el-table-column label="开始时间" min-width="145">
          <template #default="{ row }">
            <BusinessDateInput v-model="row.start" controls-position="right" />
          </template>
        </el-table-column>
        <el-table-column label="结束时间" min-width="145">
          <template #default="{ row }">
            <BusinessDateInput v-model="row.end" controls-position="right" />
          </template>
        </el-table-column>
        <el-table-column label="说明" min-width="90">
          <template #default="{ row }">
            <el-input v-model="row.label" placeholder="保养/故障" />
          </template>
        </el-table-column>
        <el-table-column label="操作" width="65">
          <template #default="{ $index }">
            <el-button type="danger" text @click="downtimeBlocks.splice($index, 1)">删除</el-button>
          </template>
        </el-table-column>
      </el-table>
    </el-card>

    </div>

    <el-alert
      v-if="!store.results"
      type="info"
      show-icon
      title="暂无排程数据"
      description="请先在“排程中心”运行一次排程，再查看能耗曲线和排名。"
      class="mt"
    />

    <el-row v-if="store.results" :gutter="12" class="mt">
      <el-col :lg="18" :md="24">
        <el-card shadow="never">
          <template #header>
            <div class="h">各算法功率负荷（kW，按分钟统计）</div>
          </template>
          <div ref="chartRef" class="chart"></div>
        </el-card>
      </el-col>
      <el-col :lg="6" :md="24">
        <el-card shadow="never">
          <template #header>
            <div class="h">能耗成本估算排名</div>
          </template>
          <el-table :data="ranked" stripe size="small">
            <el-table-column type="index" label="#" width="50" />
            <el-table-column prop="name" label="算法" min-width="120" />
            <el-table-column label="总能耗" width="90" align="right">
              <template #default="{ row }">{{ fmt(row.totalEnergy) }}</template>
            </el-table-column>
            <el-table-column label="预估成本" width="90" align="right">
              <template #default="{ row }">{{ fmt(row.totalCost) }}</template>
            </el-table-column>
          </el-table>
        </el-card>
      </el-col>
    </el-row>
  </div>
</template>

<script setup>
import { at, formatMinutes, minutes, originOf, axis, context } from '../utils/businessTime'
import { computed, nextTick, onMounted, onUnmounted, ref, watch } from 'vue'
import { ElMessage } from 'element-plus'
import * as echarts from 'echarts'
import { api } from '../api/client'
import { energyMinuteSeries } from '../utils/energyMinutes'
import { useResultsStore } from '../stores/useResultsStore'

const store = useResultsStore()
const loading = ref(false)
const savingDowntime = ref(false)
const savingPrices=ref(false),priceDraft=ref([])
const config = ref(null)
const downtimeBlocks = ref([])
const chartRef = ref(null)
let chart = null

const clockNow=ref(Date.now())
const hour = computed(()=>Number(new Intl.DateTimeFormat('en-GB',{timeZone:'Asia/Shanghai',hour:'2-digit',hourCycle:'h23'}).format(clockNow.value)))
let priceClock

const currentPrice = computed(() => {
  const prices = config.value?.hourly_prices
  if (!prices || !Array.isArray(prices)) return '-'
  return prices[hour.value] ?? '-'
})

function hourlyPriceAt(t) {
  const prices = config.value?.hourly_prices
  if (!prices || !prices.length) return 1
  const date=new Date((store.currentPlanOriginAt+Number(t)*3600)*1000)
  const h=Number(new Intl.DateTimeFormat('en-GB',{timeZone:'Asia/Shanghai',hour:'2-digit',hourCycle:'h23'}).format(date))
  return Number(prices[h] ?? 1)
}

function powerForMachine(machineId) {
  const p = config.value?.machine_powers?.[String(machineId)]
  return Number(p ?? 1)
}

function buildSeriesFromGantt(ganttData) {
  return energyMinuteSeries(ganttData,powerForMachine,hourlyPriceAt)
}

const ranked = computed(() => {
  if (!store.results) return []
  const arr = []
  for (const k of Object.keys(store.results)) {
    const r = store.results[k]
    const built = buildSeriesFromGantt(r.gantt_data || [])
    arr.push({
      id: r.id,
      name: r.name,
      totalEnergy: built.energy,
      totalCost: built.cost,
    })
  }
  return arr.sort((a, b) => a.totalCost - b.totalCost)
})

const bestAlgoName = computed(() => (ranked.value.length ? ranked.value[0].name : '-'))

function fmt(v, digits = 2) {
  if (v === undefined || v === null || Number.isNaN(Number(v))) return '-'
  return Number(v).toFixed(digits)
}

function renderChart() {
  if (!chartRef.value || !store.results) return
  if (chart) chart.dispose()
  chart = echarts.init(chartRef.value)

  const palette = ['#5470c6', '#91cc75', '#fac858', '#ee6666', '#73c0de', '#3ba272', '#fc8452', '#9a60b4']
  const series = []
  let maxT = 0
  let i = 0

  for (const k of Object.keys(store.results)) {
    const r = store.results[k]
    const built = buildSeriesFromGantt(r.gantt_data || [])
    maxT = Math.max(maxT, built.timeline.length)
    series.push({
      name: r.name,
      type: 'line',
      smooth: true,
      showSymbol: false,
      lineStyle: { width: 2, color: palette[i % palette.length] },
      data: built.power,
    })
    i += 1
  }

  chart.setOption({
    tooltip: { trigger: 'axis' },
    legend: { bottom: 0 },
    grid: { left: '3%', right: '3%', bottom: '12%', containLabel: true },
    xAxis: { type: 'category', name: '北京时间', data: Array.from({ length: maxT }, (_, t) => at(t,'minutes')) },
    yAxis: { type: 'value', name: 'kW' },
    series,
  })
}

function syncDowntimeFromConfig() {
  const blocks = config.value?.downtime_blocks
  downtimeBlocks.value = Array.isArray(blocks)
    ? blocks.map((b) => ({
        machine_id: Number(b.machine_id ?? 0),
        start: Number(b.start ?? 0),
        end: Number(b.end ?? 0),
        label: b.label || 'downtime',
      }))
    : []
}

function addDowntimeBlock() {
  downtimeBlocks.value.push({
    machine_id: 0,
    start: 0,
    end: 8,
    label: '保养',
  })
}

async function saveDowntimeBlocks() {
  if (!config.value?.machine_powers || !config.value?.hourly_prices) {
    ElMessage.warning('请先加载资源配置')
    return
  }
  for (const b of downtimeBlocks.value) {
    if (Number(b.end) <= Number(b.start)) {
      ElMessage.warning(`机台 ${b.machine_id} 的结束时间必须大于开始时间`)
      return
    }
  }
  savingDowntime.value = true
  try {
    const payload = {
      machine_powers: config.value.machine_powers,
      hourly_prices: config.value.hourly_prices,
      maintenance_limits: config.value.maintenance_limits || {},
      downtime_blocks: downtimeBlocks.value.map((b) => ({
        machine_id: Number(b.machine_id),
        start: Number(b.start),
        end: Number(b.end),
        label: b.label || 'downtime',
      })),
    }
    const { data } = await api.put('/api/resources/config', payload)
    if (data?.status === 'success') {
      config.value = data.config || payload
      syncDowntimeFromConfig()
      ElMessage.success('停机窗口已保存，下次排程将生效')
    } else {
      ElMessage.error('保存失败')
    }
  } catch (e) {
    ElMessage.error(`保存失败: ${e}`)
  } finally {
    savingDowntime.value = false
  }
}

async function loadConfig() {
  loading.value = true
  try {
    const { data } = await api.get('/api/resources/config')
    config.value = data
    priceDraft.value=[...data.hourly_prices]
    syncDowntimeFromConfig()
  } finally {
    loading.value = false
  }
}

async function savePrices(){
  if(priceDraft.value.length!==24||priceDraft.value.some(v=>v==null||v===''||!Number.isFinite(Number(v))||Number(v)<0)){ElMessage.warning('请填写完整的24小时电价');return}
  savingPrices.value=true
  try{const {data}=await api.patch('/api/resources/config',{hourly_prices:priceDraft.value.map(Number)});config.value=data.config;priceDraft.value=[...data.config.hourly_prices];ElMessage.success('电价已保存，成本估算已更新')}catch(e){ElMessage.error(e.response?.data?.detail||e.message)}finally{savingPrices.value=false}
}

async function refreshAll() {
  await loadConfig()
  await nextTick()
  renderChart()
}

watch(
  () => [store.results, config.value],
  async () => {
    await nextTick()
    renderChart()
  },
  { deep: true },
)

onMounted(()=>{refreshAll();priceClock=setInterval(()=>{clockNow.value=Date.now()},60000)})
onUnmounted(() => {
  clearInterval(priceClock)
  if (chart) chart.dispose()
})
</script>

<style scoped>
.page { display: flex; flex-direction: column; gap: 12px; }
.row { display:flex; align-items:center; gap: 12px; }
.h { font-weight: 700; }
.spacer { flex: 1; }
.mt { margin-top: 0; }
.top :deep(.el-card__body) { padding-top: 8px; }
.chart { width: 100%; height: 520px; }
.resource-panels{display:grid;grid-template-columns:minmax(0,1fr) minmax(0,1fr);gap:12px;align-items:stretch}.resource-panels .row{flex-wrap:wrap;gap:8px}.resource-panels .h{font-size:14px}.h small{font-weight:400;color:#8795a6;font-size:11px}.price-matrix{border-collapse:collapse;table-layout:fixed;width:100%}.price-matrix td{border:1px solid #e5ebf3;padding:5px 3px;text-align:center}.price-matrix label{display:block;font-size:11px;color:#8a98aa;line-height:16px}.price-matrix input{width:100%;box-sizing:border-box;border:0;background:transparent;text-align:center;font-family:inherit;font-size:13px;font-weight:500;color:#345879;padding:3px 0;outline-color:#409eff;appearance:textfield;-moz-appearance:textfield}.price-matrix input::-webkit-inner-spin-button,.price-matrix input::-webkit-outer-spin-button{appearance:none;margin:0}.downtime-card :deep(.el-input-number){width:100%;min-width:0}.resource-panels :deep(.el-card__body){padding:12px}.resource-panels :deep(.el-card__header){padding:12px 14px}@media(max-width:1050px){.resource-panels{grid-template-columns:1fr}}
</style>
