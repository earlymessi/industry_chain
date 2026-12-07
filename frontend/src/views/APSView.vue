<template>
  <OrderFlowBar stage="production" @context="loadOrderFlow" @associated="associateOrderFlow" />
  <el-row :gutter="12">
    <el-col :lg="16" :md="24">
      <el-card shadow="never">
        <template #header>
          <div class="row">
            <div class="h">工单池（优先级管理）</div>
            <div class="spacer" />
            <el-radio-group v-model="inputMode" size="small">
              <el-radio-button label="file">算例库</el-radio-button>
              <el-radio-button label="custom">自定义/数据库</el-radio-button>
            </el-radio-group>
          </div>
          <div v-if="inputMode === 'custom'" class="plan-bar">
            <span class="plan-bar-label">当前计划</span>
            <el-select
              v-model="selectedPlanId"
              filterable
              clearable
              placeholder="从数据库选择计划"
              size="small"
              class="plan-bar-select"
              :loading="plansLoading"
              @change="onApsPlanSelect"
            >
              <el-option v-for="p in planOptions" :key="p.id" :label="p.label" :value="p.id" />
            </el-select>
            <el-input
              v-model="planName"
              size="small"
              class="plan-bar-name"
              placeholder="计划名称（可编辑）"
              clearable
              @blur="onPlanNameBlur"
            />
            <el-button size="small" :loading="plansLoading" @click="refreshPlanList">刷新</el-button>
            <el-button size="small" type="success" :loading="savingPlan" @click="savePlanToDb">保存计划</el-button>
            <el-tag v-if="currentPlanId" size="small" type="info">已入库</el-tag>
            <el-tag v-else size="small" type="warning">未保存</el-tag>
          </div>
        </template>

        <div v-if="inputMode === 'file'">
          <el-form label-width="100px">
            <el-form-item label="基准算例">
              <el-select v-model="selectedBenchmark" placeholder="请选择文件" style="width:100%">
                <el-option v-for="f in benchmarks" :key="f" :label="f" :value="f" />
              </el-select>
            </el-form-item>
          </el-form>
        </div>

        <div v-else>
          <el-alert v-if="orderLinked" title="机台、工时为初始推荐，可在此修改；保存后采用你的生产配置。" type="info" :closable="false" style="margin-bottom:10px" />
          <div class="toolbar toolbar-lite">
            <el-button size="small" @click="loadTemplate">加载示例</el-button>
            <el-button size="small" type="primary" plain @click="addJob">添加工单</el-button>
          </div>

          <el-alert
            v-if="currentPlanId || planName"
            :title="planPoolBanner"
            type="success"
            :closable="false"
            show-icon
            class="plan-pool-banner"
          />

          <el-empty
            v-if="customJobs.length === 0"
            description="该计划暂无工单，点击「添加工单」编辑工序与工艺"
            class="plan-empty-hint"
          />

          <el-space v-else direction="vertical" fill style="width:100%">
            <el-card v-for="(job, jIndex) in customJobs" :key="jIndex" shadow="never" class="job-card">
              <template #header>
                <div class="job-head-grid">
                  <div class="job-field job-field-name">
                    <span class="field-label">工单名称</span>
                    <el-input v-model="job.name" placeholder="请输入工单名称" size="small" />
                  </div>
                  <div class="job-field job-field-prio">
                    <span class="field-label">优先级</span>
                    <div class="field-inline">
                      <el-tag :type="job.priority > 10 ? 'danger' : 'info'" size="small">
                        {{ job.priority > 10 ? '急单' : '普通单' }}
                      </el-tag>
                      <el-button size="small" link @click="togglePriority(jIndex)">切换优先级</el-button>
                    </div>
                  </div>
                  <div class="job-field job-field-due">
                    <span class="field-label">交期</span>
                    <BusinessDateInput
                      v-model="job.due_date"
                      size="small"
                      controls-position="right"
                      placeholder="自动"
                      class="field-full"
                    />
                  </div>
                  <div class="job-field job-field-qty">
                    <span class="field-label">数量</span>
                    <el-input-number
                      v-model="job.quantity"
                      :disabled="orderLinked"
                      :min="1"
                      :step="1"
                      size="small"
                      controls-position="right"
                      placeholder="可选"
                      class="field-full"
                      @change="syncJobTaskDurations(job)"
                    />
                  </div>
                  <div class="job-field job-field-act">
                    <el-button type="danger" plain size="small" @click="removeJob(jIndex)">删除工单</el-button>
                  </div>
                </div>
              </template>

              <div class="task-block">
                <div class="section-bar">
                  <span class="section-title">工序路线</span>
                  <el-button size="small" type="primary" plain @click="addTask(jIndex)">+ 添加工序</el-button>
                </div>

                <div class="data-table task-list">
                  <div class="data-row data-row-head task-row-cols">
                    <span class="cell-name">工序名称</span>
                    <span class="cell-mach">首选机台</span>
                    <span class="cell-alt">候选机台</span>
                    <span class="cell-dur">加工时长（分钟/批）</span>
                    <span class="cell-act">操作</span>
                  </div>
                  <div v-for="(row, tIndex) in job.tasks" :key="tIndex" class="task-item">
                    <div class="data-row data-row-body task-row-cols">
                      <div class="cell-name">
                        <el-input v-model="row.name" placeholder="如：卷料冲压" size="small" />
                      </div>
                      <div class="cell-mach">
                        <el-input-number
                          v-model="row.machine_id"
                          :min="0"
                          size="small"
                          controls-position="right"
                          class="field-full"
                        />
                      </div>
                      <div class="cell-alt">
                        <el-input
                          v-model="row.machine_options_text"
                          placeholder="多台用逗号，如 1,3"
                          size="small"
                        />
                      </div>
                      <div class="cell-dur">
                        <div class="duration-inline">
                          <BusinessTimeInput
                            v-model="row.duration"
                            :min="0.000001"
                            :step="0.000001"
                            :precision="6"
                            size="small"
                            controls-position="right"
                            class="field-full"
                            @change="row.duration_input_mode='manual'"
                          />
                        </div>
                      </div>
                      <div class="cell-act">
                        <el-button type="danger" link size="small" @click="removeTask(jIndex, tIndex)">删除</el-button>
                      </div>
                    </div>
                    <div v-if="showTaskAdvanced" class="task-adv-row">
                      <div class="adv-field">
                        <span class="adv-label">准备时间（分钟）</span>
                        <BusinessTimeInput
                          v-model="row.setup_time"
                          :min="0"
                          :step="0.5"
                          size="small"
                          controls-position="right"
                          class="field-full"
                          @change="onTaskTimingChange(row, job)"
                        />
                      </div>
                      <div class="adv-field">
                        <span class="adv-label">AGV时间（分钟/批） <el-button v-if="row.agv_time_source==='manual'" link size="small" @click="row.agv_time_source='route';syncAgvRoutes()">按路线</el-button></span>
                        <BusinessTimeInput v-model="row.agv_time" :min="0" size="small" controls-position="right" class="field-full" @change="(value,old)=>onAgvChange(row,job,old)" />
                      </div>
                      <div class="adv-field">
                        <span class="adv-label">单件工时（分钟/件）</span>
                        <BusinessTimeInput
                          v-model="row.unit_time"
                          :min="0"
                          :step="0.5"
                          size="small"
                          controls-position="right"
                          class="field-full"
                          @change="onTaskTimingChange(row, job)"
                        />
                      </div>
                      <div class="adv-field">
                        <span class="adv-label">加工数量</span>
                        <el-input-number
                          v-model="row.quantity"
                          :disabled="orderLinked"
                          :min="1"
                          :step="1"
                          size="small"
                          controls-position="right"
                          class="field-full"
                          @change="onTaskTimingChange(row, job)"
                        />
                      </div>
                      <div class="adv-field">
                        <span class="adv-label">设备组（仅标注）</span>
                        <el-input v-model="row.machine_group" placeholder="如 CNC-A" size="small" />
                      </div>
                    </div>
                  </div>
                </div>
              </div>

              <div class="bom-block">
                <div class="section-bar">
                  <span class="section-title">物料清单 BOM</span>
                  <div class="section-actions">
                    <el-dropdown trigger="click" @command="(cmd) => applyBomTemplate(jIndex, cmd)">
                      <el-button size="small" type="primary" plain>套用模板</el-button>
                      <template #dropdown>
                        <el-dropdown-menu>
                          <el-dropdown-item v-for="t in bomTemplates" :key="t.id" :command="t.id">
                            {{ t.name }}
                          </el-dropdown-item>
                        </el-dropdown-menu>
                      </template>
                    </el-dropdown>
                    <el-button size="small" plain @click="addBomLine(jIndex)">+ 添加物料</el-button>
                  </div>
                </div>
                <div v-if="!(job.bom || []).length" class="bom-empty">未配置 BOM，可在右侧「批量BOM」或此处添加</div>
                <div v-else class="data-table bom-list">
                  <div class="data-row data-row-head bom-row-cols">
                    <span class="cell-bom-mat">物料名称</span>
                    <span class="cell-bom-qty">用量（件耗/分钟耗）</span>
                    <span class="cell-bom-mode">消耗方式</span>
                    <span class="cell-bom-act">操作</span>
                  </div>
                  <div v-for="(brow, bIndex) in job.bom" :key="bIndex" class="data-row data-row-body bom-row-cols">
                    <div class="cell-bom-mat">
                      <el-select v-model="brow.material_id" filterable placeholder="选择物料" size="small">
                        <el-option
                          v-for="m in materialCatalog"
                          :key="m.id"
                          :label="`${m.name}（${m.id}）`"
                          :value="m.id"
                        />
                      </el-select>
                    </div>
                    <div class="cell-bom-qty">
                      <el-input-number :model-value="brow.consume_mode==='per_hour' ? brow.quantity_per_unit/60 : brow.quantity_per_unit" @update:model-value="v => brow.quantity_per_unit=brow.consume_mode==='per_hour' ? v*60 : v" :min="0" :step="0.1" size="small" controls-position="right" class="field-full" />
                    </div>
                    <div class="cell-bom-mode">
                      <el-select v-model="brow.consume_mode" size="small">
                        <el-option label="开工扣料" value="job_start" />
                        <el-option label="按加工时长扣料" value="per_hour" />
                      </el-select>
                    </div>
                    <div class="cell-bom-act">
                      <el-button type="danger" link size="small" @click="(job.bom || []).splice(bIndex, 1)">删除</el-button>
                    </div>
                  </div>
                </div>
              </div>
            </el-card>
          </el-space>
        </div>
      </el-card>
    </el-col>

    <el-col :lg="8" :md="24">
      <el-card shadow="never" class="side-card">
        <template #header>
          <div class="row">
            <div class="h">策略与运行</div>
          </div>
        </template>

        <div v-if="inputMode === 'custom'" class="ops-panel">
          <div class="ops-title">工单操作</div>

          <div class="ops-group">
            <div class="ops-label">物料 / BOM</div>
            <div class="ops-btns">
              <el-button size="small" type="warning" plain @click="checkMaterials">物料预检</el-button>
              <el-dropdown trigger="click" @command="applyBomTemplateToAll">
                <el-button size="small" type="primary" plain>批量BOM</el-button>
                <template #dropdown>
                  <el-dropdown-menu>
                    <el-dropdown-item v-for="t in bomTemplates" :key="t.id" :command="t.id">
                      {{ t.name }}
                    </el-dropdown-item>
                  </el-dropdown-menu>
                </template>
              </el-dropdown>
              <el-button v-if="store.materialCheck" size="small" type="warning" link @click="materialCheckDialogVisible = true">预检明细</el-button>
            </div>
          </div>

          <div class="ops-group">
            <div class="ops-label">工序编辑</div>
            <el-checkbox v-model="showTaskAdvanced" size="small">显示工艺参数（准备/AGV/单件/数量）</el-checkbox>
            <el-button v-if="showTaskAdvanced" size="small" @click="reloadAgvRoutes">同步AGV路线时间</el-button>
          </div>

          <div class="ops-group">
            <div class="ops-label">计划数据</div>
            <div class="ops-btns">
              <el-button size="small" @click="exportJSON">导出</el-button>
              <el-upload :show-file-list="false" accept=".json" :auto-upload="false" :on-change="handleFileUpload">
                <el-button size="small">导入</el-button>
              </el-upload>
            </div>
            <el-button size="small" type="success" style="width:100%;margin-top:6px" @click="savePlanToDb">保存计划与工单</el-button>
            <el-button
              size="small"
              type="warning"
              plain
              style="width:100%;margin-top:6px"
              :loading="pipelineRunning"
              :disabled="customJobs.length === 0"
              @click="runPipelineWithHitl"
            >
              排程并待确认落库
            </el-button>
            <div v-if="currentPlanId" class="ops-tip">计划 ID：{{ currentPlanId }}</div>
            <el-button
              size="small"
              type="primary"
              plain
              style="width:100%;margin-top:8px"
              :disabled="customJobs.length === 0"
              @click="openGlobalAssistant"
            >
              资源助手
            </el-button>
          </div>
        </div>

        <div class="solver-panel">
          <div class="solver-panel-head">
            <div class="h2">对比算法</div>
            <el-checkbox :model-value="isAllSelected" @change="toggleSelectAll">全选</el-checkbox>
          </div>
          <p class="solver-panel-hint">AI 策略与「开始排程计算」共用此处勾选（最多 12 个）</p>
          <div v-for="group in solverGroups" :key="group.title" class="solver-group">
            <div class="group-title">{{ group.title }}</div>
            <el-checkbox-group v-model="selectedSolvers" class="solver-list">
              <el-checkbox
                v-for="s in group.items"
                :key="s.id"
                :value="s.id"
                :label="s.id"
                class="solver-check"
              >
                <div class="solver-item">
                  <div class="solver-item-name">{{ s.name }}</div>
                  <div class="solver-item-meta">
                    <span class="solver-item-id">{{ s.id }}</span>
                    <el-tag v-if="s.supports_weights_in_search" size="small" type="success" effect="plain">多目标</el-tag>
                    <el-tag v-else-if="s.optimization_mode === 'rule_construct'" size="small" type="info" effect="plain">规则</el-tag>
                  </div>
                </div>
              </el-checkbox>
            </el-checkbox-group>
          </div>
        </div>

        <PlanningWorkbench
          :disabled="planningJobsDisabled"
          :jobs="buildPlanningJobs()"
          :machines="buildPlanningMachines()"
          :job-ids="planningJobIds"
          :selected-solvers="selectedSolvers"
          :solver-groups="solverGroups"
          @schedule-ready="onPlanningScheduleReady"
        />

        <div style="margin-top:16px">
          <el-checkbox v-model="useAsyncRun" style="margin-bottom: 8px">异步计算（大规模算例推荐，避免页面超时）</el-checkbox>
          <el-checkbox v-model="enforceMaterial" style="margin-bottom: 8px">启用物料约束（按优先级推迟缺料工单开工）</el-checkbox>
          <el-button type="primary" :loading="store.computing" :disabled="runDisabled" style="width:100%" @click="run">开始排程计算</el-button>
          <div v-if="store.computing && runProgress" class="run-progress" role="status">{{runProgress}}</div>
        </div>
      </el-card>
    </el-col>
  </el-row>

  <MaterialCheckDialog v-model="materialCheckDialogVisible" :report="store.materialCheck" />

  <PersistConfirmDialog
    v-model="persistDialogVisible"
    :confirm-token="persistPending.confirmToken"
    :preview="persistPending.preview"
    :expires-at="persistPending.expiresAt"
    :summary-zh="persistPending.summaryZh"
    @confirmed="onPersistConfirmed"
  />

