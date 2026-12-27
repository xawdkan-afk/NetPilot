import { defineConfig } from 'vitest/config'
import react from '@vitejs/plugin-react'

const server = {
  host: '127.0.0.1',
  strictPort: true,
  cors: false,
  proxy: {
    '^/api/(status|live|measurements|events|reports|operator|config|actions(/[0-9a-f-]{36})?)([?].*)?$':
      {
        target: 'http://127.0.0.1:8000',
        changeOrigin: false,
      },
  },
}
export default defineConfig({
  plugins: [react()],
  server,
  preview: server,
  test: { environment: 'jsdom' },
})
