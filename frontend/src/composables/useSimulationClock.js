import {onMounted,onUnmounted,ref,watch} from 'vue'
import {createSimulationClock} from '../utils/simulationClock'
export function useSimulationClock(execution){
  const time=ref(0),clock=createSimulationClock();let frame=0
  watch(execution,value=>{time.value=clock.update(value,performance.now())},{immediate:true})
  function tick(now){time.value=clock.sample(now);frame=requestAnimationFrame(tick)}
  onMounted(()=>{frame=requestAnimationFrame(tick)})
  onUnmounted(()=>cancelAnimationFrame(frame))
  return time
}
