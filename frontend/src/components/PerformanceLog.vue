<template>
  <el-button text @click="open">性能日志</el-button>
  <el-drawer v-model="visible" title="性能日志" size="min(1000px,96vw)">
    <div class="controls">
      <el-select v-model="action" clearable placeholder="全部功能" style="width:200px" @change="load">
        <el-option v-for="(name,key) in actions" :key="key" :label="name" :value="key" />
      </el-select>
      <el-button :loading="loading" @click="load">刷新</el-button>
      <el-button :disabled="!items.length" @click="download">导出日志</el-button>
      <span class="muted">秒 · 最近300条 · 实测数据</span>
    </div>
    <el-alert v-if="error" :title="error" type="error" :closable="false" />
    <el-table :data="items" size="small" stripe empty-text="暂无记录，操作对应功能后刷新" height="calc(100vh - 190px)">
      <el-table-column label="时间" width="155"><template #default="{row}">{{new Date(row.timestamp).toLocaleString('zh-CN',{timeZone:'Asia/Shanghai',hour12:false})}}</template></el-table-column>
      <el-table-column prop="label" label="功能" min-width="130" />
      <el-table-column label="范围" width="110"><template #default="{row}">{{scopes[row.scope] || row.scope}}</template></el-table-column>
      <el-table-column label="耗时（秒）" width="105" align="right"><template #default="{row}">{{Number(row.duration_sec).toFixed(4)}}</template></el-table-column>
      <el-table-column label="状态" width="75"><template #default="{row}"><el-tag size="small" :type="row.status==='ok'?'success':row.status==='cancelled'?'warning':'danger'">{{row.status==='ok'?'成功':row.status==='cancelled'?'取消':'失败'}}</el-tag></template></el-table-column>
      <el-table-column label="规模 / 结果" min-width="230" show-overflow-tooltip><template #default="{row}">{{details(row)}}</template></el-table-column>
    </el-table>
  </el-drawer>
</template>
<script setup>
import { ref } from 'vue'
import { api } from '../api/client'
const visible=ref(false),loading=ref(false),items=ref([]),actions=ref({}),action=ref(''),error=ref('')
const scopes={compute:'后台计算',http:'接口全响应',browser:'页面端到端'}
const names={solver:'算法',jobs:'工单',operations:'工序',orders:'订单',units:'台数',rows:'总数',matched:'命中',score:'综合目标',benchmark_score:'基准评分',improvement_pct:'改善%',baseline_objective:'基线目标',makespan:'完工跨度',seed:'种子',iterations:'迭代',population:'种群',stop_reason:'停止原因',runs:'实验次数',documents:'文档数',event_type:'事件',tab:'报表',parameter_profile:'参数组',model:'模型',max_seconds:'限时秒',fitness_evaluations:'评价次数',phase:'阶段'}
Object.assign(names,{device:'计算设备',cpu_threads:'CPU线程',training_episodes:'实际训练轮数'})
function details(row){return Object.entries(row.metadata||{}).map(([k,v])=>`${names[k]||k}=${typeof v==='number'?Number(v.toFixed(4)):v}`).join('；')}
async function load(){loading.value=true;error.value='';try{const {data}=await api.get('/api/performance/recent',{params:{limit:300,action:action.value||undefined}});items.value=data.items;actions.value=data.actions}catch{error.value='性能日志读取失败，请重试'}finally{loading.value=false}}
function open(){visible.value=true;void load()}
function download(){const url=URL.createObjectURL(new Blob([JSON.stringify(items.value,null,2)],{type:'application/json;charset=utf-8'}));const a=document.createElement('a');a.href=url;a.download='performance-log.json';a.click();URL.revokeObjectURL(url)}
</script>
<style scoped>.controls{display:flex;gap:10px;align-items:center;flex-wrap:wrap;margin-bottom:14px}.muted{font-size:12px;color:#909399}</style>