</template>

<script setup>
import OrderFlowBar from '../components/OrderFlowBar.vue'
import { convertJobs, context } from '../utils/businessTime'
import { computed, onMounted, ref, watch } from 'vue'
import {routeAllowance,changeAgvAllowance} from '../utils/agvTiming'
import { useRouter } from 'vue-router'
import { ElMessage, ElMessageBox } from 'element-plus'
import { api } from '../api/client'
import { useResultsStore } from '../stores/useResultsStore'
import MaterialCheckDialog from '../components/MaterialCheckDialog.vue'
import PersistConfirmDialog from '../components/PersistConfirmDialog.vue'
import PlanningWorkbench from '../components/planning/PlanningWorkbench.vue'
import { runPipelineAgent } from '../api/client'
import { useWorkContextStore } from '../stores/useWorkContextStore'
import { useAssistantStore } from '../stores/useAssistantStore'
import { usePlanBinding } from '../composables/usePlanBinding'
import { productionPath } from '../utils/productionRoutes'
import {
  clearApsLoadScheduleKeys,
  consumeApsLoadSchedule,
  hydrateResultsStoreFromPlan,
  isValidScheduleResults,
  persistScheduleToPlan,
  stashScheduleResultsForReports,
} from '../utils/planScheduleSync'

const router = useRouter()
const store = useResultsStore()
const workContext = useWorkContextStore()
const assistantStore = useAssistantStore()
const {
  planOptions,
  planList,
  plansLoading,
  selectedPlanId,
  fetchPlans,
} = usePlanBinding()

