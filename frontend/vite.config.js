import { defineConfig } from 'vite'
import react from '@vitejs/plugin-react'

// https://vite.dev/config/
export default defineConfig({
  plugins: [react()],
  // Excalidraw checks process.env.IS_PREACT at runtime. In Vite, `process` is not defined
  // unless we inline the value via `define`, which would otherwise crash the app.
  define: {
    "process.env.IS_PREACT": JSON.stringify("false"),
  },
})
