import { createApp } from 'vue'
import { createPinia } from 'pinia'

import App from './App.vue'
import router from './router'

import '@fontsource/ibm-plex-sans-arabic/arabic-300.css'
import '@fontsource/ibm-plex-sans-arabic/arabic-400.css'
import '@fontsource/ibm-plex-sans-arabic/arabic-500.css'
import '@fontsource/ibm-plex-sans-arabic/arabic-600.css'
import '@fontsource/ibm-plex-sans-arabic/arabic-700.css'
import 'cesium/Build/Cesium/Widgets/widgets.css'
import './styles/main.css'

const app = createApp(App)

app.use(createPinia())
app.use(router)

// Restore session from cached token (no-op if backend is unreachable).
import('@/stores/useAuthStore').then(({ useAuthStore }) => {
  useAuthStore()
    .restore()
    .catch(() => {
      /* swallow — login route handles unauth state */
    })
})

app.mount('#app')