const savingPlan = ref(false)
const planPoolBanner = computed(() => {
  const name = planName.value?.trim() || '未命名计划'
  const n = customJobs.value.length
  return `正在编辑计划「${name}」${currentPlanId.value ? '' : ''} · ${n} 个工单`
})

const inputMode = ref('file')
const benchmarks = ref([])
const selectedBenchmark = ref('ft06.txt')

const planName = ref('')
const currentPlanId = ref('')
const orderLinked = ref(false)
const customJobs = ref([
  {
    name: '工单A',
    priority: 10,
    due_date: null,
    quantity: null,
    bom: [
      { material_id: 'MAT_STEEL', quantity_per_unit: 2, consume_mode: 'job_start' },
      { material_id: 'MAT_SCREW', quantity_per_unit: 6, consume_mode: 'job_start' },
    ],
    tasks: [
      { name: 'Cut', machine_id: 0, machine_options_text: '0', machine_group: 'CUT', duration: 6, setup_time: null, unit_time: null, quantity: null },
      { name: 'Drill', machine_id: 1, machine_options_text: '1,2', machine_group: 'DRILL', duration: 4, setup_time: null, unit_time: null, quantity: null },
    ],
  },
])

const useAsyncRun = ref(true)
const runProgress=ref('')
const enforceMaterial = ref(true)
const materialCatalog = ref([])
const materialCheckDialogVisible = ref(false)
const persistDialogVisible = ref(false)
const pipelineRunning = ref(false)
const persistPending = ref({
  confirmToken: '',
  expiresAt: '',
  preview: null,
  summaryZh: '',
})
const showTaskAdvanced = ref(false)

const DEFAULT_WEIGHTS = {
  makespan: 1.0,
  weighted_tardiness_total: 0.5,
  energy_cost: 0.05,
  machine_busy_cv: 10.0,
}

const planningJobsDisabled = computed(() => {
  if (inputMode.value === 'custom') return customJobs.value.length === 0
  return true
})

const planningJobIds = computed(() =>
  buildPlanningJobs().map((j) => String(j.job_id || j.name || '')).filter(Boolean),
)

const bomTemplates = [
  {
    id: 'machining',
    name: '机加工 · 钢材+螺栓',
    lines: [
      { material_id: 'MAT_STEEL', quantity_per_unit: 2.5, consume_mode: 'job_start' },
      { material_id: 'MAT_SCREW', quantity_per_unit: 4, consume_mode: 'job_start' },
    ],
  },
  {
    id: 'sheet_metal',
    name: '钣金 · 铝材',
    lines: [{ material_id: 'MAT_ALUM', quantity_per_unit: 1.5, consume_mode: 'job_start' }],
  },
  {
    id: 'injection',
    name: '注塑 · 塑料',
    lines: [{ material_id: 'MAT_PLASTIC', quantity_per_unit: 0.6, consume_mode: 'job_start' }],
  },
  {
    id: 'continuous',
    name: '连续加工 · 按时长耗钢',
    lines: [{ material_id: 'MAT_STEEL', quantity_per_unit: 3, consume_mode: 'per_hour' }],
  },
  {
    id: 'mixed',
    name: '综合装配 · 四种主料',
    lines: [
      { material_id: 'MAT_STEEL', quantity_per_unit: 1, consume_mode: 'job_start' },
      { material_id: 'MAT_ALUM', quantity_per_unit: 0.5, consume_mode: 'job_start' },
      { material_id: 'MAT_PLASTIC', quantity_per_unit: 0.3, consume_mode: 'job_start' },
      { material_id: 'MAT_SCREW', quantity_per_unit: 8, consume_mode: 'job_start' },
    ],
  },
]

const solverGroups = ref([])
const catalogLoading = ref(false)

const selectedSolvers = ref(['spt', 'ts', 'ga', 'sa'])
const allSolverIds = computed(() =>
  solverGroups.value.flatMap((g) => g.items.map((x) => x.id)),
)

const isAllSelected = computed(() =>
  allSolverIds.value.length > 0 && selectedSolvers.value.length === allSolverIds.value.length,
)
const runDisabled = computed(() => {
  if (selectedSolvers.value.length === 0) return true
  if (inputMode.value === 'file' && !selectedBenchmark.value) return true
  if (inputMode.value === 'custom' && customJobs.value.length === 0) return true
  return false
})

function toggleSelectAll(checked) { selectedSolvers.value = checked ? [...allSolverIds.value] : [] }

function buildSolverGroupsFromCatalog(solvers, families) {
  const familyOrder = ['rule', 'metaheuristic', 'rl']
  const byFamily = {}
  for (const s of solvers || []) {
    if (!byFamily[s.family]) byFamily[s.family] = []
    byFamily[s.family].push({
      id: s.id,
      name: s.name_zh || s.name_en,
      supports_weights_in_search: s.supports_weights_in_search,
      optimization_mode: s.optimization_mode,
    })
  }
  return familyOrder
    .filter((f) => byFamily[f]?.length)
    .map((f) => ({ title: families?.[f] || f, items: byFamily[f] }))
}
function addJob() {
  customJobs.value.push({
    name: `工单${customJobs.value.length + 1}`,
    priority: 10,
    due_date: null,
    quantity: null,
    bom: [],
    tasks: [{ name: 'Op-1', machine_id: 0, machine_options_text: '0', machine_group: '', duration: 5, setup_time: null, unit_time: null, quantity: null }],
  })
}

function addBomLine(jobIdx) {
  const job = customJobs.value[jobIdx]
  if (!job.bom) job.bom = []
  const defaultMat = materialCatalog.value[0]?.id || 'MAT_STEEL'
  job.bom.push({ material_id: defaultMat, quantity_per_unit: 1, consume_mode: 'job_start' })
}

function resolveMaterialId(id) {
  const cat = materialCatalog.value
  if (!cat.length) return id
  if (cat.some((m) => m.id === id)) return id
  return cat[0].id
}

function cloneBomLines(template) {
  return (template.lines || []).map((line) => ({
    material_id: resolveMaterialId(line.material_id),
    quantity_per_unit: Number(line.quantity_per_unit ?? 1),
    consume_mode: line.consume_mode || 'job_start',
  }))
}

function applyBomTemplate(jobIdx, templateId) {
  const tpl = bomTemplates.find((t) => t.id === templateId)
  if (!tpl) return
  const job = customJobs.value[jobIdx]
  if (!job) return
  job.bom = cloneBomLines(tpl)
  ElMessage.success(`已为「${job.name}」套用：${tpl.name}`)
}

