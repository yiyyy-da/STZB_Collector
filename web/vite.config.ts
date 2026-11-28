import { defineConfig, loadEnv } from 'vite'
import vue from '@vitejs/plugin-vue'

export default defineConfig(({ mode }) => {
  const env = loadEnv(mode, process.cwd(), '')
  const target = env.STZB_API_PROXY ?? 'http://127.0.0.1:8000'
  if (!/^http:\/\/(127\.0\.0\.1|localhost):\d+$/.test(target)) {
    throw new Error('STZB_API_PROXY 必须为本机 HTTP 地址')
  }
  return {
    plugins: [vue()],
    server: {
      host: '127.0.0.1',
      port: 5173,
      strictPort: true,
      proxy: {
        '/api': { target },
        '/health': { target },
        '/docs': { target },
        '/openapi.json': { target },
      },
    },
    preview: { host: '127.0.0.1' },
  }
})
