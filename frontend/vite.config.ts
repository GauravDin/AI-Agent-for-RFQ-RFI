import { fileURLToPath } from 'node:url'
import { defineConfig, type Plugin, type ServerOptions } from 'vite'
import react from '@vitejs/plugin-react'
import tailwindcss from '@tailwindcss/vite'

const host = '127.0.0.1:5173'
const origin = `http://${host}`
const token = process.env.RFP_API_TOKEN?.trim()

function localRequests(): Plugin {
  const guard: import('vite').Connect.NextHandleFunction = (req, res, next) => {
    const path = (req.url ?? '').split('?')[0]
    const api = /^\/(?:api(?:\/|$)|health$)/.test(path)
    if (req.headers.host !== host || (api && (
      (req.headers.origin && req.headers.origin !== origin) ||
      (req.headers['sec-fetch-site'] && req.headers['sec-fetch-site'] !== 'same-origin') ||
      req.headers['x-rfp-client'] !== 'local-workspace'
    ))) {
      res.writeHead(403, { 'Content-Type': 'application/json' })
      res.end(JSON.stringify({ detail: 'Open Bid Workspace from its local address.' }))
      return
    }
    if (api) {
      res.setHeader('Cache-Control', 'no-store')
      if (!token && /^\/api(?:\/|$)/.test(path)) {
        res.writeHead(503, { 'Content-Type': 'application/json' })
        res.end(JSON.stringify({ detail: 'API credentials are missing. Launch the application with start.bat.' }))
        return
      }
    }
    next()
  }
  return {
    name: 'local-workspace-requests',
    configureServer(server) { server.middlewares.use(guard) },
    configurePreviewServer(server) { server.middlewares.use(guard) },
  }
}

const server: ServerOptions = {
  host: '127.0.0.1', port: 5173, strictPort: true, cors: false,
  fs: { strict: true, allow: [fileURLToPath(new URL('.', import.meta.url))] },
  proxy: {
    '^/api(?:/|\\?|$)': {
      target: 'http://127.0.0.1:8000', changeOrigin: true,
      configure(proxy) {
        proxy.on('proxyReq', (request) => request.setHeader('Authorization', `Bearer ${token}`))
      },
    },
    '^/health(?:\\?|$)': { target: 'http://127.0.0.1:8000', changeOrigin: true },
  },
}

export default defineConfig({ plugins: [localRequests(), react(), tailwindcss()], server, preview: server })