function applyBomTemplateToAll(templateId) {
  if (inputMode.value !== 'custom' || !customJobs.value.length) {
    return ElMessage.warning('请使用自定义工单模式并至少添加一条工单')
  }
  const tpl = bomTemplates.find((t) => t.id === templateId)
  if (!tpl) return
  customJobs.value.forEach((job) => {
    job.bom = cloneBomLines(tpl)
  })
  ElMessage.success(`已为 ${customJobs.value.length} 个工单套用：${tpl.name}`)
}

async function fetchMaterialCatalog() {
  try {
    const { data } = await api.get('/api/materials/list')
    materialCatalog.value = Array.isArray(data) ? data : []
  } catch (e) {
    console.warn('materials list', e)
  }
}

async function checkMaterials() {
  if (inputMode.value !== 'custom' || !customJobs.value.length) {
    return ElMessage.warning('请使用自定义工单模式并至少添加一条工单')
  }
  try {
    const { data } = await api.post('/api/materials/check_jobs', {
      jobs: customJobs.value.map((j) => mapJobPayload(j)),
    })
    if (data?.error) throw new Error(data.error)
    const report = data.report || {}
    store.setMaterialCheck(report)
    materialCheckDialogVisible.value = true
    if (report.feasible) {
      ElMessage.success('物料预检通过：当前库存可覆盖 BOM 总需求')
    } else {
      const bad = (report.summary || []).filter((x) => !x.feasible).map((x) => x.material_name).join('、')
      ElMessage.warning(`物料不足：${bad || '请查看预检明细'}`)
    }
  } catch (e) {
    ElMessage.error(`物料预检失败: ${e}`)
  }
}
function removeJob(idx) { customJobs.value.splice(idx, 1) }

function taskEffectiveQty(row, job) {
  if (row.quantity != null && row.quantity !== '') return Number(row.quantity)
  if (job?.quantity != null && job.quantity !== '') return Number(job.quantity)
  return null
}

function canAutoDuration(row, job) {
  const qty = taskEffectiveQty(row, job)
  return (
    row.setup_time != null && row.setup_time !== ''
    && row.unit_time != null && row.unit_time !== ''
    && qty != null && qty > 0
  )
}

function calcTaskDuration(row, job) {
  if (!canAutoDuration(row, job)) return null
  const qty = taskEffectiveQty(row, job)
  return Number((Number(row.setup_time) + Number(row.unit_time) * qty + Number(row.agv_time||0)).toFixed(8))
}

function syncTaskDuration(row, job) {
  if(row.duration_input_mode==='manual')return
  const d = calcTaskDuration(row, job)
  if (d != null) row.duration = d
}

function onTaskTimingChange(row, job) {
  row.duration_input_mode=canAutoDuration(row,job)?'parameters':'manual'
  syncTaskDuration(row, job)
}

const agvRoutes=ref([])
function onAgvChange(row,job,old){row.agv_time_source='manual';row.duration_input_mode=canAutoDuration(row,job)?'parameters':'manual';changeAgvAllowance(row,job,old)}
function syncAgvRoutes(){for(const job of customJobs.value)for(let i=1;i<job.tasks.length;i++){const row=job.tasks[i];if(row.agv_time_source==='manual')continue;const value=routeAllowance(job.tasks[i-1],row,agvRoutes.value);if(value==null)continue;const old=row.agv_time||0;if(Math.abs(old-value)<1e-10)continue;row.agv_time=value;row.agv_time_source='route';changeAgvAllowance(row,job,old)}}
async function reloadAgvRoutes(){try{agvRoutes.value=(await api.get('/api/resources/config')).data.agv_travel_times||[];syncAgvRoutes();ElMessage.success('已同步可匹配的路线时间；替代设备按最长路线预留，手工时间保留')}catch(e){ElMessage.error(e.message)}}

function syncJobTaskDurations(job) {
  for (const t of job.tasks || []) onTaskTimingChange(t, job)
}

function addTask(jobIdx) {
  const j = customJobs.value[jobIdx]
  j.tasks.push({ name: `Op-${j.tasks.length + 1}`, machine_id: 0, machine_options_text: '0', machine_group: '', duration: 5, setup_time: null, unit_time: null, quantity: null })
}

function mapTaskPayload(t, job) {
  const machineOptions = t.machine_options_text ? parseMachineOptions(t.machine_options_text,t.machine_id) : Array.isArray(t.machine_options) && t.machine_options.length
    ? t.machine_options.map((x) => Number(x)).filter((n) => Number.isInteger(n) && n >= 0)
    : parseMachineOptions(t.machine_options_text, t.machine_id)
  const payload = {
    name: t.name,
    duration: Number(t.duration || 1),
    duration_input_mode:t.duration_input_mode || 'manual',
    machine_id: Number.isInteger(t.machine_id) ? t.machine_id : (machineOptions[0] ?? 0),
    machine_options: machineOptions.length ? machineOptions : parseMachineOptions(t.machine_options_text, t.machine_id),
    machine_group: t.machine_group || null,
    agv_time: Number(t.agv_time||0),
    agv_time_source: t.agv_time_source || 'route',
  }
  const qty = t.quantity ?? job?.quantity
  if (qty != null && qty !== '') payload.quantity = Number(qty)
  if (t.setup_time != null && t.setup_time !== '') payload.setup_time = Number(t.setup_time)
  if (t.unit_time != null && t.unit_time !== '') payload.unit_time = Number(t.unit_time)
  return payload
}

function buildPlanningJobs() {
  if (inputMode.value === 'custom') {
    return customJobs.value.map((j) => {
      const payload = mapJobPayload(j)
      payload.job_id = j.job_id || j.name
      return payload
    })
  }
  return []
}

function buildPlanningMachines() {
  const ids = new Set()
  for (const job of customJobs.value) {
    for (const t of job.tasks || []) {
      if (Number.isInteger(t.machine_id) && t.machine_id >= 0) ids.add(String(t.machine_id))
      for (const mid of parseMachineOptions(t.machine_options_text, t.machine_id)) {
        ids.add(String(mid))
      }
    }
  }
  return [...ids].map((id) => ({ machine_id: id, id }))
}

function mapJobPayload(j) {
  const job = {
    name: j.name,
    work_order_id:j.work_order_id,
    priority: j.priority || 10,
    due_date: j.due_date ?? null,
    tasks: (j.tasks || []).map((t) => mapTaskPayload(t, j)),
  }
  if (j.job_id != null) job.job_id = j.job_id
  if (j.quantity != null && j.quantity !== '') job.quantity = Number(j.quantity)
  if (j.material_arrival != null && j.material_arrival !== '') job.material_arrival = Number(j.material_arrival)
  if (Array.isArray(j.bom) && j.bom.length) {
    job.bom = j.bom.map((b) => ({
      material_id: b.material_id,
      quantity_per_unit: Number(b.quantity_per_unit ?? 1),
      consume_mode: b.consume_mode || 'job_start',
    }))
  }
  return job
}

function removeTask(jobIdx, taskIdx) { customJobs.value[jobIdx].tasks.splice(taskIdx, 1) }
function togglePriority(idx) { customJobs.value[idx].priority = customJobs.value[idx].priority > 10 ? 10 : 100 }

function parseMachineOptions(text, fallbackMachineId) {
  const nums = String(text || '')
    .split(',')
    .map((x) => x.trim())
    .filter(Boolean)
    .map(Number)
    .filter((n) => Number.isInteger(n) && n >= 0)
  if (!nums.length && Number.isInteger(fallbackMachineId) && fallbackMachineId >= 0) return [fallbackMachineId]
  return [...new Set(nums)]
}

