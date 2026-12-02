<template>
  <el-dialog :model-value="modelValue" title="产品BOM" width="min(1180px,96vw)" top="5vh" @update:model-value="emit('update:modelValue',$event)" destroy-on-close>
    <div v-loading="loading">
      <el-alert v-if="error" :title="error" type="error" :closable="false" class="mb" />
      <template v-if="form">
        <div class="bom-head"><el-input v-model="form.code" placeholder="产品编码" /><el-input v-model="form.name" placeholder="产品名称" /><el-input v-model="form.spec" placeholder="产品规格" /><el-tag>{{form.active===false?'已停用':form.revision?'版本 '+form.revision:'初始推荐'}}</el-tag><el-button @click="addPart">新增部件</el-button></div>
        <el-table :data="form.lines" size="small" max-height="530" row-key="_key">
          <el-table-column type="expand"><template #default="{row}">
            <div class="raw" v-if="row.kind==='make'"><div class="raw-head">{{row.name||'自制部件'}} · 每件所需原材料 <el-button size="small" @click="row.raw_materials.push({code:'',name:'',uom:'kg',per_unit:'1'})">新增原材料</el-button></div>
              <el-table :data="row.raw_materials" size="small"><el-table-column label="编码"><template #default="{row:r}"><el-input v-model="r.code" /></template></el-table-column><el-table-column label="名称"><template #default="{row:r}"><el-input v-model="r.name" /></template></el-table-column><el-table-column label="单位" width="100"><template #default="{row:r}"><el-input v-model="r.uom" /></template></el-table-column><el-table-column label="单件用量"><template #default="{row:r}"><el-input v-model="r.per_unit" inputmode="decimal" /></template></el-table-column><el-table-column width="70"><template #default="{$index}"><el-button link type="danger" @click="row.raw_materials.splice($index,1)">删除</el-button></template></el-table-column></el-table>
            </div><span v-else>外购件直接供给组装，不在本系统加工原材料。</span>
          </template></el-table-column>
          <el-table-column label="部件编码" min-width="125"><template #default="{row}"><el-input v-model="row.code" /></template></el-table-column>
          <el-table-column label="名称" min-width="130"><template #default="{row}"><el-input v-model="row.name" /></template></el-table-column>
          <el-table-column label="单位" width="80"><template #default="{row}"><el-input v-model="row.uom" /></template></el-table-column>
          <el-table-column label="每台用量" width="100"><template #default="{row}"><el-input v-model="row.per_unit" inputmode="decimal" /></template></el-table-column>
          <el-table-column label="计量" width="85"><template #default="{row}"><el-select v-model="row.discrete"><el-option :value="true" label="整数件" /><el-option :value="false" label="连续量" /></el-select></template></el-table-column>
          <el-table-column label="来源" width="90"><template #default="{row}"><el-select v-model="row.kind" @change="()=>{if(row.kind==='buy')row.raw_materials=[]}"><el-option value="make" label="自制" /><el-option value="buy" label="外购" /></el-select></template></el-table-column>
          <el-table-column label="供给工厂/供应商" min-width="150"><template #default="{row}"><el-input v-model="row.site" /></template></el-table-column>
          <el-table-column label="组装消耗工序" min-width="130"><template #default="{row}"><el-select v-model="row.assembly_operation"><el-option v-for="(name,id) in processes" :key="id" :value="id" :label="name" /></el-select></template></el-table-column>
          <el-table-column width="65"><template #default="{$index}"><el-button link type="danger" @click="form.lines.splice($index,1)">删除</el-button></template></el-table-column>
        </el-table>
        <p class="hint">展开自制部件可维护原材料。保存后供新订单使用，已保存订单保留原版本；原材料库存不足需在生产物料管理补货。</p>
      </template>
    </div>
    <template #footer><el-button @click="emit('update:modelValue',false)">关闭</el-button><el-button v-if="form?.active && form?.lines?.length" type="danger" plain :loading="saving" @click="disable">停用BOM</el-button><el-button type="primary" :loading="saving" :disabled="!form" @click="save">{{form?.active===false?'恢复并保存':'保存新版本'}}</el-button></template>
  </el-dialog>
</template>
<script setup>
import {ref,watch} from 'vue'
import {ElMessage,ElMessageBox} from 'element-plus'
import {api} from '../api/client'
const props=defineProps({modelValue:Boolean,productId:String}),emit=defineEmits(['update:modelValue','saved'])
const form=ref(null),loading=ref(false),saving=ref(false),error=ref('')
const processes=['钣金成型','内胆吸塑','发泡填充','压缩机安装','管路焊接','电气元件装配','总装合箱','性能检测','包装入库']
let turn=0,seq=0
const endpoint=()=>'/api/order-flow/product-boms/'+encodeURIComponent(props.productId)
function hydrate(data){form.value={...data,lines:data.lines.map(row=>({...row,_key:++seq,raw_materials:row.raw_materials||[]}))}}
watch(()=>[props.modelValue,props.productId],async([open])=>{const id=++turn;if(!open)return;loading.value=true;error.value='';form.value=null;try{const {data}=await api.get(endpoint());if(id===turn)hydrate(data)}catch(e){if(id===turn)error.value=e.response?.data?.detail||e.message}finally{if(id===turn)loading.value=false}},{immediate:true})
function addPart(){form.value.lines.push({_key:++seq,code:'',name:'',uom:'件',per_unit:'1',discrete:true,kind:'buy',site:'',assembly_operation:8,raw_materials:[]})}
async function save(){saving.value=true;error.value='';try{const value={...form.value,lines:form.value.lines.map(({_key,...row})=>row)};const {data}=await api.put(endpoint(),value);hydrate(data);emit('saved',data);ElMessage.success('BOM新版本已保存')}catch(e){error.value=e.response?.data?.detail||e.message}finally{saving.value=false}}
async function disable(){try{await ElMessageBox.confirm('停用后新订单不能再采用此BOM，旧订单保留原快照。','停用BOM');saving.value=true;const {data}=await api.delete(endpoint(),{data:{revision:form.value.revision}});hydrate(data);emit('saved',data)}catch(e){if(e!=='cancel'&&e!=='close')error.value=e.response?.data?.detail||e.message}finally{saving.value=false}}
</script>
<style scoped>.bom-head{display:flex;gap:10px;align-items:center;margin-bottom:14px}.bom-head .el-input{flex:1}.raw{padding:12px 30px}.raw-head{display:flex;align-items:center;gap:20px;margin-bottom:10px}.hint{font-size:12px;color:#8390a2}.mb{margin-bottom:12px}</style>
