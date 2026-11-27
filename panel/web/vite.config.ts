import { defineConfig } from 'vite'
import vue from '@vitejs/plugin-vue'
import { mockApiPlugin } from './mock/plugin'

/**
 * 开发模式默认使用前端内置 mock API，没有开发板也能完整预览界面。
 * 连真实后端：`PANEL_API_PROXY=1 npm run dev`
 * （可选 `PANEL_API_TARGET=http://192.168.50.100:12345`）。
 * `vite --mode real` 同样会退回真实代理。
 */
const env =
  (globalThis as { process?: { env?: Record<string, string | undefined> } }).process?.env || {}

export default defineConfig(({ mode }) => {
  const useRealProxy = env.PANEL_API_PROXY === '1' || mode === 'real'
  const apiTarget = env.PANEL_API_TARGET || 'http://127.0.0.1:12345'

  return {
    plugins: [vue(), ...(useRealProxy ? [] : [mockApiPlugin()])],
    build: { target: 'es2022', assetsInlineLimit: 2048 },
    server: useRealProxy ? { proxy: { '/api': apiTarget } } : {},
  }
})