function normalizeJobs(rawJobs) {
  return (rawJobs || []).map((job) => ({
    ...job,
    job_id: job.job_id || job.name,
    priority: Number(job.priority || 10),
    due_date: job.due_date === null || job.due_date === undefined || job.due_date === ''
      ? null
      : Number(job.due_date),
    quantity: job.quantity ?? null,
    bom: (job.bom || []).map((b) => ({
      material_id: b.material_id,
      quantity_per_unit: Number(b.quantity_per_unit ?? 1),
      consume_mode: b.consume_mode || 'job_start',
    })),
    tasks: (job.tasks || []).map((t, idx) => {
      const machineOptions = Array.isArray(t.machine_options) ? t.machine_options : null
      const machineId = Number.isInteger(t.machine_id) ? t.machine_id : (Array.isArray(machineOptions) && machineOptions.length ? Number(machineOptions[0]) : 0)
      const optionsText = machineOptions && machineOptions.length ? machineOptions.join(',') : String(machineId)
      const task = {
        name: t.name || `Op-${idx + 1}`,
        machine_id: machineId,
        machine_options: machineOptions || [machineId],
        machine_options_text: optionsText,
        machine_group: t.machine_group || '',
        duration: Number(t.duration || 1),
        duration_input_mode:t.duration_input_mode || 'manual',
        setup_time: t.setup_time ?? null,
      agv_time: Number(t.agv_time || 0),
      agv_time_source: t.agv_time_source || (t.agv_time ? 'manual' : 'route'),
        unit_time: t.unit_time ?? null,
        quantity: t.quantity ?? null,
      }
      return task
    }),
  }))
}

function loadTemplate() {
  // 完整演示池：交期/数量/换型/可选机台/多工艺/全物料 BOM，可直接跑 AI 协同排产
  if (!planName.value?.trim()) {
    planName.value = '演示计划-机加装配混线'
  }
  customJobs.value = normalizeJobs([
    {
      name: '急单-钢架焊接',
      priority: 100,
      due_date: 36,
      quantity: 2,
      bom: [
        { material_id: 'MAT_STEEL', quantity_per_unit: 2.5, consume_mode: 'job_start' },
        { material_id: 'MAT_SCREW', quantity_per_unit: 8, consume_mode: 'job_start' },
      ],
      tasks: [
        { name: '下料', machine_id: 0, machine_options: [0, 4], machine_group: 'CUT', duration: 6, setup_time: 1 },
        { name: '焊接', machine_id: 2, machine_options: [2], machine_group: 'WELD', duration: 8, setup_time: 2 },
        { name: '装配', machine_id: 3, machine_options: [3], machine_group: 'ASM', duration: 4 },
      ],
    },
    {
      name: '普通-铝壳铣削',
      priority: 10,
      due_date: 48,
      quantity: 4,
      bom: [
        { material_id: 'MAT_ALUM', quantity_per_unit: 1.5, consume_mode: 'job_start' },
        { material_id: 'MAT_SCREW', quantity_per_unit: 4, consume_mode: 'job_start' },
      ],
      tasks: [
        { name: '铣削', machine_id: 1, machine_options: [1, 5], machine_group: 'MILL', duration: 7, setup_time: 1 },
        { name: '钻孔', machine_id: 1, machine_options: [1, 2], machine_group: 'DRILL', duration: 3 },
        { name: '装配', machine_id: 3, machine_options: [3], machine_group: 'ASM', duration: 3 },
      ],
    },
    {
      name: '急单-注塑罩壳',
      priority: 80,
      due_date: 30,
      quantity: 6,
      bom: [
        { material_id: 'MAT_PLASTIC', quantity_per_unit: 0.8, consume_mode: 'job_start' },
        { material_id: 'MAT_SCREW', quantity_per_unit: 2, consume_mode: 'job_start' },
      ],
      tasks: [
        { name: '注塑备料', machine_id: 0, machine_options: [0], machine_group: 'CUT', duration: 3 },
        { name: '精铣', machine_id: 1, machine_options: [1, 5], machine_group: 'MILL', duration: 5, setup_time: 1 },
        { name: '装配', machine_id: 3, machine_options: [3], machine_group: 'ASM', duration: 2 },
      ],
    },
    {
      name: '普通-连续耗钢件',
      priority: 10,
      due_date: 60,
      quantity: 1,
      bom: [
        { material_id: 'MAT_STEEL', quantity_per_unit: 3, consume_mode: 'per_hour' },
        { material_id: 'MAT_SCREW', quantity_per_unit: 6, consume_mode: 'job_start' },
      ],
      tasks: [
        { name: '粗加工', machine_id: 0, machine_options: [0, 4], machine_group: 'CUT', duration: 10, setup_time: 2 },
        { name: '精加工', machine_id: 1, machine_options: [1, 5], machine_group: 'MILL', duration: 8 },
        { name: '焊接加固', machine_id: 2, machine_options: [2], machine_group: 'WELD', duration: 5 },
      ],
    },
    {
      name: '综合装配-混料整机',
      priority: 40,
      due_date: 54,
      quantity: 3,
      bom: [
        { material_id: 'MAT_STEEL', quantity_per_unit: 1, consume_mode: 'job_start' },
        { material_id: 'MAT_ALUM', quantity_per_unit: 0.5, consume_mode: 'job_start' },
        { material_id: 'MAT_PLASTIC', quantity_per_unit: 0.3, consume_mode: 'job_start' },
        { material_id: 'MAT_SCREW', quantity_per_unit: 12, consume_mode: 'job_start' },
      ],
      tasks: [
        { name: '下料', machine_id: 0, machine_options: [0, 4], machine_group: 'CUT', duration: 4, setup_time: 1 },
        { name: '机加', machine_id: 1, machine_options: [1, 5], machine_group: 'MILL', duration: 6 },
        { name: '焊接', machine_id: 2, machine_options: [2], machine_group: 'WELD', duration: 4 },
        { name: '总装', machine_id: 3, machine_options: [3], machine_group: 'ASM', duration: 7, setup_time: 1 },
      ],
    },
  ])
  ElMessage.success('已加载 5 张演示工单（含交期/数量/换型/BOM）')
}

function exportJSON() {
  const clean = customJobs.value.map((j) => mapJobPayload(j))
  const exportDocument = { schema_version: 2, time_unit:'minutes', origin_at:new Date(store.currentPlanOriginAt*1000).toISOString(), jobs:convertJobs(clean) }
  const blob = new Blob([JSON.stringify(exportDocument, null, 2)], { type: 'application/json' })
  const url = URL.createObjectURL(blob)
  const a = document.createElement('a')
  a.href = url
  a.download = 'custom_jobs.json'
  a.click()
  URL.revokeObjectURL(url)
}

function handleFileUpload(file) {
  const f = file.raw
  if (!f) return
  const reader = new FileReader()
  reader.onload = (e) => {
    try {
      const parsed = JSON.parse(String(e.target?.result || '[]'))
      const jobs = Array.isArray(parsed) ? parsed : parsed.jobs
      if (!Array.isArray(jobs)) throw new Error('格式错误：缺少工单列表')
      const unit = Array.isArray(parsed) ? 'hours' : parsed.time_unit
      if (!['hours','minutes','seconds'].includes(unit)) throw new Error('导入文件须声明时间单位')
      customJobs.value = normalizeJobs(convertJobs(jobs,unit,'hours'))
      if (parsed.origin_at) store.setTimeContext({ origin_at:parsed.origin_at, time_unit:'hours' })
      ElMessage.success('导入成功')
    } catch (err) {
      ElMessage.error(`导入失败: ${err}`)
    }
  }
  reader.readAsText(f, 'utf-8')
}

