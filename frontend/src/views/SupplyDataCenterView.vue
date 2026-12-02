<template>
  <el-card shadow="never">
    <template #header>
      <div class="tools">
        <div v-if="boundName" class="bound-tag">已绑定：<b>{{boundName}}</b>
          <el-button size="small" link type="danger" :loading="binding" @click="unbind">解绑</el-button>
        </div>
        <el-input v-model="keyword" placeholder="搜索计划或订单" clearable style="width:240px" @keyup.enter="search" @clear="search" />
        <el-button @click="search">查询</el-button>
        <el-button :loading="loading" @click="refresh">刷新</el-button>
      </div>
    </template>
    <el-alert v-if="error" :title="error" type="error" :closable="false" />
    <el-table :data="records" v-loading="loading" stripe empty-text="暂无历史结果，订单计算完成后会自动保存">
      <el-table-column prop="name" label="计划名称" min-width="190">
        <template #default="{row}">
          <span>{{row.name}}</span>
          <el-tag v-if="row.id===boundId" size="small" type="success" style="margin-left:8px">已绑定</el-tag>
        </template>
      </el-table-column>
      <el-table-column label="订单" min-width="140"><template #default="{row}">{{row.order_ids.join('、')}}</template></el-table-column>
      <el-table-column prop="units" label="数量" width="70" />
      <el-table-column prop="solution_count" label="方案数" width="80" />
      <el-table-column label="默认方案成本" min-width="125"><template #default="{row}">¥{{Number(row.cost).toLocaleString('zh-CN',{maximumFractionDigits:2})}}</template></el-table-column>
      <el-table-column label="计划开始" min-width="165"><template #default="{row}">{{date(row.origin_at)}}</template></el-table-column>
      <el-table-column label="保存时间" min-width="165"><template #default="{row}">{{date(row.created_at)}}</template></el-table-column>
      <el-table-column label="操作" width="330" fixed="right">
        <template #default="{row}">
          <el-button size="small" @click="inspect(row)">查看</el-button>
          <el-button size="small" type="primary" @click="reuse(row)">加载结果</el-button>
          <el-button v-if="row.id!==boundId" size="small" :loading="binding===row.id" @click="bind(row)">绑定</el-button>
          <el-button v-else size="small" type="danger" plain :loading="binding==='unbind'" @click="unbind">解绑</el-button>
          <el-button size="small" type="danger" plain @click="remove(row)">删除</el-button>
        </template>
      </el-table-column>
    </el-table>
    <el-pagination v-if="total>pageSize" v-model:current-page="page" :page-size="pageSize" :total="total" layout="total, prev, pager, next" @current-change="refresh" />
  </el-card>
  <el-dialog v-model="opened" :title="detail?.name || '历史结果'" width="min(1200px,96vw)" top="5vh" destroy-on-close>
    <div class="detail-scroll"><SupplyHistoryResult v-if="detail" :record="detail" /></div>
    <template #footer>
      <el-button @click="opened=false">关闭</el-button>
      <el-button v-if="detail && detail.id!==boundId" :loading="binding===detail.id" @click="bind(detail)">绑定</el-button>
      <el-button v-if="detail && detail.id===boundId" type="danger" plain :loading="binding==='unbind'" @click="unbind">解绑</el-button>
      <el-button v-if="detail" type="primary" @click="reuse(detail)">加载结果</el-button>
    </template>
  </el-dialog>
</template>

<script setup>
import {onMounted,ref} from 'vue'
import {useRouter} from 'vue-router'
import {ElMessage} from 'element-plus'
import {api} from '../api/client'
import {dateTime} from '../utils/businessTime'
import SupplyHistoryResult from '../components/SupplyHistoryResult.vue'
import {deleteHistory} from '../utils/deleteHistory'
const router=useRouter(),records=ref([]),total=ref(0),keyword=ref(''),page=ref(1),pageSize=20
const loading=ref(false),error=ref(''),opened=ref(false),detail=ref(null)
const boundId=ref(''),boundName=ref(''),binding=ref(false)
const endpoint='/scheduletool/schedulePage/history'
const date=value=>dateTime(value,{full:true})
async function refreshBound(){
  try{
    const {data}=await api.get('/api/order-flow')
    boundId.value=data.bound_history_id||''
    boundName.value=data.bound_history_name||''
  }catch{boundId.value='';boundName.value=''}
}
async function refresh(){
  loading.value=true;error.value=''
  try{
    const {data}=await api.get(endpoint,{params:{page:page.value,page_size:pageSize,keyword:keyword.value}})
    records.value=data.records;total.value=data.total
    await refreshBound()
  }catch(e){error.value=String(e.response?.data?.message||e.message)}
  finally{loading.value=false}
}
function search(){page.value=1;refresh()}
async function remove(row){if(await deleteHistory('supply',row)){if(detail.value?.id===row.id)opened.value=false;page.value=1;await refresh()}}
async function inspect(row){error.value='';try{detail.value=(await api.get(`${endpoint}/${row.id}`)).data;opened.value=true}catch(e){error.value=String(e.response?.data?.message||e.message)}}
function reuse(row){router.push({path:'/home/supply-chain/dashboard',query:{record:row.id}})}
async function bind(row){
  binding.value=row.id
  try{
    const {data}=await api.post('/api/order-flow/bind',{history_id:row.id})
    boundId.value=data.bound_history_id||row.id
    boundName.value=data.bound_history_name||row.name
    ElMessage.success(`已绑定 ${boundName.value}`)
  }catch(e){ElMessage.error(e.response?.data?.detail||e.message||'绑定失败')}
  finally{binding.value=false}
}
async function unbind(){
  binding.value='unbind'
  try{
    await api.post('/api/order-flow/unbind')
    boundId.value='';boundName.value=''
    ElMessage.success('已解绑订单计划')
  }catch(e){ElMessage.error(e.response?.data?.detail||e.message||'解绑失败')}
  finally{binding.value=false}
}
onMounted(refresh)
</script>

<style scoped>
.tools{display:flex;justify-content:flex-end;align-items:center;gap:10px;flex-wrap:wrap}
.bound-tag{margin-right:auto;font-size:13px;color:#526982}
.bound-tag b{color:#335879}
.el-pagination{justify-content:flex-end;margin-top:18px}
.detail-scroll{max-height:calc(100vh - 240px);overflow:auto;min-height:160px}
</style>
