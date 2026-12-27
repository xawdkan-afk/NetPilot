import { chromium } from 'playwright'
import { createServer } from 'vite'
import { mkdir } from 'node:fs/promises'
import { resolve } from 'node:path'

// Reuse the optional local WSL browser from design review if Playwright has none installed.
import { existsSync } from 'node:fs'
export async function launchBrowser() {
  let executablePath = process.env.CHROMIUM_PATH
  let env = process.env
  const pkg = resolve('../var/browser/node_modules/@sparticuz/chromium')
  if (!executablePath && !existsSync(chromium.executablePath()) && existsSync(pkg)) {
    process.env.TMPDIR = resolve('../var/browser/runtime')
    await mkdir(process.env.TMPDIR, { recursive: true, mode: 0o700 })
    const { default: local, inflate } = await import(pkg + '/build/index.js')
    executablePath = await local.executablePath()
    await inflate(resolve(pkg, 'bin/al2023.tar.br'))
    env = { ...process.env, LD_LIBRARY_PATH: resolve(process.env.TMPDIR, 'al2023/lib') }
  }
  return chromium.launch({ executablePath, env })
}

export async function review(target, run) {
  const url = new URL(target)
  if (url.hostname !== '127.0.0.1' || url.protocol !== 'http:') throw Error('Loopback API required')
  const server = await createServer({
    server: {
      host: '127.0.0.1',
      port: 0,
      strictPort: false,
      proxy: {
        '^/api/(status|live|measurements|events|reports|operator|config|actions(/[0-9a-f-]{36})?)([?].*)?$':
          {
            target: url.origin,
            changeOrigin: false,
          },
      },
    },
  })
  try {
    await server.listen()
    const browser = await launchBrowser()
    try {
      await run(browser, server.resolvedUrls.local[0])
    } finally {
      await browser.close()
    }
  } finally {
    await server.close()
  }
}