async function associateOrderFlow(context){
  clearApsLoadScheduleKeys();localStorage.removeItem('aps_load_id')
  currentPlanId.value='';selectedPlanId.value='';store.setResults({})
  await loadOrderFlow(context)
}
async function loadOrderFlow(context){
  if(!context?.production_plan_ids?.length)return
  // Explicit selections/imports take precedence over asynchronous default loading.
  if(currentPlanId.value || localStorage.getItem('aps_load_id'))return
  await fetchPlans()
  if(currentPlanId.value || localStorage.getItem('aps_load_id'))return
  const {data}=await api.get('/api/db/get/'+context.production_plan_ids[0])
  if(currentPlanId.value || localStorage.getItem('aps_load_id'))return
  applyPlanFromOrder(data)
}
function applyPlanFromOrder(order) {
  if (!order) return
  orderLinked.value=!!order.shared_program_id
  inputMode.value = 'custom'
  currentPlanId.value = order.id || ''
  planName.value = order.plan_name || ''
  selectedPlanId.value = order.id || ''
  const jobs = order.jobs || []
  customJobs.value = jobs.length ? normalizeJobs(jobs) : []
  syncWorkContextToStore()
  store.setResults({})
  store.setTimeContext(order)
  store.currentPlanInput=customJobs.value
  hydrateResultsStoreFromPlan(order, store)
}

async function saveScheduleSnapshotToPlan(results, extras = {}) {
  if (!currentPlanId.value || !results || !Object.keys(results).length) return
  try {
    await persistScheduleToPlan(currentPlanId.value, results, extras)
  } catch (e) {
    console.warn('save schedule to plan', e)
    throw new Error(e.response?.data?.detail || '排程结果未保存，后续计划未变更')
  }
}

/** AI/模板/参数排产完成后，同步多算法结果到报表/物料/能耗等页 */
async function onPlanningScheduleReady(payload) {
  const results = payload?.schedule_results
  if (!isValidScheduleResults(results)) return

  store.setResults(results)
  store.setImpactReport(null)
  store.currentPlanInput = customJobs.value
  store.currentPlanName = planName.value
  store.currentPlanId = currentPlanId.value

  const interp = payload?.interpretation
  if (interp?.strategy_id || interp?.strategy_name) {
    store.setSchedulingStrategy(interp.strategy_id || '', interp.strategy_name || '')
  } else {
    store.setSchedulingStrategy('planning_package', '协同排产')
  }

  stashScheduleResultsForReports({
    schedule_results: results,
    plan_id: currentPlanId.value,
    plan_name: planName.value,
    jobs: customJobs.value,
    interpretation: interp || {
      strategy_id: 'planning_package',
      strategy_name: '协同排产',
    },
  })

  if (currentPlanId.value && inputMode.value === 'custom') {
    await saveScheduleSnapshotToPlan(results, {
      interpretation: interp || undefined,
    })
  }

  const n = Object.keys(results).length
  ElMessage.success(`已同步 ${n} 个算法方案到分析报表 / 物料 / 能耗等资源页`)
}

function syncWorkContextToStore() {
  workContext.setFromPlan({
    planId: currentPlanId.value,
    planName: planName.value || '当前计划',
    jobs: customJobs.value.map((j) => mapJobPayload(j)),
    source: 'aps',
  })
}

function onApsPlanSelect(id) {
  if (!id) {
    orderLinked.value=false
    currentPlanId.value = ''
    planName.value = ''
    customJobs.value = []
    workContext.clear()
    return
  }
  const row = planList.value.find((o) => o.id === id)
  if (row) applyPlanFromOrder(row)
}

async function refreshPlanList() {
  await fetchPlans()
  if (currentPlanId.value) selectedPlanId.value = currentPlanId.value
  ElMessage.success('计划列表已刷新')
}

async function onPlanNameBlur() {
  const name = planName.value?.trim()
  if (!currentPlanId.value || !name) return
  if (name === planList.value.find((o) => o.id === currentPlanId.value)?.plan_name) return
  try {
    await api.put(`/api/db/update/${currentPlanId.value}`, { plan_name: name })
    await fetchPlans()
    syncWorkContextToStore()
    ElMessage.success('计划名称已更新')
  } catch (e) {
    ElMessage.error(`更名失败：${e?.response?.data?.detail || e.message || e}`)
  }
}

function openGlobalAssistant() {
  syncWorkContextToStore()
  assistantStore.open()
}

async function savePlanToDb() {
  const name = (planName.value || '').trim() || `计划-${new Date().toLocaleString('zh-CN',{timeZone:'Asia/Shanghai',hour12:false})}`
  planName.value = name
  const jobs = customJobs.value.map((j) => mapJobPayload(j))
  savingPlan.value = true
  try {
    if (currentPlanId.value) {
      const { data } = await api.put(`/api/db/update/${currentPlanId.value}`, {
        plan_name: name,
        jobs,
        time_unit: 'hours',
        time_origin_at: new Date(store.currentPlanOriginAt*1000).toISOString(),
      })
      if (data?.status !== 'success') throw new Error(data?.message || '更新失败')
      selectedPlanId.value = currentPlanId.value
    } else {
      const { data } = await api.post('/api/db/save', {
        plan_name: name,
        jobs,
        time_unit: 'hours',
        time_origin_at: new Date(store.currentPlanOriginAt*1000).toISOString(),
        status: 'pending',
      })
      if (data?.status !== 'success' && !data?.id) throw new Error(data?.message || '保存失败')
      currentPlanId.value = data.id
      selectedPlanId.value = data.id
    }
    await fetchPlans()
    syncWorkContextToStore()
    ElMessage.success('计划已保存')
    return currentPlanId.value
  } catch (e) {
    ElMessage.error(`保存失败：${e?.response?.data?.detail || e.message || e}`)
    return null
  } finally {
    savingPlan.value = false
  }
}

/** @deprecated 兼容旧调用 */
async function saveToDB() {
  return savePlanToDb()
}

function openPersistDialog(pendingAction, summaryZh) {
  persistPending.value = {
    confirmToken: pendingAction?.confirm_token || '',
    expiresAt: pendingAction?.expires_at || '',
    preview: pendingAction?.preview || null,
    summaryZh: summaryZh || '',
  }
  persistDialogVisible.value = true
}

function onPersistConfirmed() {
  persistPending.value = { confirmToken: '', expiresAt: '', preview: null, summaryZh: '' }
  if (store.results && Object.keys(store.results).length) {
    router.push(productionPath('reports'))
  }
}

async function runPipelineWithHitl() {
  if (inputMode.value !== 'custom') {
    return ElMessage.warning('请切换到「自定义/数据库」模式')
  }
  if (customJobs.value.length === 0) {
    return ElMessage.warning('请先添加工单')
  }
  if (selectedSolvers.value.length === 0) {
    return ElMessage.warning('请至少选择一个算法')
  }

  pipelineRunning.value = true
  store.computing = true
  try {
    let planId = currentPlanId.value
    if (!planId) {
      ElMessage.info('尚未保存计划，将先写入数据库…')
      planId = await saveToDB()
      if (!planId) return
    }

    const { data } = await runPipelineAgent({
      plan_id: planId,
      custom_data: customJobs.value.map((j) => mapJobPayload(j)),
      params: {
        solvers: selectedSolvers.value,
      },
    })

    if (data?.status === 'pending_confirm' && data?.pending_action?.confirm_token) {
      if (data.artifacts?.schedule_results) {
        store.setResults(data.artifacts.schedule_results)
        store.setImpactReport(null)
        await saveScheduleSnapshotToPlan(data.artifacts.schedule_results, {
          delivery_assessment: data.artifacts?.delivery_assessment,
        })
      }
      openPersistDialog(data.pending_action, data.summary_zh)
      ElMessage.success('排程完成，请确认是否落库')
      return
    }

    if (data?.status === 'success') {
      ElMessage.success(data.summary_zh || '流水线执行成功')
      if (data.artifacts?.schedule_results) {
        store.setResults(data.artifacts.schedule_results)
        await saveScheduleSnapshotToPlan(data.artifacts.schedule_results, {
          delivery_assessment: data.artifacts?.delivery_assessment,
        })
      }
      router.push(productionPath('reports'))
      return
    }

    ElMessage.error(data?.error || data?.summary_zh || '流水线执行失败')
  } catch (e) {
    const detail = e?.response?.data?.detail
    ElMessage.error(`流水线失败: ${detail || e?.message || e}`)
  } finally {
    pipelineRunning.value = false
    store.computing = false
  }
}

