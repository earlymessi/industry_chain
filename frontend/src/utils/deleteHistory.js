import {ElMessage,ElMessageBox} from 'element-plus'
import {api} from '../api/client'

export async function deleteHistory(module,row){
  try{await ElMessageBox.confirm(`删除“${row.name||row.plan_name||'该记录'}”？删除后移出数据中心，已关联计划和运行快照保留。`,'删除记录',{type:'warning',confirmButtonText:'删除',cancelButtonText:'取消'})}
  catch{return false}
  try{await api.delete(`/api/data-center/${module}/${encodeURIComponent(row.id)}`);ElMessage.success('已删除');return true}
  catch(e){ElMessage.error(e.response?.data?.detail||e.message||'删除失败');return false}
}
