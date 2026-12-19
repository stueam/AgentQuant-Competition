import react from '@vitejs/plugin-react'
import { fileURLToPath } from 'node:url'
import { defineConfig, searchForWorkspaceRoot } from 'vite'

export default defineConfig({
  plugins: [react()],
  server: {
    proxy: { '/api': process.env.AGENTQUANT_API_URL ?? 'http://127.0.0.1:8000' },
    fs: {
      allow: [
        searchForWorkspaceRoot(fileURLToPath(new URL('.', import.meta.url))),
        fileURLToPath(new URL('../../entrants/agentquant-strategy-v1.zip', import.meta.url)),
        fileURLToPath(new URL('../../entrants/agentquant-manual-financing-v1.zip', import.meta.url)),
        fileURLToPath(new URL('../../entrants/sample-trace.jsonl', import.meta.url)),
      ],
    },
  },
})
