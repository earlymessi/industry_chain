import test from 'node:test'
import assert from 'node:assert/strict'
import { createServer } from 'vite'
import { createSSRApp } from 'vue'
import { renderToString } from 'vue/server-renderer'
import { createPinia } from 'pinia'
import { createRouter, createMemoryHistory } from 'vue-router'
import ElementPlus, { ID_INJECTION_KEY, ZINDEX_INJECTION_KEY } from 'element-plus'

test('APS renders both modes and loads editable saved operations after template cleanup', async () => {
  const server = await createServer({ server: { middlewareMode: true, hmr: false } })
  try {
    const { default: APS } = await server.ssrLoadModule('/src/views/APSView.vue')
    const { default: TimeInput } = await server.ssrLoadModule('/src/components/BusinessTimeInput.vue')
    const { default: DateInput } = await server.ssrLoadModule('/src/components/BusinessDateInput.vue')
    for (const mode of ['file', 'custom', 'advanced', 'running']) {
      let state
      const app = createSSRApp({ ...APS, setup(props, ctx) {
        state = APS.setup(props, ctx)
        state.inputMode.value = mode === 'file' ? 'file' : 'custom'
        state.showTaskAdvanced.value = mode === 'advanced'
        if (mode !== 'file') state.applyPlanFromOrder({
          id: 'aps-render-check', plan_name: '页面回归计划', jobs: [{
            name: '测试工单', priority: 10, quantity: 2,
            tasks: [{ name: '切割', machine_id: 2, machine_options: [2, 3], duration: 1 },
              { name: '钻孔', machine_id: 3, machine_options: [3], duration: 2 }],
            bom: [{ material_id: 'MAT_STEEL', quantity_per_unit: 1, consume_mode: 'job_start' }],
          }],
        })
        if (mode === 'running') {
          state.store.computing = true
          state.runProgress.value = '正在计算：DQN 经验回放 · 已完成 12/15'
        }
        return state
      } })
      const router = createRouter({ history: createMemoryHistory(), routes: [{ path: '/', component: APS }] })
      app.use(createPinia()); app.use(router); app.use(ElementPlus)
      app.provide(ID_INJECTION_KEY, { prefix: 100, current: 0 })
      app.provide(ZINDEX_INJECTION_KEY, { current: 0 })
      app.component('BusinessTimeInput', TimeInput); app.component('BusinessDateInput', DateInput)
      await router.push('/'); await router.isReady()
      const warnings = []
      app.config.warnHandler = message => warnings.push(message)
      const html = await renderToString(app)
      assert.match(html, /工单池/)
      assert.match(html, /策略与运行/)
      assert.match(html, /开始排程计算/)
      if (mode === 'running') assert.match(html, /正在计算：DQN 经验回放 · 已完成 12\/15/)
      assert.equal(warnings.filter(message => /not defined|render function|Failed to resolve component/i.test(message)).length, 0, warnings.join('\n'))
      if (mode !== 'file') {
        assert.match(html, /物料清单 BOM/)
        assert.match(html, /工序编辑/)
        assert.deepEqual(state.buildPlanningMachines().map(row => row.id), ['2', '3'])
        assert.deepEqual(state.buildPlanningJobs()[0].tasks[0].machine_options, [2, 3])
        assert.deepEqual(state.parseMachineOptions('', 4), [4])
        if (mode === 'advanced') {
          assert.match(html, /准备时间（分钟）/)
          assert.match(html, /AGV时间（分钟\/批）/)
          assert.match(html, /单件工时（分钟\/件）/)
        }
        state.togglePriority(0)
        assert.equal(state.customJobs.value[0].priority, 100)
        state.removeTask(0, 1)
        assert.equal(state.customJobs.value[0].tasks.length, 1)
      }
    }
  } finally {
    await server.close()
  }
})
