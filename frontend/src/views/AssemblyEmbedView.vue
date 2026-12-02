<template>
  <div class="embed-wrap">
    <OrderFlowBar ref="orderBar" v-show="showOrderBar" stage="assembly" :allow-assembly-config="tab==='materials'" @updated="loadOrderAssembly" />
    <div v-if="showRecordBar" class="record-bar">
      <span>已加载：{{record.name}}</span>
      <el-button v-if="route.query.record" size="small" @click="clearRecord">返回当前结果</el-button>
      <el-button size="small" @click="router.push('/home/assembly/database')">数据中心</el-button>
    </div>
    <AssemblyStatistics v-if="tab==='charts'" :record="record" />
    <AssemblyIncoming v-else-if="currentOrderContext && tab==='materials' && !route.query.record" :program-id="currentOrderContext._id" :revision="currentOrderContext.revision" @saved="refreshAfterSupply" />
    <iframe v-else
      ref="frameRef"
      :key="generation"
      class="embed-frame"
      :src="iframeSrc"
      title="组装资源管控"
      @load="syncTab"
    />
  </div>
</template>

<script setup>
import OrderFlowBar from '../components/OrderFlowBar.vue'
import AssemblyIncoming from '../components/AssemblyIncoming.vue'
import AssemblyStatistics from '../components/AssemblyStatistics.vue'
import { computed, ref, watch, onMounted, onUnmounted } from 'vue'
import { useRoute, useRouter } from 'vue-router'
import {api} from '../api/client'
import {ElMessage} from 'element-plus'
import { assemblyHeaderSubtitle } from '../stores/assemblyHeader'

const route = useRoute(), router=useRouter()
const frameRef = ref(null), record = ref(null), generation=ref(0)
const currentOrderRecord=ref(null),currentOrderContext=ref(null)
const orderBar=ref(null)
async function refreshAfterSupply(){await orderBar.value?.refresh()}
const experimentMode=ref(false)
let revision=0

const validTabs = ['dashboard', 'materials', 'charts']
const tab = computed(() => {
  const value = String(route.params.tab || 'dashboard')
  return validTabs.includes(value) ? value : 'dashboard'
})

const showOrderBar = computed(() => tab.value==='materials' && !route.query.record && !experimentMode.value)
const showRecordBar = computed(() => !!record.value && tab.value !== 'dashboard' && tab.value !== 'materials')
watch(
  [tab, record],
  () => {
    assemblyHeaderSubtitle.value =
      tab.value === 'materials' && record.value?.name ? `已加载：${record.value.name}` : ''
  },
  { immediate: true },
)

async function loadRecord(key) {
  const turn=++revision
  if(!key){if(experimentMode.value)return;record.value=currentOrderRecord.value;if(record.value)syncTab();else generation.value++;return}
  experimentMode.value=false
  try{const {data}=await api.get(`/api/operations-tools/data-center/assembly/${encodeURIComponent(key)}`);if(turn!==revision)return;record.value=data;syncTab()}
  catch(e){if(turn===revision)ElMessage.error(String(e.response?.data?.detail||'历史结果加载失败'))}
}
async function loadOrderAssembly(context){
  if(context)currentOrderContext.value=context.workflow_mode==='manual_stages' && context._id?context:null
  if(context && (!context.enabled || context.status!=='ready')) return
  try{
    const {data}=await api.get('/api/order-flow/stages/assembly')
    if(record.value && !data.record)generation.value++
    currentOrderRecord.value=data.record
    if(!route.query.record&&!experimentMode.value){record.value=data.record;syncTab()}
  }catch(e){ElMessage.error(e.response?.data?.detail||'订单组装计划读取失败')}
}
function clearRecord(){const query={...route.query};delete query.record;router.replace({path:route.path,query})}
watch(()=>[route.query.record,route.params.tab],([key,nextTab],previous)=>{
  if(!key&&previous?.[0]&&nextTab!==previous[1]){
    router.replace({path:route.path,query:{...route.query,record:previous[0]}})
    return
  }
  if(!previous||key!==previous[0])loadRecord(key)
},{immediate:true})

const iframeSrc = '/masa-qmix/?embed=1'

function syncTab() {
  const target = frameRef.value?.contentWindow
  target?.postMessage({type:'masa-order-context',bound:!!currentOrderContext.value},window.location.origin)
  if (record.value) target?.postMessage({type:'masa-qmix-history', record:JSON.parse(JSON.stringify(record.value))}, window.location.origin)
  target?.postMessage({ type: 'masa-qmix-tab', tab: tab.value }, window.location.origin)
}

watch(tab, () => {syncTab();if(tab.value==='materials'&&currentOrderContext.value)loadOrderAssembly()})
function onFrameMessage(event){
  if(event.origin!==window.location.origin||event.source!==frameRef.value?.contentWindow)return
  if(event.data?.type==='masa-qmix-experiment-start'){
    experimentMode.value=true;record.value=null;revision++
    const query={...route.query};delete query.record
    router.replace({path:route.path,query})
  }
  if(event.data?.type==='masa-qmix-selected-plan'&&typeof event.data.id==='string')router.replace({path:route.path,query:{...route.query,record:event.data.id}})
  if(event.data?.type==='masa-qmix-open-data-center')router.push('/home/assembly/database')
  if(event.data?.type==='masa-qmix-open-saved-dashboard'&&typeof event.data.id==='string')router.push({path:'/home/assembly/dashboard',query:{record:event.data.id}})
}
onMounted(()=>{
  window.addEventListener('message',onFrameMessage)
  if (!route.query.record) loadOrderAssembly()
})
onUnmounted(()=>{
  window.removeEventListener('message',onFrameMessage)
  assemblyHeaderSubtitle.value = ''
})
</script>

<style scoped>
.record-bar{display:flex;align-items:center;gap:10px;padding:8px 14px;background:white;border-bottom:1px solid #e6ebf1;font-size:13px}.record-bar span{margin-right:auto}
.embed-wrap {
  height: calc(100vh - 55px);
  display:flex;flex-direction:column;
  background: #f0f2f5;
}
.embed-frame {
  width: 100%;
  flex:1;
  min-height:0;
  border: none;
  display: block;
  background: #f0f2f5;
}
</style>