async function fetchBenchmarks() {
  try {
    const { data } = await api.get('/api/benchmarks')
    benchmarks.value = data.files || []
    if (!selectedBenchmark.value && benchmarks.value.length) selectedBenchmark.value = benchmarks.value[0]
  } catch (e) {
    ElMessage.error(`加载算例失败: ${e}`)
  }
}

async function pollAsyncRun(taskId) {
  const deadline=performance.now()+30*60*1000
  for (let i = 0; performance.now()<deadline; i += 1) {
    if (i > 0) await new Promise((r) => setTimeout(r, 1000))
    let statusData
    try {
      const res = await api.get(`/api/run/status/${taskId}`)
      statusData = res.data
    } catch (e) {
      if (e?.response?.status === 404) {
        throw new Error('异步任务不存在或后端未重启，请关闭「异步计算」后重试，或重启后端服务')
      }
      throw e
    }
    if (statusData?.status === 'failed') throw new Error(statusData.error || '异步排程失败')
    const completed=statusData?.completed_solvers || 0,total=statusData?.total_solvers || selectedSolvers.value.length
    runProgress.value=statusData?.current_solver ? `正在计算：${statusData.current_solver} · 已完成 ${completed}/${total}` : statusData?.status==='pending' ? '等待计算…' : `已完成 ${completed}/${total}，正在整理结果…`
    if (statusData?.status === 'completed') {
      const { data: resultData } = await api.get(`/api/run/result/${taskId}`)
      if (resultData?.error) throw new Error(resultData.error)
      return resultData
    }
  }
  throw new Error('等待已超过30分钟，后台任务可能仍在计算，请勿重复提交')
}

async function postRun(payload) {
  const { data } = await api.post('/api/run', payload)
  if (data?.error) throw new Error(data.error)
  return data
}

async function postRunMaybeAsync(payload) {
  if (!useAsyncRun.value) {
    return postRun(payload)
  }
  try {
    const { data: accepted } = await api.post('/api/run/async', payload)
    if (accepted?.error) throw new Error(accepted.error)
    if (!accepted?.task_id) throw new Error('未返回 task_id')
    ElMessage.info('已提交异步任务，正在计算…')
    return pollAsyncRun(accepted.task_id)
  } catch (e) {
    const status = e?.response?.status
    if (status === 404 || status === 405) {
      ElMessage.warning('当前后端不支持异步排程，已自动改为同步计算（请重启 tests/main.py 以启用异步 API）')
      return postRun(payload)
    }
    throw e
  }
}

async function run() {
  store.computing = true
  runProgress.value='正在提交计算…'
  try {
    const payload = {
      solvers: selectedSolvers.value,
      weights: { ...DEFAULT_WEIGHTS },
      time_origin_at: new Date(store.currentPlanOriginAt*1000).toISOString(),
    }
    store.setSchedulingStrategy('', '')
    if (inputMode.value === 'file') {
      payload.benchmark_file = selectedBenchmark.value
    } else {
      payload.custom_data = customJobs.value.map((j) => mapJobPayload(j))
      payload.enforce_material = enforceMaterial.value
    }

    store.lastPayload = payload
    store.currentPlanInput = customJobs.value
    store.currentPlanName = planName.value
    store.currentPlanId = currentPlanId.value

    let resultPayload = await postRunMaybeAsync(payload)
    if (resultPayload?.error) throw new Error(resultPayload.error)
    store.setResults(resultPayload.data)
    store.setImpactReport(null)
    store.setMaterialCheck(resultPayload.material_check || null)
    if (resultPayload.material_check) {
      materialCheckDialogVisible.value = !resultPayload.material_check.feasible
    }
    if (resultPayload.material_check && !resultPayload.material_check.feasible) {
      ElMessage.warning('排程完成，但物料静态预检显示库存不足，请在报表/物料页查看缺料')
    }

    if (currentPlanId.value && inputMode.value === 'custom') {
      await saveScheduleSnapshotToPlan(resultPayload.data, {
        interpretation: resultPayload.interpretation || undefined,
        jobs: customJobs.value.map(j=>mapJobPayload(j)),
      })
    }
    router.push(productionPath('reports'))
  } catch (e) {
    const status = e?.response?.status
    const detail = e?.response?.data?.detail
    const hint = status === 404
      ? '（接口不存在，请确认已用最新代码启动 tests/main.py 并 Ctrl+F5 刷新页面）'
      : ''
    ElMessage.error(`计算失败: ${detail || e?.message || e}${hint}`)
  } finally {
    store.computing = false
    runProgress.value=''
  }
}

async function fetchSolverCatalog() {
  catalogLoading.value = true
  try {
    const { data } = await api.get('/api/solvers/catalog')
    solverGroups.value = buildSolverGroupsFromCatalog(data.solvers, data.families)
    const ids = allSolverIds.value
    if (ids.length) {
      selectedSolvers.value = selectedSolvers.value.filter((id) => ids.includes(id))
      if (selectedSolvers.value.length === 0) {
        const preferred = ['spt', 'ts', 'ga', 'sa'].filter((id) => ids.includes(id))
        selectedSolvers.value = preferred.length ? preferred : ids.slice(0, 4)
      }
    }
  } catch (e) {
    console.warn('solver catalog', e)
    ElMessage.warning('算法目录加载失败，将使用默认选项')
    solverGroups.value = [
      { title: '规则启发式', items: [{ id: 'spt', name: 'SPT' }, { id: 'ts', name: 'Tabu Search' }] },
    ]
  } finally {
    catalogLoading.value = false
  }
}

function hydratePlanFromStorage() {
  try {
    const raw = localStorage.getItem('aps_load_data')
    const planId = localStorage.getItem('aps_load_id') || ''
    const pName = localStorage.getItem('aps_load_plan_name') || ''
    const forceCustom = localStorage.getItem('aps_load_force_custom') === '1'
    let jobs = []
    if (raw != null && raw !== '') {
      const parsed = JSON.parse(raw)
      if (Array.isArray(parsed)) jobs = parsed
    }
    if (forceCustom || planId || pName || jobs.length) {
      inputMode.value = 'custom'
      currentPlanId.value = planId
      planName.value = pName || planName.value
      selectedPlanId.value = planId
      customJobs.value = jobs.length ? normalizeJobs(jobs) : []
      syncWorkContextToStore()
      consumeApsLoadSchedule(store)
    }
    localStorage.removeItem('aps_load_data')
    localStorage.removeItem('aps_load_id')
    localStorage.removeItem('aps_load_plan_name')
    localStorage.removeItem('aps_load_force_custom')
    clearApsLoadScheduleKeys()
  } catch {
    // ignore invalid local storage payload
  }
}

watch(()=>customJobs.value.map(j=>(j.tasks||[]).map(t=>[t.machine_id,t.machine_options_text,t.agv_time_source].join(':')).join('|')).join(';'),syncAgvRoutes)

watch(
  () => workContext.planId,
  (id) => {
    if (!id || id === currentPlanId.value) return
    const row = planList.value.find((o) => o.id === id) || {
      id,
      plan_name: workContext.planName,
      jobs: workContext.customJobs || [],
    }
    applyPlanFromOrder(row)
  }
)

onMounted(async () => {
  try{agvRoutes.value=(await api.get('/api/resources/config')).data.agv_travel_times||[]}catch{}
  fetchBenchmarks()
  fetchSolverCatalog()
  fetchMaterialCatalog()
  await fetchPlans()
  hydratePlanFromStorage()
  if (!currentPlanId.value && workContext.planId) {
    const row = planList.value.find((o) => o.id === workContext.planId) || {
      id: workContext.planId,
      plan_name: workContext.planName,
      jobs: workContext.customJobs || [],
    }
    applyPlanFromOrder(row)
  }
  if (currentPlanId.value && inputMode.value === 'custom') {
    inputMode.value = 'custom'
  }
  syncAgvRoutes()
})
</script>

