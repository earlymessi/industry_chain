<template>
  <el-card shadow="never" class="incoming">
    <template #header><div class="heading"><b>来料组成</b><span>{{value?.units||0}}台成品</span><el-button size="small" @click="load">重新加载</el-button><el-button type="primary" size="small" :loading="saving" @click="save">保存来料</el-button></div></template>
    <el-alert v-if="error" type="error" :title="error" :closable="false" />
    <div class="columns" v-loading="loading">
      <section v-for="kind in ['make','buy']" :key="kind"><h4>{{kind==='make'?'自制件':'外协件'}}</h4>
        <el-table :data="(value?.parts||[]).filter(p=>p.kind===kind)" size="small" max-height="460">
          <el-table-column prop="name" label="部件" min-width="125"><template #default="{row}"><span>{{row.name}}</span><div class="muted">{{row.product}}</div></template></el-table-column>
          <el-table-column label="需求" width="90"><template #default="{row}">{{row.quantity}}{{row.uom}}</template></el-table-column>
          <el-table-column label="计划可供" width="120"><template #default="{row}"><el-input-number v-model="row.available_quantity" :min="0" :precision="row.discrete?0:3" :controls="false" style="width:95px" /></template></el-table-column>
          <el-table-column label="供给来源" min-width="145"><template #default="{row}"><span v-if="kind==='make'">{{row.site}}</span><el-select v-else v-model="row.site_id"><el-option v-for="site in value.suppliers" :key="site.id" :value="site.id" :label="site.name" /></el-select></template></el-table-column>
          <el-table-column label="预计到货" min-width="180"><template #default="{row}"><span v-if="kind==='make'">{{row.arrival_at?$dateTime(row.arrival_at):'等待生产排程'}}</span><input v-else type="datetime-local" :value="localDate(row.arrival_at)" @change="setArrival(row,$event.target.value)" /></template></el-table-column>
          <el-table-column label="缺口" width="70"><template #default="{row}"><b :class="{danger:row.available_quantity<row.quantity}">{{Math.max(0,row.quantity-row.available_quantity)}}</b></template></el-table-column>
        </el-table>
      </section>
    </div>
  </el-card>
</template>
<script setup>
import {ref,onMounted,watch} from 'vue'
import {ElMessage} from 'element-plus'
import {api} from '../api/client'
const props=defineProps({programId:String,revision:Number}),emit=defineEmits(['saved'])
const value=ref(null),loading=ref(false),saving=ref(false),error=ref('');let turn=0
const setArrival=(row,value)=>{row.arrival_at=value?new Date(value+'+08:00').toISOString():null}
const localDate=s=>s?new Date(Date.parse(s)+8*3600000).toISOString().slice(0,16):''
async function load(){const id=++turn;loading.value=true;error.value='';try{const {data}=await api.get('/api/order-flow/assembly-materials');if(id===turn)value.value=data}catch(e){if(id===turn)error.value=e.response?.data?.detail||e.message}finally{if(id===turn)loading.value=false}}
async function save(){if(!value.value)return;saving.value=true;error.value='';try{const {data}=await api.put('/api/order-flow/assembly-materials',value.value);value.value=data;emit('saved');ElMessage.success('来料已保存，组装与配送需重新计算')}catch(e){error.value=e.response?.data?.detail||e.message}finally{saving.value=false}}
watch(()=>[props.programId,props.revision],load)
onMounted(load)
</script>
<style scoped>.incoming{margin:12px;overflow:auto}.heading{display:flex;gap:14px;align-items:center}.heading span{margin-right:auto;color:#8390a2;font-size:13px}.columns{display:grid;grid-template-columns:1fr 1fr;gap:18px}section{min-width:0}h4{margin:4px 0 12px}.muted{font-size:11px;color:#93a0b2}.danger{color:#f56c6c}input{width:100%;min-width:155px;border:1px solid #dcdfe6;border-radius:4px;padding:4px;font:inherit}@media(max-width:1100px){.columns{grid-template-columns:1fr}}</style>
