<template>
  <div class="twin-panel" :data-sim-time="simTime">
    <div class="toolbar">
      <span class="motion-state">与MES及甘特同步 · {{running?'执行中':'计划定位'}}</span>
      <el-switch :model-value="clearMotion" @update:model-value="$emit('update:clearMotion',$event)" active-text="动作慢放" size="small" />
      <el-radio-group v-model="viewMode" size="small">
        <el-radio-button value="3d">3D 车间</el-radio-button>
        <el-radio-button value="2d">平面</el-radio-button>
      </el-radio-group>
    </div>
    <DigitalTwinScene3D
      v-if="viewMode === '3d'"
      :machines="machines"
      :agvs="agvs"
      :staff="staff"
      :paths="paths"
      :sim-time="simTime" :motion-seconds="simTime*60"
    />
    <DigitalTwinMap
      v-else
      :machines="machines"
      :agvs="agvs"
      :staff="staff"
      :paths="paths"
    />
    <div v-if="machines.length" class="legend">
      <span><i class="dot run" />运行中</span>
      <span><i class="dot idle" />空闲</span>
      <span><i class="dot agv" />载货AGV / 轨迹</span>
      <span><i class="dot empty" />空驶</span>
      <span><i class="dot staff" />人员</span>
    </div>
    <p v-if="clearMotion" class="motion-notice">搬运、步行时整体慢放，甘特红线同步降速。</p>
    <p v-if="notices.length" class="motion-notice">{{notices.join('；')}}</p>
  </div>
</template>

<script setup>
import {defineAsyncComponent,ref} from 'vue'
import DigitalTwinMap from './DigitalTwinMap.vue'
const DigitalTwinScene3D=defineAsyncComponent(()=>import('./DigitalTwinScene3D.vue'))
defineProps({
  machines:{type:Array,default:()=>[]},agvs:{type:Array,default:()=>[]},staff:{type:Array,default:()=>[]},
  paths:{type:Array,default:()=>[]},simTime:{type:Number,default:0},running:Boolean,clearMotion:Boolean,
  notices:{type:Array,default:()=>[]},
})
defineEmits(['update:clearMotion'])
const viewMode=ref('3d')
</script>

<style scoped>
.twin-panel {
  width: 100%;
}
.toolbar {
  display: flex;
  justify-content: flex-end;
  margin-bottom: 8px;
}
.toolbar{align-items:center;gap:8px;flex-wrap:wrap}.motion-state{margin-right:auto;font-size:12px;color:#7b8ca2}.motion-notice{font-size:12px;color:#b88130;margin:8px 0}.dot.empty{background:#59b4e9}
.legend {
  display: flex;
  flex-wrap: wrap;
  gap: 16px;
  margin-top: 10px;
  font-size: 12px;
  color: #606266;
}
.dot {
  display: inline-block;
  width: 12px;
  height: 12px;
  margin-right: 4px;
  vertical-align: middle;
  border-radius: 2px;
}
.dot.run { background: #00c9a7; }
.dot.idle { background: #3d4f63; }
.dot.agv { background: #e6a23c; border-radius: 50%; }
.dot.staff { background: #f56c6c; border-radius: 50%; }
</style>
