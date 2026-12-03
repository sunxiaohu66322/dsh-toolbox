import { defineConfig } from 'vite'
import react from '@vitejs/plugin-react'

// base = '/ui/' ：产物由 9180 服务器挂在 /ui/ 下提供；
// 资源用相对路径，/ui/a 与 /ui/b 都能正确加载同一个 index.html。
export default defineConfig({
  plugins: [react()],
  base: '/ui/',
  build: {
    outDir: 'dist',
    emptyOutDir: true,
    chunkSizeWarningLimit: 1200,
  },
})
