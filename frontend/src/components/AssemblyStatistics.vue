<template>
  <div class="statistics">
    <div v-if="record" class="heading"><b>{{record.name}}</b><el-select v-if="stats.episodeCount>1" v-model="episode" style="width:140px"><el-option v-for="n in stats.episodeCount" :key="n" :value="n" :label="`第${n}轮排程`" /></el-select></div>
    <el-empty v-if="!record" description="请先在物料管理计算并保存组装方案，或从数据中心加载历史方案" />
    <template v-else>
      <div class="metrics"><el-card v-for="m in metrics" :key="m.label" shadow="never"><span>{{m.label}}</span><b>{{m.value}}</b></el-card></div>
      <el-descriptions v-if="evaluation" :column="2" border class="evaluation"><el-descriptions-item v-if="Number.isFinite(evaluation.avg_reward)" label="QMIX平均奖励">{{fmt(evaluation.avg_reward)}}</el-descriptions-item><el-descriptions-item v-if="Number.isFinite(evaluation.win_rate)" label="评估成功率">{{fmt(evaluation.win_rate*100)}}%</el-descriptions-item></el-descriptions>
      <el-empty v-if="stats.span==null" description="该历史只有评估记录，没有工序排程，无法统计工位负荷" />
      <div v-else class="tables"><el-card shadow="never"><template #header>工位负荷</template><el-table :data="stats.stations" size="small"><el-table-column prop="name" label="工位" /><el-table-column prop="tasks" label="任务数" /><el-table-column label="工作量（分钟）"><template #default="{row}">{{fmt(row.minutes)}}</template></el-table-column><el-table-column label="计划跨度内占用"><template #default="{row}"><el-progress :percentage="Math.min(100,Number((row.load*100).toFixed(1)))" /></template></el-table-column></el-table></el-card>
      <el-card shadow="never"><template #header>工序工作量</template><el-table :data="stats.processes" size="small"><el-table-column prop="name" label="工序" /><el-table-column prop="tasks" label="任务数" /><el-table-column label="总工时（分钟）"><template #default="{row}">{{fmt(row.minutes)}}</template></el-table-column><el-table-column label="单任务平均（分钟）"><template #default="{row}">{{fmt(row.minutes/row.tasks)}}</template></el-table-column></el-table></el-card></div>
    </template>
  </div>
</template>
<script setup>
import {computed,ref,watch} from 'vue'
import {assemblyStatistics} from '../utils/assemblyStatistics'
const props=defineProps({record:Object}),episode=ref(1)
watch(()=>props.record?.id,()=>episode.value=1)
const stats=computed(()=>assemblyStatistics(props.record,episode.value)),fmt=v=>v==null?'—':Number(v.toFixed(2))
const evaluation=computed(()=>String(props.record?.algorithm||'').includes('QMIX')?props.record?.payload?.evaluation:null)
const metrics=computed(()=>[{label:'组装数量（台）',value:stats.value.units},{label:'计划跨度（分钟）',value:fmt(stats.value.span)},{label:'工序总工作量（分钟）',value:fmt(stats.value.total)},{label:'使用工位数',value:stats.value.stations.length||'—'}])
</script>
<style scoped>.statistics{padding:14px;overflow:auto}.heading{display:flex;align-items:center;gap:24px;margin-bottom:14px}.metrics{display:grid;grid-template-columns:repeat(4,1fr);gap:12px;margin-bottom:16px}.metrics span{font-size:13px;color:#8794a5;display:block}.metrics b{font-size:25px;display:block;margin-top:8px}.tables{display:grid;grid-template-columns:1fr 1fr;gap:14px}@media(max-width:1000px){.tables{grid-template-columns:1fr}.metrics{grid-template-columns:repeat(2,1fr)}}</style>