<style scoped>
.run-progress { margin-top:10px;color:#606266;font-size:12px;line-height:1.6 }
.row { display:flex; align-items:center; gap: 12px; }
.h { font-weight: 700; }
.spacer { flex: 1; }
.plan-bar {
  display: flex;
  flex-wrap: wrap;
  align-items: center;
  gap: 8px;
  margin-top: 10px;
  padding-top: 10px;
  border-top: 1px solid #ebeef5;
}
.plan-bar-label { font-size: 12px; color: #606266; font-weight: 600; white-space: nowrap; }
.plan-bar-select { width: min(280px, 100%); }
.plan-bar-name { width: min(200px, 100%); }
.plan-pool-banner { margin-bottom: 10px; }
.plan-empty-hint { margin: 16px 0; }
.toolbar { margin-bottom: 10px; display: flex; gap: 8px; align-items: center; flex-wrap: wrap; }
.toolbar-lite { margin-bottom: 8px; }
.job-card :deep(.el-card__header) { padding: 10px 14px; }
.job-card :deep(.el-card__body) { padding: 10px 14px; overflow: hidden; }
.side-card :deep(.el-card__body) { overflow: hidden; }
.ops-panel {
  padding: 10px 12px;
  margin-bottom: 12px;
  border: 1px solid #ebeef5;
  border-radius: 8px;
  background: #fdfefe;
}
.ops-title { font-size: 13px; font-weight: 700; color: #303133; margin-bottom: 10px; }
.ops-group { margin-bottom: 10px; }
.ops-group:last-child { margin-bottom: 0; }
.ops-label { font-size: 11px; color: #909399; margin-bottom: 4px; font-weight: 600; }
.ops-btns { display: flex; flex-wrap: wrap; gap: 6px; align-items: center; }
.ops-tip { font-size: 11px; color: #909399; margin-top: 4px; line-height: 1.3; }
.job-card :deep(.el-card__header) { padding: 12px 16px; background: #fafbfc; border-bottom: 1px solid #ebeef5; }
.job-card :deep(.el-card__body) { padding: 14px 16px; }
.job-card { border: 1px solid #e4e7ed; margin-bottom: 4px; }
.job-head-grid {
  display: grid;
  grid-template-columns: minmax(160px, 2fr) minmax(180px, 1.4fr) 110px 100px auto;
  gap: 12px 16px;
  align-items: end;
}
.job-field { min-width: 0; }
.job-field-act { display: flex; align-items: flex-end; justify-content: flex-end; }
.field-label {
  display: block;
  font-size: 12px;
  color: #909399;
  margin-bottom: 4px;
  line-height: 1.2;
}
.field-inline { display: flex; align-items: center; gap: 8px; flex-wrap: wrap; min-height: 24px; }
.field-full { width: 100% !important; }
.section-bar {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 8px;
  margin-bottom: 10px;
}
.section-title { font-size: 14px; font-weight: 700; color: #303133; }
.section-actions { display: flex; gap: 8px; flex-wrap: wrap; }
.data-table {
  width: 100%;
  border: 1px solid #dcdfe6;
  border-radius: 6px;
  overflow: hidden;
  background: #fff;
}
.data-row {
  display: grid;
  align-items: center;
  column-gap: 12px;
  padding: 8px 12px;
  min-width: 0;
}
.data-row-head {
  background: #f5f7fa;
  font-size: 13px;
  color: #606266;
  font-weight: 600;
  border-bottom: 1px solid #dcdfe6;
  min-height: 38px;
}
.data-row-body {
  border-bottom: 1px solid #f0f2f5;
}
.data-row-body:last-child { border-bottom: none; }
.task-item:nth-child(even) .data-row-body { background: #fcfcfd; }
.task-item:last-child .data-row-body { border-bottom: none; }
.task-row-cols {
  grid-template-columns: minmax(0, 1.6fr) 88px minmax(0, 1fr) 108px 72px;
}
.bom-row-cols {
  grid-template-columns: minmax(0, 2fr) 108px 128px 72px;
}
.cell-name, .cell-mach, .cell-alt, .cell-dur, .cell-act,
.cell-bom-mat, .cell-bom-qty, .cell-bom-mode, .cell-bom-act {
  min-width: 0;
}
.cell-act, .cell-bom-act { text-align: center; }
.cell-name :deep(.el-input),
.cell-alt :deep(.el-input),
.cell-bom-mat :deep(.el-select) { width: 100%; }
.duration-inline {
  display: flex;
  flex-direction: column;
  align-items: stretch;
  gap: 4px;
}
.task-adv-row {
  display: grid;
  grid-template-columns: repeat(4, minmax(0, 1fr));
  gap: 12px;
  padding: 10px 12px 12px;
  background: #f8f9fb;
  border-top: 1px dashed #e4e7ed;
  border-bottom: 1px solid #f0f2f5;
}
.adv-field { min-width: 0; display: flex; flex-direction: column; gap: 4px; }
.adv-label { font-size: 12px; color: #909399; }
.bom-block { margin-top: 16px; }
.bom-empty {
  font-size: 13px;
  color: #909399;
  padding: 12px 14px;
  background: #f5f7fa;
  border-radius: 6px;
  border: 1px dashed #dcdfe6;
}
.task-block { margin-bottom: 4px; }
.due-label { font-size: 11px; color: #909399; }
.group-title { font-size: 12px; color: #909399; margin-bottom: 8px; font-weight: 700; }
.solver-panel {
  margin: 12px 0 16px;
  padding: 12px;
  border: 1px solid #ebeef5;
  border-radius: 8px;
  background: #fafbfc;
}
.solver-panel-head {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 8px;
  margin-bottom: 4px;
}
.solver-panel-hint {
  margin: 0 0 10px;
  font-size: 12px;
  color: #909399;
  line-height: 1.4;
}
.solver-group + .solver-group {
  margin-top: 12px;
}
.solver-list {
  display: grid;
  grid-template-columns: repeat(2, minmax(0, 1fr));
  gap: 8px;
  width: 100%;
}
.solver-list :deep(.solver-check) {
  margin: 0;
  height: auto;
  width: 100%;
  padding: 8px 10px;
  border: 1px solid #e4e7ed;
  border-radius: 6px;
  background: #fff;
  align-items: flex-start;
  white-space: normal;
}
.solver-list :deep(.solver-check .el-checkbox__label) {
  width: 100%;
  padding-left: 8px;
  line-height: 1.3;
  white-space: normal;
}
.solver-list :deep(.solver-check.is-checked) {
  border-color: var(--el-color-primary-light-5);
  background: var(--el-color-primary-light-9);
}
.solver-item {
  display: flex;
  flex-direction: column;
  gap: 4px;
  min-width: 0;
}
.solver-item-name {
  font-size: 13px;
  font-weight: 600;
  color: #303133;
  overflow: hidden;
  text-overflow: ellipsis;
}
.solver-item-meta {
  display: flex;
  flex-wrap: wrap;
  align-items: center;
  gap: 4px;
}
.solver-item-id {
  font-size: 11px;
  color: #909399;
  font-family: ui-monospace, SFMono-Regular, Menlo, Consolas, monospace;
}
@media (max-width: 1280px) {
  .job-head-grid {
    grid-template-columns: 1fr 1fr;
  }
  .job-field-act {
    grid-column: 1 / -1;
    justify-content: flex-start;
  }
  .task-row-cols {
    grid-template-columns: minmax(0, 1.2fr) 76px minmax(0, 0.9fr) 96px 68px;
  }
  .bom-row-cols {
    grid-template-columns: minmax(0, 1.5fr) 96px 120px 68px;
  }
  .solver-list {
    grid-template-columns: 1fr;
  }
}
</style>

