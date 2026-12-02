<template>
  <div class="page">
    <OrderFlowBar stage="supply" />
    <el-card shadow="never" class="head-card">
      <div class="head-row">
        <div class="sub">维护组装所需外协/外购件主数据与供给库存（保存至 MongoDB 外协件表）</div>
        <div class="actions">
          <el-button :loading="loading" @click="loadAll">刷新</el-button>
          <el-button type="primary" :loading="saving" @click="saveAll">保存</el-button>
        </div>
      </div>
      <el-row :gutter="12" class="stats">
        <el-col :span="8">
          <div class="stat">
            <div class="stat-val">{{ summary.total_parts || materials.length || 0 }}</div>
            <div class="stat-lbl">外协件种类</div>
          </div>
        </el-col>
        <el-col :span="8">
          <div class="stat">
            <div class="stat-val">{{ summary.total_suppliers || 0 }}</div>
            <div class="stat-lbl">涉及供应商</div>
          </div>
        </el-col>
        <el-col :span="8">
          <div class="stat warn">
            <div class="stat-val">{{ summary.shortage_alerts || 0 }}</div>
            <div class="stat-lbl">缺料预警</div>
          </div>
        </el-col>
      </el-row>
    </el-card>

    <el-card shadow="never">
      <template #header>
        <div class="head-row">
          <div class="card-h">外协件管控</div>
          <el-button type="primary" size="small" @click="addPart">增加</el-button>
        </div>
      </template>
      <el-table :data="materials" size="small" stripe border>
        <el-table-column label="标识" min-width="120">
          <template #default="{ row }">
            <el-input v-model.trim="row.id" size="small" maxlength="64" placeholder="如 compressor" />
          </template>
        </el-table-column>
        <el-table-column label="名称" min-width="120">
          <template #default="{ row }">
            <el-input v-model.trim="row.name" size="small" maxlength="80" />
          </template>
        </el-table-column>
        <el-table-column label="类型" width="100">
          <template #default="{ row }">
            <el-select v-model="row.category" size="small" style="width: 100%">
              <el-option label="外购" value="外购" />
              <el-option label="外协" value="外协" />
            </el-select>
          </template>
        </el-table-column>
        <el-table-column label="供应商" min-width="130">
          <template #default="{ row }">
            <el-input v-model.trim="row.supplier" size="small" maxlength="80" />
          </template>
        </el-table-column>
        <el-table-column label="目标工位" min-width="120">
          <template #default="{ row }">
            <el-input v-model.trim="row.workstation" size="small" maxlength="80" />
          </template>
        </el-table-column>
        <el-table-column label="安全库存" width="120">
          <template #default="{ row }">
            <el-input-number v-model="row.safety_stock" :min="0" :max="99999" size="small" controls-position="right" />
          </template>
        </el-table-column>
        <el-table-column label="供给可用库存" width="130">
          <template #default="{ row }">
            <el-input-number v-model="row.on_hand" :min="0" :max="99999" size="small" controls-position="right" />
          </template>
        </el-table-column>
        <el-table-column label="操作" width="80" fixed="right">
          <template #default="{ $index }">
            <el-button link type="danger" @click="removePart($index)">删除</el-button>
          </template>
        </el-table-column>
      </el-table>
    </el-card>
  </div>
</template>

<script setup>
import OrderFlowBar from '../components/OrderFlowBar.vue'
import { onMounted, ref } from 'vue'
import { ElMessage } from 'element-plus'
import { api } from '../api/client'

const loading = ref(false)
const saving = ref(false)
const materials = ref([])
const summary = ref({})

let keySeq = 0
function newKey() {
  keySeq += 1
  return `new-${Date.now()}-${keySeq}`
}

function blankPart() {
  return {
    _key: newKey(),
    id: '',
    name: '',
    category: '外协',
    supplier: '',
    workstation: '',
    safety_stock: 20,
    on_hand: 0,
  }
}

async function loadAll() {
  loading.value = true
  try {
    const { data } = await api.get('/api/integrations/purchased-supply/state')
    materials.value = (data.materials || []).map((m) => ({ ...m, _key: m.id || newKey() }))
    summary.value = data.summary || {}
  } catch {
    ElMessage.error('加载外协件失败')
  } finally {
    loading.value = false
  }
}

async function saveAll() {
  saving.value = true
  try {
    const parts = materials.value.map((m) => ({
      id: String(m.id || '').trim(),
      name: String(m.name || '').trim(),
      category: m.category || '外协',
      supplier: String(m.supplier || '').trim(),
      workstation: String(m.workstation || '').trim(),
      safety_stock: Number(m.safety_stock) || 0,
      on_hand: Number(m.on_hand) || 0,
    }))
    if (parts.some((p) => !p.id)) {
      ElMessage.warning('请填写全部外协件标识')
      return
    }
    const ids = parts.map((p) => p.id)
    if (new Set(ids).size !== ids.length) {
      ElMessage.warning('外协件标识不能重复')
      return
    }
    const { data } = await api.put('/api/integrations/purchased-supply/state', { parts })
    materials.value = (data.materials || []).map((m) => ({ ...m, _key: m.id || newKey() }))
    summary.value = data.summary || {}
    ElMessage.success('已保存到外协件表')
  } catch (e) {
    const detail = e?.response?.data?.detail
    ElMessage.error(typeof detail === 'string' ? detail : '保存失败')
  } finally {
    saving.value = false
  }
}

function addPart() {
  materials.value.push(blankPart())
}

function removePart(index) {
  materials.value.splice(index, 1)
}

onMounted(loadAll)
</script>

<style scoped>
.page {
  display: flex;
  flex-direction: column;
  gap: 16px;
}

.head-card :deep(.el-card__body) {
  padding: 16px 20px;
}

.head-row {
  display: flex;
  align-items: flex-start;
  justify-content: space-between;
  gap: 12px;
  flex-wrap: wrap;
}

.sub {
  margin-top: 0;
  font-size: 13px;
  color: #64748b;
}

.actions {
  display: flex;
  gap: 8px;
  flex-wrap: wrap;
}

.stats {
  margin-top: 16px;
}

.stat {
  background: #f8fafc;
  border: 1px solid #e2e8f0;
  border-radius: 8px;
  padding: 12px;
  text-align: center;
}

.stat.warn {
  background: #fff7ed;
  border-color: #fed7aa;
}

.stat-val {
  font-size: 22px;
  font-weight: 700;
  color: #0f172a;
}

.stat-lbl {
  font-size: 12px;
  color: #64748b;
  margin-top: 4px;
}

.card-h {
  font-weight: 700;
}
</style>
