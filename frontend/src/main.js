import { createApp } from 'vue'
import App from './App.vue'
import router from './router'
import { createPinia } from 'pinia'

import ElementPlus from 'element-plus'
import 'element-plus/dist/index.css'
import BusinessTimeInput from './components/BusinessTimeInput.vue'
import BusinessDateInput from './components/BusinessDateInput.vue'
import { formatMinutes, at, dateTime } from './utils/businessTime'

const app = createApp(App)
app.use(createPinia())
app.use(router)
app.use(ElementPlus)
app.component('BusinessTimeInput', BusinessTimeInput)
app.component('BusinessDateInput', BusinessDateInput)
app.config.globalProperties.$minutes = formatMinutes
app.config.globalProperties.$at = at
app.config.globalProperties.$dateTime = dateTime
app.mount('#app')
